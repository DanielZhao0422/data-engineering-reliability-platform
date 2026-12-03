"""Run the private PostgreSQL gate using only retained and synthetic acquisition artifacts."""

import argparse
import hashlib
import json
import os
import shutil
import tarfile
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from pathlib import Path, PurePosixPath
from threading import Event
from time import monotonic
from traceback import extract_tb

from warehouse_fixtures import HOUR, MISSING, SECOND, SERIES, START, capture, observation, roster

from water_reliability.contracts import parse_timestamp, utc_text
from water_reliability.raw_storage import decode_json, encode_json, read_bounded, sha256
from water_reliability.warehouse.artifacts import WarehouseError, approved_roster, verified_batch
from water_reliability.warehouse.database import Database, admit, migrate
from water_reliability.warehouse.loader import checkpoints, initialize_checkpoints, load

ROSTER_RUN = "20261203T104331Z-4b57f589f8f6"
PILOT_RUN = "20261203T105152Z-98ffcaaa6c25"
ARCHIVES = {
    ROSTER_RUN: "62958f79a93241016803338cbe52c98457fe0da9a5dbab8e0234d1b44d32c8dd",
    PILOT_RUN: "d07722677d40a5cadca7901d0bc0de1fa66d50a74f4a10799352908984865829",
}
PILOT_MANIFESTS = {
    "45679625c808404186ccc40c5272725b": "6fb6b9ebdcfa1e68656840e6253c273b6abc8a7e7aab4e1a1eda8cbdd09dc4a9",
    "cb4b2f6c17dd434c8f88b0cf7e998e77": "a34db35fa777fdddf0b37374fd7ae9c074640e96ec6750ab8c0fb47bd0cc9737",
}
MIGRATIONS = Path("warehouse/migrations")


def archived_artifacts(directory, target, *, extract=True):
    for run, expected in ARCHIVES.items():
        archive = directory / f"{run}.tar.gz"
        if sha256(read_bounded(archive, 1024 * 1024)) != expected:
            raise WarehouseError("validation_archive_digest_mismatch")
        with tarfile.open(archive) as stream:
            names = set()
            for member in stream:
                path = PurePosixPath(member.name)
                if (
                    path.parts[:2] not in {("runs", run), ("usgs", run)}
                    or ".." in path.parts
                    or path in names
                    or not (member.isdir() or member.isfile())
                    or member.size > 256 * 1024
                ):
                    raise WarehouseError("validation_archive_path_invalid")
                names.add(path)
                if extract and member.isfile() and (run == PILOT_RUN or path.parts[0] == "runs"):
                    out = target.joinpath(*path.parts)
                    out.parent.mkdir(parents=True, exist_ok=True)
                    with stream.extractfile(member) as content, out.open("xb") as destination:
                        shutil.copyfileobj(content, destination)
    return target / "runs" / ROSTER_RUN / "roster-evidence.json"


class Gate:
    def __init__(self, work):
        self.work = work
        host = Database.from_env()
        self.genuine = Database(host.host, host.port, "water_warehouse")
        self.synthetic = Database(host.host, host.port, "water_synthetic")
        self.roster = roster()
        self.raw = work / "synthetic-raw"

    def apply(self, artifact, *, fault=None):
        options = {"fault": fault} if fault else {}
        return load(
            lambda: self.synthetic.connect("water_ingest"), *artifact, self.roster, **options
        )

    def capture(self, run, rows=(), **kwargs):
        return capture(self.raw, run, rows, **kwargs)

    def query(self, query, parameters=None, *, database=None):
        with (database or self.synthetic).connect("water_owner") as conn:
            return conn.execute(query, parameters).fetchall()

    def migration_and_roles(self):
        from psycopg import errors

        failure = self.work / "migrations"
        failure.mkdir()
        for path in MIGRATIONS.glob("*.sql"):
            shutil.copyfile(path, failure / path.name)
        second = failure / "0002_validation_fault.sql"
        second.write_text(
            "CREATE TABLE water.migration_probe (id int); SELECT 1/0;", encoding="utf-8"
        )
        with self.synthetic.connect("water_owner") as conn:
            try:
                migrate(conn, failure)
                raise AssertionError("migration should fail")
            except errors.DivisionByZero:
                assert conn.execute("SELECT to_regnamespace('water')").fetchone() == (None,)
            assert len(migrate(conn, MIGRATIONS)) == 1 and migrate(conn, MIGRATIONS) == []
            migration = next(failure.glob("0001_*.sql"))
            with migration.open("ab") as stream:
                stream.write(b"\n")
            try:
                migrate(conn, failure)
                raise AssertionError("modified history should fail")
            except WarehouseError as error:
                assert error.code == "migration_history_mismatch"
        with self.genuine.connect("water_owner") as conn:
            assert len(migrate(conn, MIGRATIONS)) == 1 and migrate(conn, MIGRATIONS) == []
            postgres_version = conn.execute("SHOW server_version_num").fetchone()[0]
            assert postgres_version == "170012"
        for role in ("water_ingest", "water_analyst"):
            with self.genuine.connect(role) as conn:
                assert conn.execute(
                    "SELECT rolsuper FROM pg_roles WHERE rolname = current_user"
                ).fetchone() == (False,)
                try:
                    conn.execute("CREATE TABLE water.prohibited (id integer)")
                    raise AssertionError("migration access should be denied")
                except errors.InsufficientPrivilege:
                    pass
                if role == "water_analyst":
                    assert conn.execute(
                        "SELECT count(*) FROM water.current_observations"
                    ).fetchone() == (0,)
                    assert conn.execute("""SELECT has_table_privilege(
                        current_user, 'water_ops.raw_page', 'SELECT')""").fetchone() == (False,)
                    assert conn.execute("""SELECT has_table_privilege(
                        current_user, 'water.observation', 'UPDATE')""").fetchone() == (False,)
        return {"postgres_version_num": postgres_version, "roles_checked": 3}

    def genuine_pilot(self, archives):
        raw = self.work / "retained"
        path = archived_artifacts(archives, raw)
        verified_roster = approved_roster(path, Path("config/pilot.toml"))
        report = decode_json((raw / "runs" / PILOT_RUN / "pilot-evidence.json").read_bytes())
        assert report["roster_sha256"] == verified_roster.digest
        assert len(report["batches"]) == 2

        def connect():
            return self.genuine.connect("water_ingest")

        receipts, expected = [], {}
        for entry in report["batches"]:
            series = entry["series_id"]
            digest = PILOT_MANIFESTS[series]
            candidate = raw / entry["manifest"]
            assert digest == entry["manifest_sha256"]
            verified = verified_batch(candidate, digest, verified_roster)
            original_values = (
                (650, 650, 650, 650) if series.startswith("45679625") else (298, 301, 301, 298)
            )
            window = parse_timestamp("2026-11-15T00:00:00Z")
            raw_ids = []
            for page in verified.manifest["pages"]:
                for feature in decode_json((candidate.parent / page["file"]).read_bytes())[
                    "features"
                ]:
                    if parse_timestamp(feature["properties"]["time"]) < window + HOUR:
                        raw_ids.append(feature["id"])
            assert len(raw_ids) == 4
            expected[series] = [
                (
                    window + timedelta(minutes=15 * i),
                    uid,
                    Decimal(value),
                    1,
                    "present",
                    "Provisional",
                )
                for i, (uid, value) in enumerate(zip(raw_ids, original_values, strict=True))
            ]
            first = load(connect, candidate, digest, verified_roster)
            repeat = load(connect, candidate, digest, verified_roster)
            assert first["status"] == "applied", first
            assert first["committed_counts"] == {"initial": 4}
            assert repeat["status"] == "replayed" and repeat["receipt_id"] == first["receipt_id"]
            assert repeat["committed_counts"] == first["committed_counts"]
            assert first["checkpoint_after"] is None
            receipts.append(first["receipt_id"])
        with self.genuine.connect("water_owner") as conn:
            for series, observations in expected.items():
                actual = conn.execute(
                    """
                    SELECT event_time, source_uuid::text, measurement, version, state, approval_status
                    FROM water.current_observations WHERE source_system = 'usgs' AND series_id = %s
                    ORDER BY event_time
                    """,
                    (series,),
                ).fetchall()
                assert actual == observations
            assert conn.execute("SELECT count(*) FROM water.series_metadata").fetchone() == (10,)
            assert conn.execute("SELECT count(*) FROM water.observation_version").fetchone() == (8,)
            assert conn.execute("SELECT count(*) FROM water_ops.raw_page").fetchone() == (6,)
            assert conn.execute("SELECT count(*) FROM water_ops.lineage").fetchone() == (8,)
            assert conn.execute("SELECT count(*) FROM water_ops.receipt").fetchone() == (2,)
            assert conn.execute("SELECT count(*) FROM water_ops.checkpoint").fetchone() == (0,)
            assert conn.execute("""
                SELECT count(*) FROM water.accepted_coverage WHERE lower_inc(event_window)
                AND NOT upper_inc(event_window) AND records = 4 AND reason = 'pilot'
                AND lower(event_window) = '2026-11-15 00:00:00+00'
                AND upper(event_window) = '2026-11-15 01:00:00+00'
                """).fetchone() == (2,)
        return {"current": 8, "initial_versions": 8, "receipts": receipts, "replays": 2}

    def versions_and_identity(self):
        from psycopg import errors

        first = self.capture("versions-first", [observation()])
        outcome = self.apply(first)
        assert outcome["status"] == "applied", outcome
        assert self.apply(first)["receipt_id"] == outcome["receipt_id"]
        incoming = (
            ("same-content", observation("12.300"), 3, "refresh"),
            (
                "operational-refresh",
                observation("12.300", identifier=2, modified=utc_text(START)),
                4,
                "refresh",
            ),
            (
                "unchanged",
                observation("12.300", identifier=2, modified=utc_text(START)),
                5,
                "unchanged",
            ),
            ("revision", observation("30", identifier=2), 6, "revision"),
            (
                "second-revision",
                observation("33", identifier=2, modified=utc_text(START - HOUR)),
                7,
                "revision",
            ),
            ("reversion", observation("12.3", identifier=2), 8, "revision"),
            ("older", observation("90", identifier=2), 3, "stale"),
        )
        for name, feature, offset, decision in incoming:
            result = self.apply(self.capture(name, [feature], offset=offset))
            assert result.get("committed_counts") == {decision: 1}, result
        assert self.query(
            """
            SELECT version, transition, measurement FROM water.observation_version
            WHERE series_id = %s AND event_time = %s ORDER BY version
            """,
            (SERIES.series_id, START),
        ) == [
            (1, "initial", Decimal("12.3")),
            (2, "revision", Decimal(30)),
            (3, "revision", Decimal(33)),
            (4, "revision", Decimal("12.3")),
        ]
        assert self.query("SELECT count(*) FROM water.source_uuid") == [(2,)]
        duplicate = self.capture("equal-conflict", [observation("80", identifier=2)], offset=8)
        assert self.apply(duplicate)["reason"] == "equal_capture_conflict"
        reuse = self.capture(
            "uuid-reused", [observation(identifier=1, series=SECOND)], series=SECOND
        )
        assert self.apply(reuse)["reason"] == "source_uuid_conflict"
        altered = capture(self.work / "alternate-intake", "versions-first", [observation("40")])
        assert self.apply(altered)["reason"] == "receipt_identity_conflict"
        values = (MISSING, None, "0", "12345678901234567890.1234567890")
        rows = [
            observation(v, identifier=10 + i, event=START + timedelta(minutes=10 + i))
            for i, v in enumerate(values)
        ]
        assert self.apply(self.capture("typed-properties", rows, offset=9))["committed_counts"] == {
            "initial": 4
        }
        assert self.query(
            """
            SELECT measurement, value_present, value_text FROM water.current_observations
            WHERE event_time > %s ORDER BY event_time
            """,
            (START,),
        ) == [
            (None, False, None),
            (None, True, None),
            (Decimal(0), True, "0"),
            (Decimal(values[-1]), True, values[-1]),
        ]
        with self.synthetic.connect("water_owner") as conn:
            try:
                conn.execute(
                    "UPDATE water.observation_version SET measurement = 'NaN' WHERE value_present AND value_text IS NOT NULL"
                )
                raise AssertionError("non-finite measurement should fail")
            except errors.CheckViolation:
                pass
        return {
            "history_versions_for_revised_key": 4,
            "genuine_changes_for_key": 3,
            "conflicts_rejected": 3,
        }

    def coverage_and_quality(self):
        with self.synthetic.connect("water_ingest") as conn:
            initialize_checkpoints(conn, self.roster, START)

        def apply_window(name, start, end, reason):
            return self.apply(
                self.capture(
                    name,
                    start=START + start * HOUR,
                    end=START + end * HOUR,
                    offset=20,
                    reason=reason,
                )
            )

        assert apply_window("coverage-ahead", 2, 3, "recurring")["checkpoint_after"] == utc_text(
            START
        )
        assert apply_window("manual-gap", 0, 2, "manual")["checkpoint_after"] is None
        assert apply_window("coverage-boot", 0, 1, "bootstrap")["checkpoint_after"] == utc_text(
            START + HOUR
        )
        assert apply_window("coverage-bridge", 0, 2, "recurring")["checkpoint_after"] == utc_text(
            START + 3 * HOUR
        )
        assert apply_window("coverage-repeat", 1, 2, "recurring")["checkpoint_after"] == utc_text(
            START + 3 * HOUR
        )
        good = self.capture(
            "bad-digest",
            reason="recurring",
            start=START + 3 * HOUR,
            end=START + 4 * HOUR,
            offset=20,
        )
        assert self.apply((good[0], "9" * 64))["reason"] == "manifest_digest_mismatch"
        partial = self.capture(
            "incomplete",
            incomplete=True,
            reason="recurring",
            start=START + 3 * HOUR,
            end=START + 4 * HOUR,
            offset=20,
        )
        assert self.apply(partial)["reason"] == "incomplete_acquisition"
        invalid = self.capture(
            "quarantine",
            [observation("Ice", event=START + 3 * HOUR, identifier=40)],
            reason="recurring",
            start=START + 3 * HOUR,
            end=START + 4 * HOUR,
            offset=20,
        )
        failure = self.apply(invalid)
        assert failure["quarantined"] == 1 and failure["diagnostic_recorded"]
        assert self.query("""
            SELECT a.disposition, q.reason FROM water_ops.attempt a JOIN water_ops.quarantine q
            USING (attempt_id)
            """) == [("rejected", "invalid_measurement")]
        with self.synthetic.connect("water_ingest") as conn:
            state = checkpoints(conn, self.roster)
        assert state == {
            SERIES.series_id: utc_text(START + 3 * HOUR),
            SECOND.series_id: utc_text(START),
        }
        return {"contiguous_until": state[SERIES.series_id], "quarantined": 1}

    def withdrawals(self):
        start, end = START + 5 * HOUR, START + 6 * HOUR
        row = observation("8", event=start, identifier=55)

        def item(name, offset, features=(), *, end=end, reason="recent", **kwargs):
            return self.capture(
                name, features, start=start, end=end, reason=reason, offset=offset, **kwargs
            )

        def state():
            return self.query(
                "SELECT state, version, measurement FROM water.current_observations WHERE event_time = %s",
                (start,),
            )[0]

        assert self.apply(item("absent-initial", 25, [row]))["committed_counts"] == {"initial": 1}
        assert self.apply(item("ignored-manual", 26, reason="manual"))["committed_counts"] == {}
        assert (
            self.apply(item("absent-incomplete", 27, incomplete=True))["reason"]
            == "incomplete_acquisition"
        )
        assert state() == ("present", 1, Decimal(8))
        suspicion = item("suspected", 28)
        assert self.apply(suspicion)["committed_counts"] == {"suspected": 1}
        assert self.apply(suspicion)["status"] == "replayed"
        assert self.apply(item("same-window-too-soon", 28.5))["committed_counts"] == {
            "still_absent": 1
        }
        assert self.apply(item("different-window", 29, end=end + HOUR))["committed_counts"] == {
            "still_absent": 1
        }
        assert state() == ("suspected", 1, Decimal(8))
        assert self.apply(item("returns-before-confirmation", 30, [row]))["committed_counts"] == {
            "unchanged": 1
        }
        assert state() == ("present", 1, Decimal(8))
        assert self.apply(item("suspected-again", 31))["committed_counts"] == {"suspected": 1}
        assert self.apply(item("confirmed", 32))["committed_counts"] == {"corroborated": 1}
        assert state() == ("withdrawn", 2, Decimal(8))
        assert self.apply(item("historical-reappearance", 30.5, [row]))["committed_counts"] == {
            "stale": 1
        }
        assert state() == ("withdrawn", 2, Decimal(8))
        assert self.apply(item("returns-after-confirmation", 33, [row]))["committed_counts"] == {
            "reappearance": 1
        }
        assert state() == ("present", 3, Decimal(8))
        other_event = start + timedelta(minutes=15)
        other = observation("5", event=other_event, identifier=56)
        assert self.apply(item("retained-old", 34, [row, other]))["committed_counts"] == {
            "initial": 1,
            "unchanged": 1,
        }
        assert self.apply(item("retention-horizon", 2200))["committed_counts"] == {}
        assert self.query(
            "SELECT state FROM water.current_observations WHERE event_time = %s", (other_event,)
        ) == [("present",)]
        assert self.apply(item("second-key-suspicion", 35, [row]))["committed_counts"] == {
            "suspected": 1,
            "unchanged": 1,
        }
        assert self.apply(item("second-key-withdrawal", 36, [row]))["committed_counts"] == {
            "corroborated": 1,
            "unchanged": 1,
        }
        assert self.query(
            "SELECT state FROM water.current_observations WHERE event_time = %s", (other_event,)
        ) == [("withdrawn",)]
        return {"synthetic_transitions": ["suspected", "reappeared", "corroborated", "reappeared"]}

    def transaction_failures(self):
        start = START + 3 * HOUR
        artifact = self.capture(
            "fault-transaction",
            [observation("22", event=start, identifier=70)],
            start=start,
            end=start + HOUR,
            offset=25,
            reason="recurring",
        )
        before = warehouse_fingerprint(self.synthetic, include_attempts=False)
        for step in (
            "after_staging",
            "after_receipt",
            "after_current",
            "after_versions",
            "after_coverage",
        ):
            result = self.apply(artifact, fault=fail_at(step))
            assert result["status"] == "rolled_back" and result["diagnostic_recorded"], result
            assert warehouse_fingerprint(self.synthetic, include_attempts=False) == before
        unknown = self.apply(artifact, fault=fail_at("after_commit"))
        assert unknown["status"] == "commit_unknown", unknown
        snapshot = warehouse_fingerprint(self.synthetic, include_attempts=False)
        assert snapshot != before
        assert self.query("""
            SELECT receipt_id, counts FROM water_ops.receipt WHERE execution_id = 'fault-transaction'
            """)[0][1] == {"initial": 1}
        resolved = self.apply(artifact)
        assert resolved["status"] == "replayed" and resolved["checkpoint_after"] == utc_text(
            start + HOUR
        )
        assert self.query(
            """
            SELECT attempt_id::text FROM water_ops.receipt WHERE receipt_id = %s
            """,
            (resolved["receipt_id"],),
        ) == [(unknown["attempt_id"],)]
        assert warehouse_fingerprint(self.synthetic, include_attempts=False) == snapshot
        return {"rollback_points": 5, "lost_acknowledgments_resolved": 1}

    def concurrency(self):
        left = START + 7 * HOUR
        row = observation("15", event=left, identifier=61)
        main = self.capture("concurrent-main", [row], start=left, end=left + HOUR, offset=36)
        overlap = self.capture(
            "concurrent-overlap", [row], start=left - HOUR / 2, end=left + HOUR, offset=37
        )
        other = self.capture(
            "concurrent-other",
            [observation("6", event=left, identifier=62, series=SECOND)],
            series=SECOND,
            start=left,
            end=left + HOUR,
            offset=37,
        )
        acquired, release = Event(), Event()

        def hold(phase):
            if phase == "after_staging":
                acquired.set()
                if not release.wait(20):
                    raise RuntimeError("validation barrier timeout")

        with ThreadPoolExecutor(max_workers=1) as pool:
            running = pool.submit(self.apply, main, fault=hold)
            try:
                assert acquired.wait(10)
                for item in (main, overlap, other):
                    assert self.apply(item)["status"] == "busy"
            finally:
                release.set()
            main_result = running.result(timeout=12)
            assert main_result["status"] == "applied", main_result
        assert self.apply(main)["receipt_id"] == main_result["receipt_id"]
        assert self.apply(overlap)["status"] == "applied"
        assert self.apply(other)["status"] == "applied"
        disconnect = self.capture(
            "connection-release", start=left + HOUR, end=left + 2 * HOUR, offset=38
        )
        terminate = self.capture(
            "termination-release", start=left + 2 * HOUR, end=left + 3 * HOUR, offset=38
        )
        with (
            self.synthetic.connect("water_ingest") as abandoned,
            self.synthetic.connect("water_ingest") as peer,
        ):
            abandoned.execute("BEGIN")
            admit(abandoned)
            assert self.apply(disconnect)["status"] == "busy"
            abandoned.execute("ROLLBACK")
            assert self.apply(disconnect)["status"] == "applied"
            abandoned.execute("BEGIN")
            admit(abandoned)
            assert self.apply(terminate)["status"] == "busy"
            pid = abandoned.info.backend_pid
            assert peer.execute("SELECT pg_terminate_backend(%s, 3000)", (pid,)).fetchone() == (
                True,
            )
            # Detect termination before entering the connection context manager's exit.
            abandoned.close()
        assert self.apply(terminate)["status"] == "applied"
        return {
            "refused_competitors": 5,
            "retry_after_rollback": True,
            "retry_after_termination": True,
        }

    def performance(self):
        start = START + 10 * timedelta(days=1)
        timings = []
        distinct = 0
        clock = monotonic()
        for day in range(10):
            left = start + day * timedelta(days=1)
            rows = [
                observation(
                    "7.5", event=left + timedelta(minutes=15 * i), identifier=1000 + 96 * day + i
                )
                for i in range(96)
            ]
            artifact = self.capture(
                f"benchmark-{day}",
                rows,
                start=left,
                end=left + timedelta(days=1),
                offset=500 + day * 24,
            )
            result = self.apply(artifact)
            assert result.get("committed_counts") == {"initial": 96}, result
            timings.append(
                {
                    k: result[k]
                    for k in ("stage_seconds", "reconcile_seconds", "transaction_seconds")
                }
            )
            distinct += 96
        before = monotonic()
        replay = self.apply(artifact)
        replay_seconds = monotonic() - before
        assert replay["status"] == "replayed"
        left = start + 9 * timedelta(days=1)
        rows[0]["properties"]["value"] = "8"
        result = self.apply(
            self.capture(
                "benchmark-updated", rows, start=left, end=left + timedelta(days=1), offset=750
            )
        )
        assert result.get("committed_counts") == {"revision": 1, "unchanged": 95}, result
        assert self.query(
            "SELECT count(*) FROM water.observation WHERE event_time >= %s", (start,)
        ) == [(960,)]
        with self.synthetic.connect("water_owner") as conn:
            conn.execute("ANALYZE water.observation")
        plan = self.query(
            """
            EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
            SELECT event_time, version FROM water.observation WHERE source_system = 'usgs'
            AND series_id = %s AND event_time >= %s AND event_time < %s
            """,
            (SERIES.series_id, left, left + timedelta(days=1)),
        )[0][0][0]
        sizes = dict(
            self.query("""
            SELECT name, pg_total_relation_size(name::regclass) FROM unnest(ARRAY[
                'water.observation','water.observation_version','water_ops.receipt','water_ops.lineage'
            ]) AS relations(name)
            """)
        )
        return {
            "unique_synthetic_rows": distinct,
            "updated": 1,
            "seconds": round(monotonic() - clock, 6),
            "replay_seconds": round(replay_seconds, 6),
            "batch_timings": timings,
            "table_bytes": sizes,
            "query": plan,
        }


def fail_at(expected):
    def inject(actual):
        if actual == expected:
            raise RuntimeError("controlled validation failure")

    return inject


def warehouse_fingerprint(database, *, include_attempts=True):
    tables = [
        "water.location",
        "water.series",
        "water.roster_series",
        "water.observation",
        "water.observation_version",
        "water.source_uuid",
        "water_ops.roster",
        "water_ops.execution",
        "water_ops.receipt",
        "water_ops.raw_page",
        "water_ops.lineage",
        "water_ops.checkpoint",
        "water_ops.absence",
    ]
    if include_attempts:
        tables += ["water_ops.attempt", "water_ops.quarantine"]
    result = {}
    with database.connect("water_owner") as conn:
        for table in tables:
            digest = hashlib.sha256()
            count = 0
            for (row,) in conn.execute(f"SELECT row_to_json(t)::text FROM {table} t ORDER BY 1"):
                digest.update(row.encode())
                digest.update(b"\n")
                count += 1
            result[table] = {"sha256": digest.hexdigest(), "rows": count}
    return result


def run_step(name, run):
    try:
        result = run()
    except Exception as error:
        reason = error.code if isinstance(error, WarehouseError) else type(error).__name__
        stack = extract_tb(error.__traceback__)
        location = next(
            (
                frame
                for frame in reversed(stack)
                if Path(frame.filename).name
                in {"warehouse_gate.py", "loader.py", "database.py", "artifacts.py"}
            ),
            stack[0],
        )
        failure = {
            "step": name,
            "status": "failed",
            "reason": reason,
            "location": f"{Path(location.filename).name}:{location.lineno}",
        }
        if sqlstate := getattr(error, "sqlstate", None):
            failure["sqlstate"] = sqlstate
        print(encode_json(failure).decode().strip(), flush=True)
        return False
    print(
        encode_json({"step": name, "status": "passed", "result": result}).decode().strip(),
        flush=True,
    )
    return True


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("operation", choices=("preflight", "run", "persistence"))
    p.add_argument("--work", type=Path, default=Path("/work"))
    p.add_argument("--archives", type=Path, default=Path("/archives"))
    args = p.parse_args()
    if args.operation == "preflight":

        def preflight():
            import platform

            import psycopg
            from psycopg import pq

            assert platform.python_version() == "3.12.16"
            assert psycopg.__version__ == "3.3.9" and pq.__impl__ == "binary"
            assert os.name == "posix" and __debug__
            archived_artifacts(args.archives, args.work, extract=False)
            return {
                "python": platform.python_version(),
                "psycopg": psycopg.__version__,
                "psycopg_impl": pq.__impl__,
                "archives_checked": len(ARCHIVES),
            }

        return 0 if run_step("archive_and_runtime_preflight", preflight) else 1
    gate = Gate(args.work)
    fingerprints = args.work / "fingerprints.json"
    if args.operation == "persistence":

        def compare():
            previous = json.loads(fingerprints.read_bytes())
            current = {
                name: warehouse_fingerprint(db)
                for name, db in (("genuine", gate.genuine), ("synthetic", gate.synthetic))
            }
            assert previous == current
            return {name: len(tables) for name, tables in current.items()}

        return 0 if run_step("container_recreation_persistence", compare) else 1
    steps = (
        ("migration_and_roles", gate.migration_and_roles),
        ("genuine_pilot", lambda: gate.genuine_pilot(args.archives)),
        ("synthetic_versions_and_identity", gate.versions_and_identity),
        ("synthetic_coverage_and_quality", gate.coverage_and_quality),
        ("synthetic_withdrawals", gate.withdrawals),
        ("transaction_rollback_and_lost_ack", gate.transaction_failures),
        ("independent_session_concurrency", gate.concurrency),
        ("bounded_performance", gate.performance),
    )
    for name, run in steps:
        if not run_step(name, run):
            return 1
    fingerprints.write_bytes(
        encode_json(
            {
                name: warehouse_fingerprint(db)
                for name, db in (("genuine", gate.genuine), ("synthetic", gate.synthetic))
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
