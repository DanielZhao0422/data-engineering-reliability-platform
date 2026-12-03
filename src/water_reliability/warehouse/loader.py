"""Reconcile a verified acquisition with atomic receipts and recoverable diagnostics."""

from datetime import UTC, datetime
from time import monotonic
from uuid import uuid4

from ..contracts import parse_timestamp, utc_text
from . import reconcile
from .artifacts import WarehouseError, verified_batch
from .database import admit


def register_roster(conn, roster):
    from psycopg.types.json import Jsonb

    conn.execute(
        """
        INSERT INTO water_ops.roster (roster_sha, execution_id, location_body_sha, series_body_sha)
        VALUES (%s, %s, %s, %s) ON CONFLICT (roster_sha) DO NOTHING
        """,
        (roster.digest, roster.execution_id, roster.location_body_sha, roster.metadata_body_sha),
    )
    identity = conn.execute(
        """
        SELECT execution_id, location_body_sha, series_body_sha
        FROM water_ops.roster WHERE roster_sha = %s
        """,
        (roster.digest,),
    ).fetchone()
    if identity != (roster.execution_id, roster.location_body_sha, roster.metadata_body_sha):
        raise WarehouseError("roster_identity_conflict")
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO water.location VALUES ('usgs', %s) ON CONFLICT DO NOTHING",
            [(location,) for location in sorted(roster.locations)],
        )
        cursor.executemany(
            """
            INSERT INTO water.series VALUES ('usgs', %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING
            """,
            [
                (s.series_id, s.location_id, s.parameter, s.statistic, s.unit)
                for s in roster.entries.values()
            ],
        )
        entries = conn.execute(
            """
            SELECT series_id, location_id, parameter_code, statistic_id, unit
            FROM water.series WHERE source_system = 'usgs' AND series_id = ANY(%s)
            """,
            (list(roster.entries),),
        ).fetchall()
        if set(entries) != {
            (s.series_id, s.location_id, s.parameter, s.statistic, s.unit)
            for s in roster.entries.values()
        }:
            raise WarehouseError("series_metadata_conflict")
        cursor.executemany(
            """
            INSERT INTO water.roster_series VALUES (%s, 'usgs', %s, %s, %s)
            ON CONFLICT DO NOTHING
            """,
            [
                (
                    roster.digest,
                    s.series_id,
                    Jsonb(roster.locations[s.location_id]),
                    Jsonb(roster.metadata[s.series_id]),
                )
                for s in roster.entries.values()
            ],
        )


def _register_if_needed(conn, roster):
    registered = conn.execute(
        "SELECT count(*) FROM water.roster_series WHERE roster_sha = %s", (roster.digest,)
    ).fetchone()[0]
    if not registered:
        register_roster(conn, roster)
    elif registered != len(roster.entries):
        raise WarehouseError("incomplete_registered_roster")


def _copy(conn, sql, rows):
    with conn.cursor() as cursor, cursor.copy(sql) as copy:
        for row in rows:
            copy.write_row(row)


def _stage(conn, batch):
    from psycopg.types.json import Jsonb

    conn.execute(reconcile.STAGE_SQL, prepare=False)
    _copy(conn, "COPY pg_temp.stage_observation FROM STDIN", batch.rows)
    _copy(
        conn,
        "COPY pg_temp.stage_source FROM STDIN",
        ((*row[:-1], Jsonb(row[-1])) for row in batch.sources),
    )


def _receipt_identity(batch, roster):
    p = batch.processing
    return (
        p["execution_id"],
        p["batch_id"],
        p["manifest_sha256"],
        p["processing_id"],
        batch.processing_sha,
        p["artifacts"]["observations.ndjson"]["sha256"],
        p["artifacts"]["rejections.ndjson"]["sha256"],
        roster.digest,
    )


def _existing(conn, identity):
    rows = conn.execute(
        """
        SELECT execution_id, batch_id, manifest_sha, processing_id, processing_sha,
               observations_sha, rejections_sha, roster_sha, receipt_id, counts,
               checkpoint_before, checkpoint_after
        FROM water_ops.receipt
        WHERE (execution_id = %s AND batch_id = %s) OR manifest_sha = %s OR processing_id = %s
        """,
        identity[:4],
    ).fetchall()
    if rows and (len(rows) != 1 or rows[0][:8] != identity):
        raise WarehouseError("receipt_identity_conflict", conflicts=1)
    return rows[0][8:] if rows else None


def _prepare_receipt(conn, batch, roster, identity, attempt_id):
    from psycopg.types.json import Jsonb

    p, m = batch.processing, batch.manifest
    conn.execute(
        """
        INSERT INTO water_ops.execution (execution_id, roster_sha) VALUES (%s, %s)
        ON CONFLICT DO NOTHING
        """,
        (p["execution_id"], roster.digest),
    )
    receipt_id = conn.execute(
        """
        INSERT INTO water_ops.receipt (
            execution_id, batch_id, manifest_sha, processing_id, processing_sha, observations_sha,
            rejections_sha, roster_sha, attempt_id, source_system, series_id, contract, manifest_path,
            reason, window_start, window_end, capture_started_at, capture_completed_at, records,
            processing_counts
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        RETURNING receipt_id
        """,
        (
            *identity,
            attempt_id,
            p["source"],
            p["series_id"],
            p["contract"],
            batch.manifest_path,
            m["reason"],
            *map(parse_timestamp, p["window"]),
            parse_timestamp(m["started_utc"]),
            parse_timestamp(m["completed_utc"]),
            len(batch.rows),
            Jsonb(p["counts"]),
        ),
    ).fetchone()[0]
    _copy(
        conn,
        "COPY water_ops.raw_page FROM STDIN",
        (
            (
                receipt_id,
                p["ordinal"],
                p["request"],
                p["file"],
                p["sha256"],
                p["response_bytes"],
                p["feature_count"],
                parse_timestamp(p["acquired_at"]),
                parse_timestamp(p["source_response_at"]) if p["source_response_at"] else None,
                p["has_next"],
            )
            for p in m["pages"]
        ),
    )
    conn.execute(
        """
        CREATE TEMP TABLE load_scope ON COMMIT DROP AS
        SELECT * FROM water_ops.receipt WHERE receipt_id = %s
        """,
        (receipt_id,),
    )
    return receipt_id


def _attempt(conn, attempt_id, started, status, reason, context, receipt_id=None, error=None):
    rejections = error.rejections if error else ()
    conn.execute(
        """
        INSERT INTO water_ops.attempt
            (attempt_id, started_at, disposition, reason, execution_id, batch_id,
             manifest_sha, processing_id, receipt_id, conflicts, quarantined)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
        (
            attempt_id,
            started,
            status,
            reason,
            *(
                context.get(key)
                for key in ("execution_id", "batch_id", "manifest_sha256", "processing_id")
            ),
            receipt_id,
            error.conflicts if error else 0,
            len(rejections),
        ),
    )
    if rejections:
        _copy(
            conn,
            "COPY water_ops.quarantine FROM STDIN",
            (
                (attempt_id, ordinal, row["code"], row["page"], row["feature"], row["page_sha256"])
                for ordinal, row in enumerate(rejections, 1)
            ),
        )


def _advance_checkpoint(conn, roster_sha, series_id):
    return conn.execute(
        """
        UPDATE water_ops.checkpoint c
        SET covered_until = coalesce((
            SELECT upper(r) FROM unnest((
                SELECT range_agg(tstzrange(window_start, window_end, '[)'))
                FROM water_ops.receipt a
                WHERE (a.roster_sha, a.source_system, a.series_id)
                    = (c.roster_sha, c.source_system, c.series_id)
                    AND a.reason IN ('bootstrap', 'recurring')
            )) AS scopes(r) WHERE r @> c.anchor
        ), c.anchor)
        WHERE c.roster_sha = %s AND c.source_system = 'usgs' AND c.series_id = %s
        RETURNING covered_until
        """,
        (roster_sha, series_id),
    ).fetchone()


def initialize_checkpoints(conn, roster, anchor):
    """Set an immutable starting point for each approved series in this roster."""
    if anchor > datetime.now(UTC):
        raise WarehouseError("future_checkpoint_anchor")
    with conn.transaction():
        admit(conn)
        _register_if_needed(conn, roster)
        for series in sorted(roster.entries):
            conn.execute(
                """
                INSERT INTO water_ops.checkpoint VALUES (%s, 'usgs', %s, %s, %s) ON CONFLICT DO NOTHING
                """,
                (roster.digest, series, anchor, anchor),
            )
            actual = conn.execute(
                """
                SELECT anchor FROM water_ops.checkpoint WHERE roster_sha = %s AND series_id = %s
                """,
                (roster.digest, series),
            ).fetchone()[0]
            if actual != anchor:
                raise WarehouseError("checkpoint_anchor_conflict")
            _advance_checkpoint(conn, roster.digest, series)
    return checkpoints(conn, roster)


def checkpoints(conn, roster):
    return {
        series: utc_text(until)
        for series, until in conn.execute(
            """
        SELECT series_id, covered_until FROM water_ops.checkpoint
        WHERE roster_sha = %s AND source_system = 'usgs' ORDER BY series_id
        """,
            (roster.digest,),
        )
    }


def _apply(conn, batch, roster, attempt_id, started, fault):
    from psycopg.types.json import Jsonb

    admit(conn)
    identity = _receipt_identity(batch, roster)
    prior = _existing(conn, identity)
    if prior:
        receipt_id, counts, before, after = prior
        _attempt(
            conn, attempt_id, started, "replayed", "identical_receipt", batch.context, receipt_id
        )
        return _result("replayed", receipt_id, counts, before, after)

    _register_if_needed(conn, roster)
    stage_start = monotonic()
    _stage(conn, batch)
    stage_seconds = monotonic() - stage_start
    fault("after_staging")
    reconcile_start = monotonic()
    receipt_id = _prepare_receipt(conn, batch, roster, identity, attempt_id)
    fault("after_receipt")
    size, invalid_rows, invalid_refs, uuid_conflicts = conn.execute(
        reconcile.STAGE_CHECK
    ).fetchone()
    if uuid_conflicts:
        raise WarehouseError("source_uuid_conflict", conflicts=uuid_conflicts)
    if size != len(batch.rows) or invalid_rows or invalid_refs:
        raise WarehouseError("typed_staging_invalid")
    conn.execute(reconcile.PRESENT_DECISIONS)
    conn.execute(reconcile.ABSENCE_DECISIONS)
    counts = dict(conn.execute(reconcile.COUNTS).fetchall())
    if counts.get("conflict"):
        raise WarehouseError("equal_capture_conflict", conflicts=counts["conflict"])
    conn.execute(reconcile.UPDATE_PRESENT)
    conn.execute(reconcile.UPDATE_ABSENT)
    fault("after_current")
    conn.execute(reconcile.WRITE_VERSIONS)
    fault("after_versions")
    conn.execute(reconcile.WRITE_LINEAGE, prepare=False)
    before = after = None
    if batch.manifest["reason"] in {"bootstrap", "recurring"}:
        previous = conn.execute(
            """
            SELECT covered_until FROM water_ops.checkpoint
            WHERE roster_sha = %s AND source_system = 'usgs' AND series_id = %s
            """,
            (roster.digest, batch.processing["series_id"]),
        ).fetchone()
        if previous:
            before = previous[0]
            after = _advance_checkpoint(conn, roster.digest, batch.processing["series_id"])[0]
    fault("after_coverage")
    conn.execute(
        """
        UPDATE water_ops.receipt SET counts = %s, checkpoint_before = %s, checkpoint_after = %s
        WHERE receipt_id = %s
        """,
        (Jsonb(counts), before, after, receipt_id),
    )
    _attempt(conn, attempt_id, started, "applied", "committed", batch.context, receipt_id)
    result = _result("applied", receipt_id, counts, before, after)
    result["stage_seconds"] = round(stage_seconds, 6)
    result["reconcile_seconds"] = round(monotonic() - reconcile_start, 6)
    return result


def _result(status, receipt, counts, before, after):
    return {
        "status": status,
        "receipt_id": receipt,
        "committed_counts": counts,
        "checkpoint_before": utc_text(before) if before else None,
        "checkpoint_after": utc_text(after) if after else None,
    }


def _no_fault(_phase):
    pass


def load(connect, manifest, expected_sha, roster, *, fault=_no_fault):
    """Load with a new session per attempt. Fault injection is an in-process test seam."""
    try:
        from psycopg import Error, OperationalError
    except ImportError:
        raise WarehouseError("warehouse_dependency_unavailable") from None

    started, begin, attempt_id = datetime.now(UTC), monotonic(), uuid4()
    context = {}
    committing = False
    try:
        batch = verified_batch(manifest, expected_sha, roster)
        context = batch.context
        with connect() as conn:
            transaction_start = monotonic()
            with conn.transaction():
                result = _apply(conn, batch, roster, attempt_id, started, fault)
                conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
                committing = True
            result["transaction_seconds"] = round(monotonic() - transaction_start, 6)
        fault("after_commit")
        return {
            **context,
            **result,
            "attempt_id": str(attempt_id),
            "elapsed_seconds": round(monotonic() - begin, 6),
        }
    except WarehouseError as exc:
        diagnostic = exc
        status = {"warehouse_busy": "busy", "database_connection_failed": "rolled_back"}.get(
            exc.code, "rejected"
        )
    except OperationalError:
        diagnostic = WarehouseError(
            "commit_acknowledgment_uncertain" if committing else "database_error"
        )
        status = "commit_unknown" if committing else "rolled_back"
    except Error:
        diagnostic, status = WarehouseError("database_error"), "rolled_back"
    except RuntimeError:
        diagnostic = WarehouseError(
            "commit_acknowledgment_uncertain" if committing else "controlled_failure"
        )
        status = "commit_unknown" if committing else "rolled_back"

    context = context or diagnostic.context
    recorded = False
    if status != "commit_unknown":
        try:
            with connect() as conn, conn.transaction():
                _attempt(
                    conn, attempt_id, started, status, diagnostic.code, context, error=diagnostic
                )
            recorded = True
        except (Error, WarehouseError):
            pass
    return {
        **context,
        "status": status,
        "reason": diagnostic.code,
        "attempt_id": str(attempt_id),
        "conflicts": diagnostic.conflicts,
        "quarantined": len(diagnostic.rejections),
        "diagnostic_recorded": recorded,
        "elapsed_seconds": round(monotonic() - begin, 6),
    }
