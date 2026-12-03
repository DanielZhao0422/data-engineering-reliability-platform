"""Run the isolated analytical gate using the retained dbt runtime and pilot archives."""

import argparse
import json
import platform
import shutil
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path
from time import monotonic
from uuid import uuid4

from warehouse_fixtures import HOUR, MISSING, SECOND, SERIES, START, capture, observation, roster

from warehouse_gate import Gate, archived_artifacts, run_step
from water_reliability.analytics.build import build
from water_reliability.analytics.cli import MIGRATIONS
from water_reliability.analytics.contracts import (
    DBT_PROJECT,
    MODELS,
    Scope,
    project_digest,
    schemas,
)
from water_reliability.analytics.release import abandon, change_release, current, export, validate
from water_reliability.analytics.snapshot import INPUTS, fingerprint, freeze
from water_reliability.contracts import utc_text
from water_reliability.raw_storage import encode_json, sha256
from water_reliability.warehouse.artifacts import ROSTER_DIGEST, WarehouseError
from water_reliability.warehouse.database import admit, migrate
from water_reliability.warehouse.loader import initialize_checkpoints, load

DAY = timedelta(days=1)


def expect_failure(code, operation):
    try:
        operation()
    except WarehouseError as error:
        assert error.code == code, error.code
    else:
        raise AssertionError(f"expected {code}")


def fault_at(point):
    def raise_at(phase):
        if phase == point:
            raise RuntimeError("controlled analytical fault")

    return raise_at


def expect_fault(operation):
    try:
        operation()
    except RuntimeError as error:
        assert str(error) == "controlled analytical fault"
    else:
        raise AssertionError("expected analytical fault")


class AnalyticalGate:
    def __init__(self, work, evidence):
        baseline = Gate(work)
        self.baseline = baseline
        self.genuine = baseline.genuine
        self.synthetic = baseline.synthetic
        self.work = work
        self.evidence = evidence

    def initialize(self):
        for db in (self.genuine, self.synthetic):
            with closing(db.connect("water_owner")) as conn:
                assert conn.execute("SHOW server_version_num").fetchone() == ("170012",)
                assert migrate(conn, Path("warehouse/migrations")) == ["0001_warehouse.sql"]
                assert migrate(conn, MIGRATIONS, schema="analytics_ops") == ["0001_publication.sql"]
                assert migrate(conn, MIGRATIONS, schema="analytics_ops") == []
        return {"databases": 2, "postgres_version_num": 170012}

    def scope(self, roster_sha, start, end, required, *, required_end=None):
        now = datetime.now(UTC)
        return Scope.parse(
            roster_sha,
            utc_text(start),
            utc_text(end),
            utc_text(now),
            utc_text(now - DAY),
            required_series=required,
            required_window=(utc_text(start), utc_text(required_end or end)),
        )

    def freeze(self, database, scope, *, project=DBT_PROJECT):
        candidate = uuid4()
        with closing(database.connect("water_freeze")) as conn:
            started = monotonic()
            summary = freeze(conn, candidate, scope, digest=project_digest(project))
            snapshot_seconds = round(monotonic() - started, 6)
            assert (
                freeze(conn, candidate, scope, digest=project_digest(project))["state"] == "frozen"
            )
        return candidate, {**summary, "snapshot_seconds": snapshot_seconds}

    def build(self, database, candidate, *, project=DBT_PROJECT, seal=True):
        with closing(database.connect("water_publish")) as conn:
            result = build(conn, database, candidate, self.evidence, project=project)
            if seal:
                assert validate(conn, candidate, self.evidence)["state"] == "validated"
        return result

    def pointer(self, database):
        with closing(database.connect("water_reader")) as conn:
            return current(conn)

    def published(self, database, release, *, filename=None):
        with closing(database.connect("water_reader")) as conn:
            payload = export(conn, release)
        if filename:
            (self.evidence / filename).write_bytes(payload)
        lines = [json.loads(line, parse_float=Decimal) for line in payload.splitlines()]
        assert lines[0]["release"]["release_id"] == str(release)
        assert all(line["release_id"] == str(release) for line in lines[1:])
        products = {name: [] for name in MODELS}
        for line in lines[1:]:
            products[line["model"]].append(line["data"])
        for name, inventory in lines[0]["release"]["output_inventory"].items():
            assert len(products[name]) == inventory["rows"]
        return payload, products

    def publish(self, database, candidate, *, operation=None, **kwargs):
        with closing(database.connect("water_publish")) as conn:
            return change_release(conn, operation or uuid4(), candidate, **kwargs)

    def genuine_pilot(self, archives):
        loaded = self.baseline.genuine_pilot(archives)
        assert loaded == {"current": 8, "initial_versions": 8, "receipts": [1, 2], "replays": 2}
        series_ids = ("45679625c808404186ccc40c5272725b", "cb4b2f6c17dd434c8f88b0cf7e998e77")
        start = datetime(2026, 11, 15, tzinfo=UTC)
        candidate, snapshot = self.freeze(
            self.genuine, self.scope(ROSTER_DIGEST, start, start + HOUR, series_ids)
        )
        assert snapshot["inputs"]["lineage"]["rows"] == 8
        assert snapshot["inputs"]["checkpoints"]["rows"] == 0
        self.build(self.genuine, candidate)
        self.check_roles(candidate)
        receipt = self.publish(self.genuine, candidate)
        assert receipt["epoch"] == 1 and receipt["generation"] == 2
        output, products = self.published(
            self.genuine, candidate, filename="genuine-release.ndjson"
        )
        daily = {row["series_id"]: row for row in products["discharge_daily"]}
        for series, numbers in zip(
            series_ids, ((650, 650, 650, 650), (298, 301, 301, 298)), strict=True
        ):
            row = daily[series]
            assert (
                row["valid_count"],
                row["provisional_count"],
                row["expected_slots"],
                row["queried_slots"],
                row["missing_queried_slots"],
                row["queried_seconds"],
            ) == (4, 4, 4, 4, 0, 3600)
            assert (row["min_discharge"], row["mean_discharge"], row["max_discharge"]) == (
                min(numbers),
                Decimal(sum(numbers)) / len(numbers),
                max(numbers),
            )
        assert len(daily) == 10
        assert all(
            row["queried_slots"] == 0 and row["queried_valid_fraction"] is None
            for key, row in daily.items()
            if key not in series_ids
        )
        assert len(products["revision_events"]) == 8
        assert all(row["transition"] == "initial" for row in products["revision_events"])
        assert all(row["recurring_covered_until"] is None for row in products["series_freshness"])
        return {
            "warehouse": loaded,
            "release": receipt,
            "snapshot": snapshot,
            "green_mean": 650,
            "naselle_mean": 299.5,
            "export_bytes": len(output),
        }

    def check_roles(self, candidate):
        from psycopg import sql
        from psycopg.errors import InsufficientPrivilege

        frozen, output = schemas(candidate)
        for role, statement in (
            ("water_dbt", "UPDATE water.observation SET version = version"),
            ("water_dbt", "INSERT INTO water_ops.receipt DEFAULT VALUES"),
            ("water_dbt", f'DELETE FROM "{frozen}".observations'),
            ("water_reader", f'SELECT * FROM "{frozen}".context'),
            ("water_reader", f'SELECT * FROM "{output}".discharge_daily'),
            ("water_reader", f'CREATE TABLE "{output}".denied (id int)'),
            ("water_reader", "UPDATE analytics_ops.publication SET epoch = 99"),
        ):
            with closing(self.genuine.connect(role)) as conn:
                try:
                    conn.execute(statement)
                except InsufficientPrivilege:
                    pass
                else:
                    raise AssertionError("unexpected analytical role privilege")
        with closing(self.genuine.connect("water_dbt")) as conn:
            assert conn.execute(
                sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(frozen, "observations"))
            ).fetchone() == (8,)

    def apply(self, name, rows=(), **kwargs):
        path, digest = capture(self.work / "synthetic", name, rows, **kwargs)
        return load(lambda: self.synthetic.connect("water_ingest"), path, digest, roster())

    def seed(self):
        with closing(self.synthetic.connect("water_ingest")) as conn:
            initialize_checkpoints(conn, roster(), START)
        self.main_rows = [
            observation(value, event=START + timedelta(minutes=i * 15), identifier=i + 1)
            for i, value in enumerate(("0", None, MISSING, "8"))
        ]
        self.other_rows = [
            observation(
                "2", event=START + timedelta(minutes=i * 15), identifier=11 + i, series=SECOND
            )
            for i in range(4)
        ]
        first = capture(
            self.work / "synthetic", "analytical-first", self.main_rows, reason="bootstrap"
        )

        def connect():
            return self.synthetic.connect("water_ingest")

        assert load(connect, *first, roster())["status"] == "applied"
        assert load(connect, *first, roster())["status"] == "replayed"
        assert (
            self.apply("analytical-second", self.other_rows, series=SECOND, reason="bootstrap")[
                "status"
            ]
            == "applied"
        )
        assert (
            self.apply(
                "analytical-empty",
                start=START + HOUR,
                end=START + 2 * HOUR,
                offset=4,
                reason="recurring",
            )["status"]
            == "applied"
        )
        assert (
            self.apply(
                "analytical-overlap",
                start=START + HOUR / 2,
                end=START + HOUR,
                offset=4,
                reason="recurring",
            )["status"]
            == "applied"
        )
        assert (
            self.apply(
                "analytical-day-two",
                [observation("5", event=START + DAY, identifier=20)],
                start=START + DAY,
                end=START + DAY + HOUR,
                offset=27,
            )["status"]
            == "applied"
        )
        assert (
            self.apply("analytical-invalid", incomplete=True)["reason"] == "incomplete_acquisition"
        )

    def advance(self):
        event = START + timedelta(minutes=45)
        for offset, number, approval, decision in (
            (5, "8.0", "Provisional", "refresh"),
            (6, "8", "Approved", "revision"),
            (7, "9", "Approved", "revision"),
            (8, "8", "Approved", "revision"),
        ):
            feature = observation(number, event=event, identifier=4)
            feature["properties"]["approval_status"] = approval
            assert self.apply(f"analytical-revision-{offset}", [feature], offset=offset)[
                "committed_counts"
            ] == {decision: 1}
        for offset, state in ((9, "suspected"), (10, "corroborated")):
            result = self.apply(
                f"analytical-absence-{offset}",
                self.other_rows[2:],
                offset=offset,
                series=SECOND,
                reason="recent",
            )
            assert result["committed_counts"][state] == 2
        result = self.apply(
            "analytical-reappearance",
            [self.other_rows[0], *self.other_rows[2:]],
            offset=11,
            series=SECOND,
            reason="recent",
        )
        assert result["committed_counts"]["reappearance"] == 1
        for day in range(10):
            start = START + (day + 2) * DAY
            features = [
                observation(
                    "7.5", event=start + timedelta(minutes=15 * i), identifier=1000 + day * 96 + i
                )
                for i in range(96)
            ]
            outcome = self.apply(
                f"analytical-bench-{day}",
                features,
                start=start,
                end=start + DAY,
                offset=(day + 4) * 24,
            )
            assert outcome["committed_counts"] == {"initial": 96}

    def snapshot_and_first_release(self):
        self.seed()
        required = (SERIES.series_id, SECOND.series_id)
        scope = self.scope(
            roster().digest, START, START + 2 * DAY, required, required_end=START + HOUR
        )
        missing = uuid4()
        with closing(self.synthetic.connect("water_freeze")) as conn:
            expect_fault(
                lambda: freeze(
                    conn, missing, scope, before_commit=lambda: fault_at("freeze")("freeze")
                )
            )
        with closing(self.synthetic.connect("water_owner")) as conn:
            assert conn.execute(
                "SELECT to_regnamespace(%s)", (schemas(missing)[0],)
            ).fetchone() == (None,)
            assert conn.execute(
                "SELECT count(*) FROM analytics_ops.candidate WHERE candidate_id = %s", (missing,)
            ).fetchone() == (0,)
        self.r1, first = self.freeze(self.synthetic, scope)
        self.build(self.synthetic, self.r1)
        self.publish(self.synthetic, self.r1)
        self.r1_export, products = self.published(self.synthetic, self.r1)
        rows = [row for row in products["discharge_daily"] if row["series_id"] == SERIES.series_id]
        assert len(rows) == 2
        initial, next_day = sorted(rows, key=lambda row: row["day_utc"])
        assert (
            initial["expected_slots"],
            initial["queried_slots"],
            initial["valid_queried_slots"],
            initial["missing_queried_slots"],
            initial["zero_count"],
            initial["explicit_null_count"],
            initial["missing_value_count"],
            initial["mean_discharge"],
        ) == (96, 8, 2, 4, 1, 1, 1, 4)
        assert (
            next_day["queried_slots"],
            next_day["missing_queried_slots"],
            next_day["mean_discharge"],
        ) == (4, 3, 5)
        stale, stale_snapshot = self.freeze(self.synthetic, scope)
        abandoned, _ = self.freeze(self.synthetic, scope)
        with closing(self.synthetic.connect("water_publish")) as conn:
            conn.execute(
                "UPDATE analytics_ops.candidate SET state='building' WHERE candidate_id=%s",
                (abandoned,),
            )
            assert abandon(conn, abandoned)["state"] == "abandoned"
        self.advance()
        stale_output = self.build(self.synthetic, stale)["outputs"]
        first_output = self.pointer(self.synthetic)
        assert stale_snapshot["generation"] == first_output["generation"]
        assert stale_output["revision_events"]["rows"] == 9
        expect_failure("candidate_stale", lambda: self.publish(self.synthetic, stale))
        assert self.pointer(self.synthetic)["release_id"] == str(self.r1)
        return {
            "first": first,
            "stale": stale_snapshot,
            "abandoned_candidate": str(abandoned),
            "interrupted_snapshot_rolled_back": True,
        }

    def failures(self):
        self.latest_scope = self.scope(
            roster().digest,
            START,
            START + 12 * DAY,
            (SERIES.series_id, SECOND.series_id),
            required_end=START + HOUR,
        )
        cases = {
            "dbt_run_failed": (
                "models/series_catalog.sql",
                "select * from intentional_missing_relation",
            ),
            "dbt_test_failed": ("tests/intentional_quality_failure.sql", "select 1 as failure"),
        }
        for code, (path, sql) in cases.items():
            project = self.work / code
            shutil.copytree(DBT_PROJECT, project)
            (project / path).write_text(sql, encoding="utf-8")
            candidate, _ = self.freeze(self.synthetic, self.latest_scope, project=project)
            expect_failure(code, lambda: self.build(self.synthetic, candidate, project=project))
            expect_failure(
                "candidate_not_validated", lambda: self.publish(self.synthetic, candidate)
            )
            assert self.published(self.synthetic, self.r1)[0] == self.r1_export
            assert self.pointer(self.synthetic)["release_id"] == str(self.r1)
        missing_project = self.work / "dbt_missing_model"
        shutil.copytree(DBT_PROJECT, missing_project)
        (missing_project / "models/revision_events.sql").rename(
            missing_project / "models/unapproved_revision_model.sql"
        )
        for path in missing_project.rglob("*"):
            if path.is_file() and path.suffix in {".sql", ".yml"}:
                source = path.read_text(encoding="utf-8")
                path.write_text(
                    source.replace("revision_events", "unapproved_revision_model"), encoding="utf-8"
                )
        missing, _ = self.freeze(self.synthetic, self.latest_scope, project=missing_project)
        expect_failure(
            "dbt_model_inventory",
            lambda: self.build(self.synthetic, missing, project=missing_project),
        )
        expect_failure("candidate_not_validated", lambda: self.publish(self.synthetic, missing))
        assert self.published(self.synthetic, self.r1)[0] == self.r1_export
        damaged, _ = self.freeze(self.synthetic, self.latest_scope)
        self.build(self.synthetic, damaged, seal=False)
        with closing(self.synthetic.connect("water_dbt")) as conn:
            conn.execute(f'DELETE FROM "{schemas(damaged)[1]}".series_catalog')
        with closing(self.synthetic.connect("water_publish")) as conn:
            expect_failure(
                "candidate_output_mismatch", lambda: validate(conn, damaged, self.evidence)
            )
        assert self.pointer(self.synthetic)["release_id"] == str(self.r1)
        assert self.published(self.synthetic, self.r1)[0] == self.r1_export
        return {"recorded_rejections": [*cases, "dbt_model_inventory", "candidate_output_mismatch"]}

    def promotion(self):
        self.r2, snapshot = self.freeze(self.synthetic, self.latest_scope)
        assert snapshot["inputs"]["observations"]["rows"] == 969
        passed = self.build(self.synthetic, self.r2)
        operation = uuid4()

        def before_commit(phase):
            if phase == "before_commit":
                assert self.pointer(self.synthetic)["release_id"] == str(self.r1)
                raise RuntimeError("controlled analytical fault")

        expect_fault(
            lambda: self.publish(self.synthetic, self.r2, operation=operation, fault=before_commit)
        )
        assert self.pointer(self.synthetic)["release_id"] == str(self.r1)
        with closing(self.synthetic.connect("water_publish")) as holder, holder.transaction():
            admit(holder)
            expect_failure(
                "warehouse_busy", lambda: self.publish(self.synthetic, self.r2, operation=operation)
            )
        started = monotonic()
        expect_fault(
            lambda: self.publish(
                self.synthetic, self.r2, operation=operation, fault=fault_at("after_commit")
            )
        )
        promotion_seconds = round(monotonic() - started, 6)
        receipt = self.publish(self.synthetic, self.r2, operation=operation)
        assert receipt["status"] == "replayed" and receipt["epoch"] == 2
        assert self.pointer(self.synthetic)["release_id"] == str(self.r2)
        started = monotonic()
        output, products = self.published(
            self.synthetic, self.r2, filename="synthetic-release.ndjson"
        )
        export_seconds = round(monotonic() - started, 6)
        assert self.published(self.synthetic, self.r1)[0] == self.r1_export
        events = products["revision_events"]
        assert sum(row["measurement_revision"] for row in events) == 2
        assert sum(row["provisional_to_approved"] for row in events) == 1
        assert sum(row["reversion"] for row in events) == 1
        assert sum(row["transition"] == "withdrawal" for row in events) == 2
        assert sum(row["transition"] == "reappearance" for row in events) == 1
        bench = [
            row
            for row in products["discharge_daily"]
            if row["series_id"] == SERIES.series_id
            and row["day_utc"] >= (START + 2 * DAY).date().isoformat()
        ]
        assert len(bench) == 10 and all(
            (r["valid_count"], r["queried_slots"], r["mean_discharge"]) == (96, 96, Decimal("7.5"))
            for r in bench
        )
        op = products["load_reliability"]
        assert sum(row["receipt_reuses"] for row in op) == 1
        assert sum(row["refreshes"] for row in op) == 1
        assert sum(row["rejected_attempts"] for row in op) == 1
        sizes = {}
        with closing(self.synthetic.connect("water_reader")) as conn:
            consumer_started = monotonic()
            assert conn.execute(
                """
                SELECT count(*) FROM analytics_release.rows
                WHERE release_id = %s AND model = 'discharge_daily'
            """,
                (self.r2,),
            ).fetchone() == (24,)
            consumer_seconds = round(monotonic() - consumer_started, 6)
        with closing(self.synthetic.connect("water_publish")) as conn:
            for model in MODELS:
                sizes[model] = conn.execute(
                    "SELECT pg_total_relation_size(%s::regclass)",
                    (f"{schemas(self.r2)[1]}.{model}",),
                ).fetchone()[0]
        return {
            "snapshot": snapshot,
            "dbt": passed["dbt"],
            "promotion_seconds": promotion_seconds,
            "export_seconds": export_seconds,
            "consumer_query_seconds": consumer_seconds,
            "export_bytes": len(output),
            "candidate_table_bytes": sizes,
            "recovered_receipt": receipt,
            "benchmark_observations": 960,
            "warehouse_observations": 969,
        }

    def rollback(self):
        previous = self.pointer(self.synthetic)
        rollback = self.publish(self.synthetic, self.r1, rollback_epoch=previous["epoch"])
        assert rollback["generation"] < rollback["highest_generation"] and rollback["epoch"] == 3
        assert self.published(self.synthetic, self.r1)[0] == self.r1_export
        assert self.pointer(self.synthetic)["release_id"] == str(self.r1)
        latest, _ = self.freeze(self.synthetic, self.latest_scope)
        self.build(self.synthetic, latest)
        following = self.publish(self.synthetic, latest)
        assert following["epoch"] == 4 and following["generation"] == rollback["highest_generation"]
        assert self.pointer(self.synthetic)["release_id"] == str(latest)
        return {"rollback": rollback, "subsequent_release": following}

    def fingerprints(self):
        from psycopg import Error, sql

        results = {}
        for db in (self.genuine, self.synthetic):
            fingerprints = {}
            with closing(db.connect("water_owner")) as conn:
                candidate_ids = conn.execute(
                    "SELECT candidate_id, state FROM analytics_ops.candidate ORDER BY candidate_id"
                ).fetchall()
                for name in (
                    "schema_migration",
                    "candidate",
                    "release",
                    "release_row",
                    "validated_row",
                    "publication",
                    "publication_receipt",
                ):
                    fingerprints[f"analytics_ops.{name}"] = fingerprint(
                        conn, sql.Identifier("analytics_ops", name)
                    )
            # The publisher already reads private inputs and dbt outputs to validate a candidate.
            with closing(db.connect("water_publish")) as conn:
                for candidate, state in candidate_ids:
                    frozen, output = schemas(candidate)
                    relations = [(frozen, name) for name in ("context", *INPUTS)]
                    if state in {"published", "validated"}:
                        relations.extend((output, model) for model in MODELS)
                    for schema, name in relations:
                        qualified = f"{schema}.{name}"
                        try:
                            fingerprints[qualified] = fingerprint(
                                conn, sql.Identifier(schema, name)
                            )
                        except Error as error:
                            raise WarehouseError(
                                f"fingerprint_read_failed:water_publish:{qualified}:"
                                f"{error.sqlstate or 'no_sqlstate'}"
                            ) from None
            results[db.name] = fingerprints
        return results


def runtime(archives, work):
    from psycopg import pq

    expected = {
        "psycopg": "3.3.9",
        "psycopg-binary": "3.3.9",
        "dbt-core": "1.12.8",
        "dbt-postgres": "1.11.0",
        "dbt-core-experimental-parser": "2.0.11",
    }
    measured = {package: version(package) for package in expected}
    assert measured == expected and pq.__impl__ == "binary" and __debug__
    assert (
        platform.python_version() == "3.12.16"
        and platform.system() == "Linux"
        and platform.machine() == "x86_64"
    )
    integrity = subprocess.run(
        [sys.executable, "-m", "pip", "check"], capture_output=True, timeout=20, check=False
    )
    assert integrity.returncode == 0
    archived_artifacts(archives, work, extract=False)
    return {
        "packages": measured,
        "python": platform.python_version(),
        "archives_checked": 2,
        "dependency_integrity": "passed",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("preflight", "run", "persistence"))
    parser.add_argument("--work", type=Path, default=Path("/work"))
    parser.add_argument("--evidence", type=Path, default=Path("/evidence"))
    parser.add_argument("--archives", type=Path, default=Path("/archives"))
    args = parser.parse_args()
    if args.operation == "preflight":
        return (
            0
            if run_step("analytics_runtime_and_archives", lambda: runtime(args.archives, args.work))
            else 1
        )
    gate = AnalyticalGate(args.work, args.evidence)
    fingerprints = args.evidence / "analytical-fingerprints.json"
    if args.operation == "persistence":

        def compare():
            before = json.loads(fingerprints.read_bytes())
            if before != gate.fingerprints():
                raise WarehouseError("analytical_fingerprint_mismatch")
            return {
                "relations": {database: len(rows) for database, rows in before.items()},
                "inventory_sha256": sha256(fingerprints.read_bytes()),
            }

        return 0 if run_step("analytical_persistence", compare) else 1
    for name, operation in (
        ("migrations_and_runtime", gate.initialize),
        ("genuine_pilot_and_roles", lambda: gate.genuine_pilot(args.archives)),
        ("stable_snapshot_and_first_release", gate.snapshot_and_first_release),
        ("build_test_and_row_failures", gate.failures),
        ("atomic_promotion_and_recovery", gate.promotion),
        ("rollback_and_subsequent_publication", gate.rollback),
    ):
        if not run_step(name, operation):
            return 1

    def prepare_fingerprints():
        inventory = gate.fingerprints()
        content = encode_json(inventory)
        fingerprints.write_bytes(content)
        return {
            "relations": {database: len(rows) for database, rows in inventory.items()},
            "inventory_sha256": sha256(content),
        }

    return 0 if run_step("analytical_fingerprint_preparation", prepare_fingerprints) else 1


if __name__ == "__main__":
    raise SystemExit(main())
