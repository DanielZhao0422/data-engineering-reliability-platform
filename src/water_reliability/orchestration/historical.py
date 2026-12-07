"""Bounded one-shot acquisition and publication for the approved evaluation window."""

import argparse
import json
import re
import sys
from contextlib import closing
from datetime import timedelta
from shutil import disk_usage
from time import monotonic, sleep

from ..acquisition import (
    MANIFEST_BYTES,
    acquire_batch,
    batch_folder,
    export_replay,
    replay_manifest,
)
from ..analytics.build import build
from ..analytics.contracts import Scope
from ..analytics.release import change_release, validate
from ..analytics.snapshot import freeze
from ..config import MAX_PAGE_BYTES, MAX_REQUESTS
from ..contracts import RequestWindow, parse_timestamp, utc_text
from ..planning import PlannedBatch, plan_batches
from ..raw_storage import decode_json, directory, read_bounded, require_linux_storage, sha256
from ..request_guard import RequestBudget
from ..transport import AcquisitionError, BoundedClient, HttpsTransport
from ..warehouse.artifacts import WarehouseError, verified_batch
from ..warehouse.database import Database
from ..warehouse.loader import initialize_checkpoints, load
from .cli import classification, credentials, health
from .configuration import Runtime
from .quota import (
    BOOTSTRAP_LIMITS,
    BOOTSTRAP_RUN,
    HISTORICAL_WORKFLOW,
    DurableQuota,
    Limits,
    enforce,
    usage,
)
from .state import State, child, workflow_id

START = parse_timestamp("2026-09-04T00:00:00Z")
END = parse_timestamp("2026-12-03T00:00:00Z")
VALIDATION_END = END + timedelta(hours=1)
VALIDATION_SERIES = ("45679625c808404186ccc40c5272725b", "cb4b2f6c17dd434c8f88b0cf7e998e77")
WORKFLOW = HISTORICAL_WORKFLOW
VALIDATION = "registered-key-v1"
HISTORY = BOOTSTRAP_RUN
REFRESH = "incremental-refresh-v1"
MAX_BATCHES = 30
VALIDATION_ATTEMPTS = 4
MIN_FREE = 1024**3


def emit(**record):
    print(json.dumps(record, default=utc_text, sort_keys=True, allow_nan=False), flush=True)


def read_key(stream):
    value = stream.readline(42)
    if not re.fullmatch(rb"[A-Za-z0-9_-]{40}\n", value):
        raise WarehouseError("registered_key_required")
    return value.rstrip(b"\n").decode("ascii")


def historical_batches(settings, roster):
    batches = plan_batches(settings.acquisition, tuple(roster.entries), END, "bootstrap")
    if len(batches) != 900 or min(batch.window.start for batch in batches) != START:
        raise WarehouseError("historical_plan_mismatch")
    return sorted(batches, key=lambda batch: (batch.window.start, batch.series_id))


def accepted_scopes(conn, digest):
    # The same receipt reasons advance contiguous warehouse checkpoints.
    return conn.execute(
        """
        SELECT series_id, lower(scope), upper(scope)
        FROM (
            SELECT series_id, unnest(range_agg(tstzrange(window_start, window_end, '[)'))) AS scope
            FROM water_ops.receipt
            WHERE roster_sha = %s AND source_system = 'usgs' AND reason IN ('bootstrap', 'recurring')
            GROUP BY series_id
        ) coverage
        """,
        (digest,),
    ).fetchall()


def remaining_batches(batches, scopes):
    return [
        batch
        for batch in batches
        if not any(
            series == batch.series_id and start <= batch.window.start and batch.window.end <= end
            for series, start, end in scopes
        )
    ]


def state_for(conn, validation=False):
    return State(
        conn,
        WORKFLOW,
        VALIDATION if validation else HISTORY,
        VALIDATION_END if validation else END,
        "live",
    )


def next_capture(state, root, batch):
    # A complete marker survives a worker exit before verification or warehouse acknowledgment.
    verified = state.get(f"verified:{batch.batch_id}")
    ordinal = 1
    while True:
        name = f"capture:{batch.batch_id}:{ordinal}"
        prior = state.get(name)
        execution = child(state.identity, name).hex
        folder = batch_folder(root, execution, batch)
        if prior is None:
            return name, execution, None
        if prior != {"execution_id": execution}:
            raise WarehouseError("capture_identity_conflict")
        complete = folder / "complete.json"
        if complete.exists() or complete.is_symlink():
            if any(path.is_symlink() for path in (complete, *complete.parents)):
                raise WarehouseError("invalid_manifest_reference")
            return name, execution, complete
        if verified and verified["execution_id"] == execution:
            raise WarehouseError("verified_capture_missing")
        ordinal += 1


def verify_capture(state, path, batch, execution, roster):
    digest = sha256(read_bounded(path, MANIFEST_BYTES))
    proof = {"execution_id": execution, "manifest_sha256": digest}
    name = f"verified:{batch.batch_id}"
    if (prior := state.get(name)) is not None and prior != proof:
        raise WarehouseError("manifest_digest_mismatch")
    replay = replay_manifest(path)
    if (replay["batch_id"], replay["execution_id"]) != (batch.batch_id, execution):
        raise WarehouseError("capture_identity_conflict")
    export_replay(replay, path.parent / "staging")
    counts = replay["counts"]
    if not replay["warehouse_eligible"]:
        emit(event="capture_rejected", batch_id=batch.batch_id, **counts)
        raise WarehouseError("acquisition_quarantined")
    verified_batch(path, digest, roster)
    state.remember(name, proof)
    return digest, counts, any(row["measurement"] is not None for row in replay["records"])


def validation_remaining(conn, identity):
    attempts = conn.execute(
        """
        SELECT count(*) FROM orchestration_ops.request r
        WHERE EXISTS (
            SELECT 1 FROM orchestration_ops.intent i
            WHERE i.workflow_id = %s AND i.name LIKE 'capture:%%'
              AND i.value ->> 'execution_id' = r.execution_id
        )
        """,
        (identity,),
    ).fetchone()[0]
    return max(0, VALIDATION_ATTEMPTS - attempts)


def require_quota(conn, limits):
    now, until = conn.execute(
        "SELECT clock_timestamp(), cooldown_until FROM orchestration_ops.quota"
    ).fetchone()
    enforce(usage(conn, now), limits.hourly, limits.daily, until is not None and until > now)


def response_summary(path):
    return [
        {
            key: record[key]
            for key in (
                "request",
                "http_status",
                "rate_limit",
                "rate_remaining",
                "retry_after_seconds",
                "response_bytes",
            )
        }
        for log in sorted(path.parent.glob("request-*.result.json"))
        if (record := decode_json(read_bounded(log, 4096)))
    ]


def collect(database, state, root, settings, roster, batches, key, *, validation, limits=Limits()):
    if not key or not re.fullmatch(r"[A-Za-z0-9_-]{40}", key):
        raise WarehouseError("registered_key_required")
    if limits is BOOTSTRAP_LIMITS and (
        validation or state.identity != workflow_id(WORKFLOW, HISTORY)
    ):
        raise WarehouseError("bootstrap_quota_scope_required")
    remaining_attempts = (
        validation_remaining(state.conn, state.identity) if validation else limits.hourly
    )
    remaining_bytes = settings.acquisition.max_download_bytes
    source = HttpsTransport(
        settings.acquisition.connect_timeout_seconds, settings.acquisition.read_timeout_seconds, key
    )
    deadline = monotonic() + 600
    completed = dispatched = 0
    for batch in batches:
        name, execution, path = next_capture(state, root, batch)
        reused = path is not None
        if path is None:
            if not remaining_attempts or not remaining_bytes:
                emit(event="historical_paused", reason="invocation_request_or_byte_limit")
                return "paused", completed
            if monotonic() >= deadline:
                emit(event="historical_paused", reason="invocation_deadline")
                return "paused", completed
            if disk_usage(root).free < MIN_FREE:
                raise WarehouseError("historical_storage_headroom")
            require_quota(state.conn, limits)
            if dispatched:
                sleep(1)
            duration = min(60, deadline - monotonic())
            if duration <= 0:
                return "paused", completed
            state.remember(name, {"execution_id": execution})
            quota = DurableQuota(
                lambda: database.connect("water_orchestrate"), execution, limits=limits
            )
            # Keep manifest request numbering and its 40-attempt verification cap per capture.
            budget = RequestBudget(min(MAX_REQUESTS, remaining_attempts), remaining_bytes)
            client = BoundedClient(
                source,
                budget,
                quota=quota,
                duration=duration,
                spacing=1,
                request_timeout=settings.acquisition.request_timeout_seconds,
                retries=settings.acquisition.max_retries,
                page_bytes=128 * 1024 if validation else MAX_PAGE_BYTES,
            )
            path = acquire_batch(
                root,
                execution,
                batch,
                roster.entries[batch.series_id],
                client,
                page_size=100,
                max_pages=2 if validation else 4,
            )
            remaining_attempts -= budget.attempts
            remaining_bytes = budget.bytes_remaining
            dispatched += budget.attempts
        manifest = decode_json(read_bounded(path, MANIFEST_BYTES))
        if manifest["reason"] != batch.reason:
            raise WarehouseError("capture_identity_conflict")
        timing = {
            key: manifest[key]
            for key in ("requests", "retries", "downloaded_bytes", "elapsed_seconds")
        }
        if path.name != "complete.json":
            emit(
                event="capture_incomplete",
                batch_id=batch.batch_id,
                execution_id=execution,
                reason=manifest["failure"],
                **timing,
                responses=response_summary(path),
            )
            raise WarehouseError(manifest["failure"])
        digest, counts, has_value = verify_capture(state, path, batch, execution, roster)
        record = {
            "batch_id": batch.batch_id,
            "execution_id": execution,
            "manifest_sha256": digest,
            "series_id": batch.series_id,
            "window": [utc_text(batch.window.start), utc_text(batch.window.end)],
        }
        emit(
            event="capture_verified",
            reused=reused,
            **record,
            **timing,
            **counts,
            responses=response_summary(path),
        )
        if validation:
            if not has_value:
                raise WarehouseError("key_validation_observation_missing")
        else:
            load_capture(database, roster, batch, path, digest)
        completed += 1
    return "complete", completed


def load_capture(database, roster, batch, path, digest, *, replay=False):
    result = load(lambda: database.connect("water_ingest"), path, digest, roster)
    emit(event="warehouse_load", **{"batch_id": batch.batch_id, **result})
    expected = {"replayed"} if replay else {"applied", "replayed"}
    if result["status"] not in expected:
        raise WarehouseError(result.get("reason") or result["status"])


def publish_history(database, state, roster, evidence, attempt, *, refresh=False):
    name = f"publication:{attempt}"
    intent = state.get(name)
    if intent is None:
        now = state.conn.execute("SELECT clock_timestamp()").fetchone()[0]
        intent = state.remember(name, {"as_of": utc_text(now)})
    candidate = child(state.identity, name)
    end = VALIDATION_END if refresh else END
    scope = Scope.parse(
        roster.digest,
        utc_text(end - timedelta(days=90)),
        utc_text(end),
        intent["as_of"],
        utc_text(parse_timestamp(intent["as_of"]) - timedelta(days=90)),
        required_series=tuple(roster.entries),
    )
    started = monotonic()
    with closing(database.connect("water_freeze")) as conn:
        frozen = freeze(conn, candidate, scope)
    emit(event="historical_freeze", elapsed_seconds=round(monotonic() - started, 6), **frozen)
    with closing(database.connect("water_publish")) as conn:
        if frozen["state"] == "frozen":
            emit(event="historical_build", **build(conn, database, candidate, evidence))
        if frozen["state"] in {"frozen", "built", "validated"}:
            started = monotonic()
            validate(conn, candidate, evidence)
            emit(
                event="historical_seal",
                candidate_id=str(candidate),
                elapsed_seconds=round(monotonic() - started, 6),
            )
        elif frozen["state"] != "published":
            raise WarehouseError("historical_candidate_requires_new_attempt")
        started = monotonic()
        result = change_release(conn, child(candidate, "publish"), candidate)
    emit(event="historical_publish", elapsed_seconds=round(monotonic() - started, 6), **result)


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="operation", required=True)
    for name in ("plan", "status", "validation-audit"):
        commands.add_parser(name)
    for name in ("validate-key", "bootstrap"):
        sub = commands.add_parser(name)
        sub.add_argument("--live", action="store_true", required=True)
        if name == "bootstrap":
            sub.add_argument("--bootstrap-quota", action="store_true")
            sub.add_argument("--batches", type=int, metavar="COUNT")
    publish = commands.add_parser("publish")
    publish.add_argument("--publish", action="store_true", required=True)
    publish.add_argument("--attempt", type=int, choices=range(1, 101), default=1)
    commands.add_parser("refresh").add_argument("--live", action="store_true", required=True)
    commands.add_parser("refresh-replay")
    refresh_publish = commands.add_parser("refresh-publish")
    refresh_publish.add_argument("--publish", action="store_true", required=True)
    refresh_publish.add_argument("--attempt", type=int, choices=range(1, 101), default=1)
    return cli


def validation_batches():
    return [
        PlannedBatch(series, RequestWindow(END, VALIDATION_END), "recurring")
        for series in VALIDATION_SERIES
    ]


def audit_validation(conn, roster, root):
    identity = workflow_id(WORKFLOW, VALIDATION)
    captures = {}
    with conn.transaction():
        conn.execute("SET TRANSACTION READ ONLY")
        intents = dict(
            conn.execute(
                "SELECT name, value FROM orchestration_ops.intent WHERE workflow_id = %s",
                (identity,),
            ).fetchall()
        )
        if "validation" not in intents:
            raise WarehouseError("registered_key_validation_required")
        for batch in validation_batches():
            proof = intents[f"verified:{batch.batch_id}"]
            execution = proof["execution_id"]
            path = batch_folder(root, execution, batch) / "complete.json"
            verified = verified_batch(path, proof["manifest_sha256"], roster)
            if (
                verified.context["batch_id"] != batch.batch_id
                or verified.context["execution_id"] != execution
                or verified.manifest["reason"] != batch.reason
            ):
                raise WarehouseError("capture_identity_conflict")
            responses = response_summary(path)
            charges = conn.execute(
                """
                SELECT request_id::text, disposition, http_status, response_bytes
                FROM orchestration_ops.request WHERE execution_id = %s ORDER BY reserved_at
                """,
                (execution,),
            ).fetchall()
            if [
                (status, size)
                for _, disposition, status, size in charges
                if disposition == "response"
            ] != [(r["http_status"], r["response_bytes"]) for r in responses] or len(
                charges
            ) != verified.manifest["requests"]:
                raise WarehouseError("validation_ledger_mismatch")
            emit(
                event="validation_capture_audited",
                series_id=batch.series_id,
                execution_id=execution,
                manifest_sha256=proof["manifest_sha256"],
                window=verified.manifest["window"],
                counts=verified.processing["counts"],
                retries=verified.manifest["retries"],
                responses=responses,
                reservations=[row[0] for row in charges],
            )
            captures[batch.batch_id] = (path, proof["manifest_sha256"])
    return captures


def execute_refresh(args, database, runtime, key, conn, settings, roster, history):
    batches = [
        PlannedBatch(series, RequestWindow(END, VALIDATION_END), "recurring")
        for series in sorted(roster.entries)
    ]
    state = State(conn, WORKFLOW, REFRESH, VALIDATION_END, "live")
    with state.admission():
        coverage = accepted_scopes(conn, roster.digest)
        if remaining_batches(history, coverage):
            raise WarehouseError("historical_coverage_incomplete")
        pending = remaining_batches(batches, coverage)
        if args.operation == "refresh-publish":
            if pending:
                raise WarehouseError("refresh_coverage_incomplete")
            publish_history(database, state, roster, runtime.evidence, args.attempt, refresh=True)
            return 0

        if state.cutoff > conn.execute("SELECT clock_timestamp()").fetchone()[0]:
            raise WarehouseError("historical_window_not_closed")
        root = runtime.raw / "historical"
        require_linux_storage(root)
        captures = audit_validation(conn, roster, root)
        if args.operation == "refresh-replay":
            for batch in batches:
                if batch.batch_id not in captures:
                    _, execution, path = next_capture(state, root, batch)
                    proof = state.get(f"verified:{batch.batch_id}")
                    if path is None or not proof or proof["execution_id"] != execution:
                        raise WarehouseError("refresh_verified_capture_required")
                    captures[batch.batch_id] = (path, proof["manifest_sha256"])
                path, digest = captures[batch.batch_id]
                verified = verified_batch(path, digest, roster)
                if not conn.execute(
                    "SELECT 1 FROM water_ops.receipt WHERE roster_sha=%s AND batch_id=%s "
                    "AND execution_id=%s AND manifest_sha=%s AND processing_id=%s",
                    (
                        roster.digest,
                        batch.batch_id,
                        verified.context["execution_id"],
                        digest,
                        verified.context["processing_id"],
                    ),
                ).fetchone():
                    raise WarehouseError("refresh_committed_receipt_required")
            for batch in batches:
                load_capture(database, roster, batch, *captures[batch.batch_id], replay=True)
            return 0

        for batch in pending:
            if batch.batch_id in captures:
                load_capture(database, roster, batch, *captures[batch.batch_id])
        remaining = [batch for batch in pending if batch.batch_id not in captures]
        status, completed = collect(
            database, state, root, settings, roster, remaining, key, validation=False
        )
        emit(event="refresh_summary", status=status, remaining_batches=len(remaining) - completed)
        return int(status != "complete")


def report_status(database, conn, roster, outstanding):
    report = health(database, "live")
    receipts, records, initial, revisions, database_bytes = conn.execute(
        """
        SELECT count(*), coalesce(sum(records), 0),
               coalesce(sum((counts ->> 'initial')::integer), 0),
               coalesce(sum((counts ->> 'revision')::integer), 0),
               pg_database_size(current_database())
        FROM water_ops.receipt
        WHERE roster_sha = %s AND source_system = 'usgs'
          AND reason IN ('bootstrap', 'recurring') AND window_start >= %s AND window_end <= %s
        """,
        (roster.digest, START, END),
    ).fetchone()
    pending = conn.execute(
        """
        SELECT request_id::text, execution_id, reserved_at
        FROM orchestration_ops.request WHERE charged_at IS NULL
        ORDER BY reserved_at, request_id LIMIT %s
        """,
        (BOOTSTRAP_LIMITS.hourly,),
    ).fetchall()
    pinned = None
    if pointer := report["publication"]:
        with closing(database.connect("water_reader")) as reader:
            start = monotonic()
            rows = reader.execute(
                """
                SELECT payload::text FROM analytics_release.rows
                WHERE release_id = %s AND model = 'discharge_daily' ORDER BY row_key LIMIT 30
                """,
                (pointer["release_id"],),
            ).fetchall()
            elapsed = monotonic() - start
        start = monotonic()
        sample = "".join(row + "\n" for (row,) in rows).encode("utf-8")
        pinned = {
            "release_id": pointer["release_id"],
            "rows": len(rows),
            "ndjson_payload_bytes": len(sample),
            "query_seconds": round(elapsed, 6),
            "serialization_seconds": round(monotonic() - start, 6),
        }
    emit(
        event="historical_status",
        roster_sha=roster.digest,
        remaining_batches=len(outstanding),
        committed_receipts=receipts,
        receipt_records=records,
        initial_versions=initial,
        business_revisions=revisions,
        warehouse_database_bytes=database_bytes,
        checkpoints=report["checkpoints"],
        publication=report["publication"],
        request_budget=report["request_budget"],
        bootstrap_quota={
            "hourly_limit": BOOTSTRAP_LIMITS.hourly,
            "daily_limit": BOOTSTRAP_LIMITS.daily,
        },
        pending_requests=[
            {"request_id": request_id, "execution_id": execution_id, "reserved_at": reserved_at}
            for request_id, execution_id, reserved_at in pending
        ],
        pinned_daily_sample=pinned,
    )


def execute(args, database, runtime, key):
    settings, roster = runtime.inputs()
    validation = args.operation == "validate-key"
    with closing(database.connect("water_orchestrate")) as conn:
        if args.operation == "validation-audit":
            audit_validation(conn, roster, runtime.raw / "historical")
            return 0
        history = historical_batches(settings, roster)
        if args.operation.startswith("refresh"):
            return execute_refresh(args, database, runtime, key, conn, settings, roster, history)
        outstanding = remaining_batches(history, accepted_scopes(conn, roster.digest))
        if args.operation == "plan":
            for batch in outstanding:
                emit(
                    batch_id=batch.batch_id,
                    series_id=batch.series_id,
                    start=utc_text(batch.window.start),
                    end=utc_text(batch.window.end),
                )
            return 0
        if args.operation == "status":
            report_status(database, conn, roster, outstanding)
            return 0

        state = state_for(conn, validation)
        with state.admission():
            if args.operation == "publish":
                if remaining_batches(history, accepted_scopes(conn, roster.digest)):
                    raise WarehouseError("historical_coverage_incomplete")
                publish_history(database, state, roster, runtime.evidence, args.attempt)
                return 0
            if state.cutoff > conn.execute("SELECT clock_timestamp()").fetchone()[0]:
                raise WarehouseError("historical_window_not_closed")
            raw = runtime.raw / "historical"
            require_linux_storage(raw)
            directory(raw)
            require_linux_storage(raw)
            if validation:
                batches = validation_batches()
            else:
                validated = conn.execute(
                    "SELECT 1 FROM orchestration_ops.intent WHERE workflow_id=%s AND name='validation'",
                    (workflow_id(WORKFLOW, VALIDATION),),
                ).fetchone()
                if not validated:
                    raise WarehouseError("registered_key_validation_required")
                with closing(database.connect("water_ingest")) as ingest:
                    initialize_checkpoints(ingest, roster, START)
                outstanding = remaining_batches(history, accepted_scopes(conn, roster.digest))
                batches = outstanding[: args.batches]
            status, completed = collect(
                database,
                state,
                raw,
                settings,
                roster,
                batches,
                key,
                validation=validation,
                limits=BOOTSTRAP_LIMITS if getattr(args, "bootstrap_quota", False) else Limits(),
            )
            if validation and completed == len(batches):
                state.remember(
                    "validation",
                    {"series": list(VALIDATION_SERIES), "end": utc_text(VALIDATION_END)},
                )
            remaining = (len(batches) if validation else len(outstanding)) - completed
            emit(
                event="historical_batch_summary",
                operation=args.operation,
                status="more_work" if status == "complete" and remaining else status,
                completed=completed,
                remaining_batches=remaining,
            )
            return int(status != "complete")


def main(argv=None):
    cli = parser()
    args = cli.parse_args(argv)
    if args.operation == "bootstrap":
        limit = BOOTSTRAP_LIMITS.hourly if args.bootstrap_quota else MAX_BATCHES
        if args.batches is None:
            args.batches = limit
        elif not 1 <= args.batches <= limit:
            cli.error(f"--batches must be between 1 and {limit}")
    try:
        key = (
            read_key(sys.stdin.buffer)
            if args.operation in {"validate-key", "bootstrap", "refresh"}
            else None
        )
        with credentials():
            return execute(args, Database.from_env(), Runtime.from_env(), key)
    except Exception as error:
        reason = (
            str(error)
            if isinstance(error, AcquisitionError)
            else classification(error, args.operation)
        )
        emit(event="historical_stopped", operation=args.operation, reason=reason)
        return 1


if __name__ == "__main__":
    sys.exit(main())
