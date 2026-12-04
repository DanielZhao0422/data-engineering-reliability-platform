"""Bounded offline fixture transport, fault injections and independent database assertions."""

import json
import os
import platform
import shutil
import subprocess
import sys
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import parse_qsl, urlencode, urlsplit
from uuid import UUID

from warehouse_fixtures import HOUR, SECOND, SERIES, START, capture, observation, roster

from water_reliability.analytics.build import ARTIFACT_LIMIT, artifact_evidence, evidence_inventory
from water_reliability.analytics.contracts import MODELS, schemas
from water_reliability.analytics.release import export
from water_reliability.config import load_settings
from water_reliability.contracts import parse_timestamp
from water_reliability.orchestration.cli import credentials, health, main
from water_reliability.orchestration.configuration import Runtime
from water_reliability.orchestration.quota import DurableQuota, Limits, usage
from water_reliability.orchestration.state import TASKS, child, workflow_id
from water_reliability.orchestration.workflow import Workflow, archive_plan
from water_reliability.raw_storage import decode_json, encode_json, read_bounded
from water_reliability.request_guard import request_scope
from water_reliability.transport import AcquisitionError, Response
from water_reliability.warehouse.archived import PILOT_MANIFESTS, PILOT_RUN
from water_reliability.warehouse.database import LOCK_KEY, Database
from water_reliability.warehouse.loader import initialize_checkpoints, load

BAD_PROJECT = Path("/opt/airflow/gate/evidence/fixture-bad-project")


class Fixture:
    def __init__(self, scenario):
        self.scenario = scenario
        self.calls = {}

    def __call__(self, url, budget, cap, _deadline, **_):
        params = request_scope(url)
        name = params["time_series_id"]
        calls = self.calls.get(name, 0) + 1
        self.calls[name] = calls
        status, retry, error = 200, None, None
        if self.scenario == "rate":
            body, status, retry = b"{}", 429, 2
        elif self.scenario == "incomplete" and name == SECOND.series_id:
            body = b"{"
        elif self.scenario == "initial" and name == SERIES.series_id and calls == 1:
            body, status = b"{}", 503
        else:
            start, end = (parse_timestamp(value) for value in params["datetime"].split("/"))
            end_sample = end - HOUR
            series = SERIES if name == SERIES.series_id else SECOND
            index = int((end_sample - START) / HOUR)
            features, links = [], []
            if (
                self.scenario in {"initial", "conflict"}
                and name == SERIES.series_id
                and "cursor" not in params
            ):
                parts = urlsplit(url)
                continuation = urlencode([*parse_qsl(parts.query), ("cursor", "fixture-page-two")])
                links = [{"rel": "next", "href": parts._replace(query=continuation).geturl()}]
                features = [
                    observation(
                        "7",
                        event=max(start, end_sample),
                        series=series,
                        identifier=100 + index * 2,
                    )
                ]
            elif self.scenario != "absence" and not (
                self.scenario == "initial" and name == SECOND.series_id
            ):
                features = [
                    observation(
                        str(7 + index + (self.scenario in {"conflict", "revision"})),
                        event=max(start, end_sample),
                        series=series,
                        identifier=100 + index * 2 + (series == SECOND),
                    )
                ]
            body = encode_json(
                {
                    "type": "FeatureCollection",
                    "features": features,
                    "links": links,
                    "numberReturned": len(features),
                }
            )
        if len(body) > min(cap, budget.bytes_remaining):
            body, error = b"", "response_byte_limit"
        budget.account_chunk(len(body))
        return Response(status, body, datetime.now(UTC), "application/json", retry, error)


@dataclass(frozen=True)
class FixtureRuntime(Runtime):
    scenario: str = "initial"

    def inputs(self):
        return load_settings(self.settings_path), roster()

    def transport(self, _settings):
        return Fixture(self.scenario)


class FixtureWorkflow(Workflow):
    @property
    def dbt_project(self):
        return BAD_PROJECT if self.runtime.scenario == "quality" else super().dbt_project

    def acquire(self):
        result = super().acquire()
        if self.runtime.scenario == "initial" and self.attempt == 1:
            os._exit(76)  # Raw terminal markers are durable before Airflow receives a result.
        return result

    def reconcile(self):
        if self.runtime.scenario != "busy":
            return super().reconcile()
        with closing(self.database.connect("water_ingest")) as holder:
            holder.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
            return super().reconcile()

    def publish(self):
        if self.runtime.scenario == "publish_busy":
            with closing(self.database.connect("water_ingest")) as holder:
                holder.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
                return super().publish()
        if self.runtime.scenario == "stale":
            path = self.runtime.raw / "later-load"
            artifact = capture(path, "advance-generation", start=START, end=START + HOUR)
            result = load(lambda: self.database.connect("water_ingest"), *artifact, self.roster)
            assert result["status"] == "applied"
        result = super().publish()
        if self.runtime.scenario == "lost_ack" and self.attempt == 1:
            os._exit(76)  # The publication transaction and operation receipt committed.
        return result


def prepare():
    started = monotonic()
    operation, expected = "python_version", "3.12.16"

    def check(name, wanted, actual):
        nonlocal operation, expected
        operation, expected = name, wanted
        print(json.dumps({"operation": name, "expected": wanted, "actual": actual}), flush=True)
        return actual == wanted

    try:
        print(
            json.dumps(
                {
                    "python_executable": sys.executable,
                    "uid": getattr(os, "getuid", lambda: None)(),
                    "cwd": os.getcwd(),
                }
            ),
            flush=True,
        )
        if not check(operation, expected, platform.python_version()):
            return 1
        for name, wanted in {
            "psycopg": "3.3.9",
            "psycopg-binary": "3.3.9",
            "dbt-core": "1.12.8",
            "dbt-postgres": "1.11.0",
            "dbt-core-experimental-parser": "2.0.11",
        }.items():
            try:
                installed = version(name)
            except PackageNotFoundError:
                installed = None
            if not check(f"package:{name}", wanted, installed):
                return 1
        operation, expected = "psycopg_implementation", "binary"
        from psycopg import pq

        if not check(operation, expected, pq.__impl__):
            return 1
        dbt = Path(sys.executable).with_name("dbt")
        if not check("dbt_entrypoint", True, dbt.is_file() and os.access(dbt, os.X_OK)):
            return 1
        operation, expected = "venv_pip_check", 0
        result = subprocess.run(
            [sys.executable, "-m", "pip", "check"], capture_output=True, timeout=20, check=False
        )
        if not check(operation, expected, result.returncode):
            return 1
        operation, expected = "archive_plan", 2
        runtime = Runtime.from_env()
        _, approved = runtime.inputs()
        plan = archive_plan(runtime.archive_root, approved, parse_timestamp("2026-11-15T01:00:00Z"))
        if not check(operation, expected, len(plan["batches"])):
            return 1
        operation, expected = "prepare_fixture_project", "ready"
        shutil.copytree("/repo/analytics/dbt", BAD_PROJECT)
        (BAD_PROJECT / "tests/fixture_must_fail.sql").write_text("select 1 as failure\n")
        check(operation, expected, "ready")
        operation, expected = "postgresql_version", "170012"
        db = Database.from_env()
        with credentials(), closing(db.connect("water_ingest")) as conn:
            if not check(
                operation, expected, conn.execute("SHOW server_version_num").fetchone()[0]
            ):
                return 1
            operation, expected = "initialize_fixture_checkpoints", 2
            return int(
                not check(operation, expected, len(initialize_checkpoints(conn, roster(), START)))
            )
    except Exception as error:
        # Exception strings can contain paths or credentials.
        print(
            json.dumps(
                {
                    "operation": operation,
                    "expected": expected,
                    "actual": type(error).__name__,
                    "status": "failed",
                }
            ),
            flush=True,
        )
        return 1
    finally:
        print(json.dumps({"elapsed_seconds": round(monotonic() - started, 3)}), flush=True)


def snapshot(database):
    state = health(database, "fixture" if database.name == "water_synthetic" else "archive")
    with closing(database.connect("water_orchestrate")) as conn:
        ledger = conn.execute(
            """
            SELECT count(*), count(*) FILTER (WHERE disposition='pending'),
                count(*) FILTER (WHERE http_status=429)
            FROM orchestration_ops.request
            """
        ).fetchone()
        steps = conn.execute(
            """
            SELECT w.run_id, a.task, a.try_number, a.status, a.result
            FROM orchestration_ops.task_attempt a JOIN orchestration_ops.workflow w USING(workflow_id)
            ORDER BY w.created_at, a.started_at
            """
        ).fetchall()
        intents = conn.execute(
            """
            SELECT w.run_id, i.name, i.value
            FROM orchestration_ops.intent i JOIN orchestration_ops.workflow w USING(workflow_id)
            ORDER BY w.created_at, i.name
            """
        ).fetchall()
        versions = conn.execute("SELECT count(*) FROM water.current_observations").fetchone()[0]
    compact = {
        k: state[k]
        for k in (
            "warehouse_generation",
            "publication",
            "request_budget",
            "checkpoints",
        )
    }
    compact["checkpoints"] = [
        {
            k: row[k]
            for k in ("roster_sha256", "series_id", "anchor", "covered_until", "latest_valid_event")
        }
        for row in state["checkpoints"]
    ]
    return {
        **compact,
        "ledger": ledger,
        "observations": versions,
        "tasks": steps,
        "intents": intents,
    }


ARCHIVE_START = parse_timestamp("2026-11-15T00:00:00Z")
ARCHIVE_END = parse_timestamp("2026-11-15T01:00:00Z")
ARCHIVE_DAILY = {
    "45679625c808404186ccc40c5272725b": (650, Decimal("650"), 650),
    "cb4b2f6c17dd434c8f88b0cf7e998e77": (298, Decimal("299.5"), 301),
}


def check_archive_export(payload, release_id):
    header, *rows = (json.loads(line, parse_float=Decimal) for line in payload.splitlines())
    assert header["type"] == "release" and header["release"]["release_id"] == release_id
    assert all(row["type"] == "row" and row["release_id"] == release_id for row in rows)
    counts = Counter(row["model"] for row in rows)
    assert counts.keys() == MODELS.keys()
    assert counts == {
        name: info["rows"] for name, info in header["release"]["output_inventory"].items()
    }
    daily = {}
    for row in rows:
        data = row["data"]
        if row["model"] == "discharge_daily":
            if data["series_id"] in ARCHIVE_DAILY:
                assert (
                    data["valid_count"],
                    data["provisional_count"],
                    data["expected_slots"],
                    data["queried_slots"],
                    data["missing_queried_slots"],
                    data["queried_seconds"],
                ) == (4, 4, 4, 4, 0, 3600)
                daily[data["series_id"]] = (
                    data["min_discharge"],
                    data["mean_discharge"],
                    data["max_discharge"],
                )
            else:
                assert data["queried_slots"] == 0 and data["queried_valid_fraction"] is None
        elif row["model"] == "revision_events":
            assert data["transition"] == "initial"
        elif row["model"] == "series_freshness":
            assert data["recurring_covered_until"] is None
    assert daily == ARCHIVE_DAILY and counts["revision_events"] == 8
    return {"release": header["release"], "rows": dict(counts), "discharge": daily}


def check_archive(database, actual):
    dag_id, run_id = "water_reliability_pipeline", "archive"
    identity = workflow_id(dag_id, run_id)
    assert actual["observations"] == 8 and actual["ledger"] == (0, 0, 0)
    assert actual["checkpoints"] == [], "archived pilot created a recurring checkpoint"
    attempts = actual["tasks"]
    assert all(
        run == run_id and status in {"success", "retryable"} for run, _, _, status, _ in attempts
    )
    assert tuple(task for _, task, _, status, _ in attempts if status == "success") == TASKS
    intents = {name: value for run, name, value in actual["intents"] if run == run_id}
    with closing(database.connect("water_orchestrate")) as conn:
        workflow = conn.execute(
            "SELECT workflow_id, dag_id, run_id, cutoff, mode FROM orchestration_ops.workflow"
        ).fetchall()
    assert workflow == [(identity, dag_id, run_id, ARCHIVE_END, "archive")]

    with closing(database.connect("water_freeze")) as conn:
        current = conn.execute(
            """SELECT series_id, count(*), count(*) FILTER (
                   WHERE state='present' AND version=1 AND approval_status='Provisional'
                       AND event_time >= %s AND event_time < %s)
               FROM water.current_observations GROUP BY series_id""",
            (ARCHIVE_START, ARCHIVE_END),
        ).fetchall()
        versions = conn.execute(
            """SELECT count(*), count(*) FILTER (WHERE version=1 AND transition='initial')
               FROM water.observation_version"""
        ).fetchone()
        receipts = conn.execute(
            """SELECT receipt_id, series_id, manifest_sha, execution_id, reason, window_start,
                      window_end, records, checkpoint_before, checkpoint_after
               FROM water_ops.receipt ORDER BY receipt_id"""
        ).fetchall()
    assert set(current) == {(series, 4, 4) for series in PILOT_MANIFESTS}
    assert versions == (8, 8), "archive version history differs from the genuine pilot"
    assert len(receipts) == 2 and {r[1]: r[2] for r in receipts} == PILOT_MANIFESTS
    assert all(
        row[3:] == (PILOT_RUN, "pilot", ARCHIVE_START, ARCHIVE_END, 4, None, None)
        for row in receipts
    )
    assert {row[0] for row in receipts} == {
        value["receipt_id"] for value in intents["reconcile"]["loads"].values()
    }

    pointer = actual["publication"]
    release_id = pointer["release_id"]
    candidate_id = UUID(release_id)
    operation = child(identity, "publish")
    assert (
        actual["warehouse_generation"]
        == pointer["generation"]
        == pointer["highest_generation"]
        == 2
    )
    assert pointer["epoch"] == 1 and parse_timestamp(pointer["published_through"]) == ARCHIVE_END
    assert intents["freeze"]["candidate_id"] == release_id
    assert intents["seal"]["candidate_id"] == release_id and intents["seal"]["state"] == "validated"
    assert intents["publish"]["status"] in {"committed", "replayed"} and intents["publish"][
        "operation_id"
    ] == str(operation)
    report = actual["tasks"][-1][4]["step_result"]
    assert report == intents["report"] and report["status"] == "published"
    assert report["release_id"] == report["current_release_id"] == release_id
    assert (report["generation"], report["epoch"]) == (2, 1)

    with closing(database.connect("water_publish")) as conn:
        candidate = conn.execute(
            """SELECT state, generation, validated_at, outputs, build_evidence
               FROM analytics_ops.candidate WHERE candidate_id=%s""",
            (candidate_id,),
        ).fetchone()
        publication = conn.execute(
            """SELECT operation_id, action, release_id, previous_release_id, expected_epoch,
                      resulting_epoch, generation, highest_generation, published_through
               FROM analytics_ops.publication_receipt"""
        ).fetchall()
    assert candidate and candidate[:2] == ("published", 2) and candidate[2] is not None
    assert candidate[3] == intents["seal"]["outputs"]
    assert publication == [(operation, "publish", candidate_id, None, 0, 1, 2, 2, ARCHIVE_END)]

    evidence = Runtime.from_env().evidence
    dbt_dir = evidence / candidate_id.hex
    dbt = candidate[4]
    assert set(dbt) == {"run", "test"}
    assert evidence_inventory(dbt_dir) == {
        f"{phase}/{kind}": digest
        for phase, invocation in dbt.items()
        for kind, digest in invocation["artifacts"].items()
    }
    for phase, count in (("run", 5), ("test", 17)):
        manifest, results = (
            decode_json(read_bounded(dbt_dir / phase / filename, ARTIFACT_LIMIT))
            for filename in ("manifest.json", "run_results.json")
        )
        validated = artifact_evidence(manifest, results, phase, schemas(candidate_id)[1])
        assert len(validated["results"]) == count, f"unexpected dbt {phase} result count"
        assert all(dbt[phase][key] == value for key, value in validated.items())
    assert dbt["run"]["invocation_id"] != dbt["test"]["invocation_id"]

    with closing(database.connect("water_reader")) as conn:
        payload = export(conn, release_id)
    exported = check_archive_export(payload, release_id)
    header = exported["release"]
    assert header["generation"] == 2 and header["output_inventory"] == candidate[3]
    assert parse_timestamp(header["window_start"]) == ARCHIVE_START
    assert parse_timestamp(header["window_end"]) == ARCHIVE_END
    (evidence / "archive-release.ndjson").write_bytes(payload)
    return {
        "workflow_id": str(identity),
        "current_by_series": sorted(current),
        "versions": versions,
        "warehouse_receipts": receipts,
        "candidate_validated_at": candidate[2],
        "dbt": dbt,
        "publication_receipt": publication[0],
        "export": exported,
    }


def check(run):
    database = Database.from_env()
    actual = snapshot(database)
    pointer = actual["publication"]
    if run == "archive":
        actual["archive"] = check_archive(database, actual)
    else:
        task_results = {
            (task, attempt): (state, result)
            for name, task, attempt, state, result in actual["tasks"]
            if name == run
        }
        intents = {key: value for name, key, value in actual["intents"] if name == run}
        if run == "initial":
            assert pointer["epoch"] == 1 and actual["ledger"] == (4, 0, 0)
            assert task_results[("acquire", 1)][1]["reason"] == "worker_interrupted"
            assert task_results[("acquire", 2)][0] == "success"
        elif run == "incomplete":
            assert pointer["epoch"] == 1 and "freeze" not in intents
            assert task_results[("reconcile", 1)][1]["reason"] == "required_load_group_incomplete"
            assert [x["covered_until"].hour for x in actual["checkpoints"]] == [2, 1]
        elif run == "busy":
            assert pointer["epoch"] == 1 and "freeze" not in intents
            assert task_results[("reconcile", 1)][1]["reason"] == "warehouse_busy"
        elif run == "catchup":
            assert pointer["epoch"] == 2 and intents["plan"]["remaining_seconds"] == 7200
            assert {x["covered_until"].hour for x in actual["checkpoints"]} == {2}
        elif run == "quality":
            assert pointer["epoch"] == 2 and "publish" not in intents
            assert task_results[("build", 1)][1]["reason"] == "dbt_test_failed"
            assert {x["covered_until"].hour for x in actual["checkpoints"]} == {3}
        elif run == "stale":
            assert pointer["epoch"] == 2 and actual["warehouse_generation"] > pointer["generation"]
            assert task_results[("publish", 1)][1]["reason"] == "candidate_stale"
        elif run == "publish_busy":
            assert pointer["epoch"] == 2 and "publish" not in intents
            assert task_results[("publish", 1)][1]["reason"] == "warehouse_busy"
            assert task_results[("publish", 2)][1]["reason"] == "warehouse_busy"
            assert {x["covered_until"].hour for x in actual["checkpoints"]} == {5}
        elif run == "lost_ack":
            assert intents["plan"]["recover_publication"] is True and not intents["plan"]["batches"]
            assert pointer["epoch"] == 3 and intents["publish"]["status"] == "replayed"
            assert task_results[("publish", 1)][1]["reason"] == "worker_interrupted"
            assert task_results[("publish", 2)][0] == "success"
        elif run == "rate":
            assert pointer["epoch"] == 3 and actual["ledger"][2] == 1
            assert actual["request_budget"]["cooldown_until"] is not None
            assert {x["reason"] for x in intents["verify"].values()} == {
                "rate_limited",
                "shared_rate_limit_cooldown",
            }
    return actual


def quota_worker():
    db = Database.from_env()
    quota = DurableQuota(
        lambda: db.connect("water_orchestrate"), "independent-worker", limits=Limits(1, 2)
    )
    try:
        quota.debit(0.0)
    except AcquisitionError as error:
        print(str(error), flush=True)
    else:
        print("reserved", flush=True)
        sleep(90)


def quota_boundary():
    db = Database.from_env()

    def connect():
        return db.connect("water_orchestrate")

    with closing(connect()) as conn:
        # Only a disposable workspace uses controlled historical timestamps.
        cooldown = conn.execute("SELECT cooldown_until FROM orchestration_ops.quota").fetchone()[0]
        conn.execute("UPDATE orchestration_ops.quota SET cooldown_until = NULL")
        conn.execute(
            "UPDATE orchestration_ops.request SET charged_at=%s WHERE charged_at IS NOT NULL",
            (START - timedelta(days=2),),
        )
    command = [sys.executable, "-B", __file__, "quota-worker"]
    workers = [subprocess.Popen(command, stdout=subprocess.PIPE, text=True) for _ in range(2)]
    try:
        answers = sorted(worker.stdout.readline().strip() for worker in workers)
    finally:
        for worker in workers:
            if worker.poll() is None:
                worker.terminate()
            worker.wait(timeout=10)
    assert answers == ["durable_attempt_limit", "reserved"]
    with closing(connect()) as conn:
        first = conn.execute(
            "SELECT request_id FROM orchestration_ops.request WHERE charged_at IS NULL"
        ).fetchone()[0]
    quota = DurableQuota(connect, "controlled-boundary", limits=Limits(1, 2))
    assert quota.close_stopped(first)
    with closing(connect()) as conn:
        conn.execute(
            "UPDATE orchestration_ops.request SET charged_at=%s WHERE request_id=%s", (START, first)
        )
        assert usage(conn, START + HOUR - timedelta(microseconds=1)) == (1, 1, 0)
        assert usage(conn, START + HOUR) == (0, 1, 0)
        assert usage(conn, START + timedelta(days=1)) == (0, 0, 0)
        conn.execute(
            "UPDATE orchestration_ops.request SET charged_at=clock_timestamp() - interval '2 hours' WHERE request_id=%s",
            (first,),
        )
    pending = quota.debit(0.0)
    try:
        DurableQuota(connect, "daily-denial", limits=Limits(2, 2)).debit(0.0)
    except AcquisitionError as error:
        assert str(error) == "durable_attempt_limit"
    else:
        raise AssertionError("daily ceiling did not deny admission")
    with closing(connect()) as conn:
        conn.execute("UPDATE orchestration_ops.quota SET cooldown_until=%s", (cooldown,))
    return {
        "workers": answers,
        "pending_request": str(pending),
        "shared_cooldown_seen_in_rate_dag": True,
    }


if __name__ == "__main__":
    command = sys.argv[1]
    if command == "stage":
        os.environ["WATER_DB_NAME"] = "water_synthetic"
        scenario = sys.argv[sys.argv.index("--run") + 1]
        raise SystemExit(
            main(
                workflow_factory=FixtureWorkflow,
                test_runtime=FixtureRuntime(
                    "fixture",
                    Path("/opt/airflow/gate/raw/fixture"),
                    Path("/opt/airflow/gate/evidence/fixture"),
                    Path("/unused"),
                    Path("/unused"),
                    scenario=scenario,
                ),
            )
        )
    if command == "prepare":
        raise SystemExit(prepare())
    with credentials():
        if command == "check":
            print(json.dumps(check(sys.argv[2]), default=str, sort_keys=True))
        elif command == "snapshot":
            print(json.dumps(snapshot(Database.from_env()), default=str, sort_keys=True))
        elif command == "quota-worker":
            quota_worker()
        elif command == "quota-boundary":
            print(json.dumps(quota_boundary(), sort_keys=True))
        else:
            raise SystemExit("invalid verification command")
