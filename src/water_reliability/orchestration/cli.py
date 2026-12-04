"""Run a single orchestration stage or read local operational health."""

import argparse
import json
import os
import re
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from ..analytics.release import abandon
from ..contracts import parse_timestamp
from ..warehouse.artifacts import WarehouseError
from ..warehouse.database import Database, migrate
from .configuration import Runtime
from .quota import DAILY_ATTEMPTS, HOURLY_ATTEMPTS, DurableQuota, usage
from .state import RETRYABLE, TASKS, State
from .workflow import Workflow


@contextmanager
def credentials():
    roles = ("owner", "ingest", "analyst", "freeze", "dbt", "publish", "reader", "orchestrate")
    values = {
        role: os.environ[f"WATER_{role.upper()}_PASSWORD"]
        for role in roles
        if f"WATER_{role.upper()}_PASSWORD" in os.environ
    }
    if not values:
        yield
        return
    if any(not re.fullmatch("[a-f0-9]{48}", value) for value in values.values()):
        raise WarehouseError("invalid_runtime_password")
    previous = os.environ.get("PGPASSFILE")
    with TemporaryDirectory(prefix="water-pgpass-") as folder:
        path = Path(folder) / "pgpass"
        database = Database.from_env()
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            for role, value in values.items():
                stream.write(f"{database.host}:{database.port}:*:water_{role}:{value}\n")
        os.environ["PGPASSFILE"] = str(path)
        try:
            yield
        finally:
            if previous is None:
                os.environ.pop("PGPASSFILE", None)
            else:
                os.environ["PGPASSFILE"] = previous


def classification(error, step):
    if isinstance(error, WarehouseError):
        return error.code
    if type(error).__module__.split(".")[0] == "psycopg":
        from psycopg import InterfaceError, OperationalError

        state = getattr(error, "sqlstate", None)
        if isinstance(error, (InterfaceError, OperationalError)) and (
            state is None or state.startswith("08")
        ):
            return "database_outcome_uncertain" if step == "publish" else "database_unavailable"
        if state in {"40001", "40P01", "55P03"}:
            return "database_unavailable"
        return "database_statement_failed"
    if isinstance(error, (OSError, ValueError, KeyError, TypeError)):
        return "invalid_local_input"
    return "task_execution_failed"


def execute_stage(database, runtime, args, *, workflow_factory=Workflow):
    with closing(database.connect("water_orchestrate")) as conn:
        state = State(conn, args.dag, args.run, parse_timestamp(args.cutoff), runtime.mode)
        with state.admission():
            state.start(args.step, args.attempt)
            try:
                workflow = workflow_factory(database, runtime, state, args.attempt)
                result = workflow.run(args.step)
                state.remember(args.step, result)
            except Exception as error:
                reason = classification(error, args.step)
                outcome = {"reason": reason}
                status = "retryable" if reason in RETRYABLE else "failed"
            else:
                status = "success"
                outcome = {"step_result": result if args.step == "report" else None}
            state.finish(args.step, args.attempt, status, outcome)
    return {"status": status, "workflow_id": str(state.identity), "task": args.step, **outcome}


def health(database, mode):
    with closing(database.connect("water_orchestrate")) as conn, conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        now = conn.execute("SELECT transaction_timestamp()").fetchone()[0]
        hourly, daily, pending = usage(conn, now)
        cooldown = conn.execute(
            "SELECT cooldown_until FROM orchestration_ops.quota WHERE singleton"
        ).fetchone()[0]
        generation = conn.execute(
            "SELECT coalesce(max(receipt_id), 0) FROM water_ops.receipt"
        ).fetchone()[0]
        pointer = conn.execute(
            "SELECT to_jsonb(r) FROM analytics_release.current_release r"
        ).fetchone()
        series = conn.execute(
            """
            SELECT roster_sha, series_id, anchor, covered_until,
                   (SELECT max(event_time) FROM water.current_observations o
                    WHERE (o.source_system, o.series_id) = (c.source_system, c.series_id)
                      AND o.state = 'present' AND o.measurement IS NOT NULL)
            FROM water_ops.checkpoint c ORDER BY roster_sha, source_system, series_id
            """
        ).fetchall()
        latest = conn.execute(
            """
            SELECT to_jsonb(r) FROM (
                SELECT w.workflow_id, w.dag_id, w.run_id, w.created_at, w.cutoff, w.mode
                FROM orchestration_ops.workflow w ORDER BY w.created_at DESC LIMIT 1
            ) r
            """
        ).fetchone()
        last_publication = conn.execute(
            """
            SELECT result -> 'step_result' FROM orchestration_ops.task_attempt
            WHERE task = 'report' AND status = 'success' AND
                result -> 'step_result' ->> 'status' = 'published'
            ORDER BY finished_at DESC LIMIT 1
            """
        ).fetchone()
        failures = conn.execute(
            """
            SELECT workflow_id, task, try_number, status, result ->> 'reason', finished_at
            FROM orchestration_ops.task_attempt WHERE status IN ('failed', 'retryable')
            ORDER BY finished_at DESC LIMIT 10
            """
        ).fetchall()
        abandoned = conn.execute(
            "SELECT count(*) FROM analytics_ops.candidate WHERE state = 'abandoned'"
        ).fetchone()[0]
        incomplete = conn.execute(
            """
            SELECT count(*) FROM orchestration_ops.intent i
            CROSS JOIN LATERAL jsonb_each(i.value) AS batch
            WHERE i.name = 'verify' AND batch.value ->> 'status' = 'incomplete'
            """
        ).fetchone()[0]
    published_at = parse_timestamp(pointer[0]["published_at"]) if pointer else None
    release_age = int((now - published_at).total_seconds()) if published_at else None
    event_warning = int(os.environ.get("WATER_EVENT_WARNING_MINUTES", "180")) * 60
    publication_warning = int(os.environ.get("WATER_PUBLICATION_WARNING_MINUTES", "120")) * 60
    if min(event_warning, publication_warning) <= 0:
        raise WarehouseError("invalid_health_threshold")
    return {
        "mode": mode,
        "publication_age_seconds": release_age,
        "publication_status": (
            "no_release"
            if release_age is None
            else "old"
            if release_age > publication_warning
            else "within_threshold"
        ),
        "evaluated_at": now,
        "warehouse_generation": generation,
        "publication": pointer[0] if pointer else None,
        "generation_lag": generation - pointer[0]["generation"] if pointer else None,
        "latest_workflow": latest[0] if latest else None,
        "last_reported_publication": last_publication[0] if last_publication else None,
        "recent_failures": [
            dict(
                zip(
                    ("workflow_id", "task", "try", "status", "reason", "finished_at"),
                    row,
                    strict=True,
                )
            )
            for row in failures
        ],
        "abandoned_candidates": abandoned,
        "incomplete_manifests": incomplete,
        "request_budget": {
            "hourly_used": hourly,
            "daily_used": daily,
            "pending": pending,
            "hourly_limit": HOURLY_ATTEMPTS,
            "daily_limit": DAILY_ATTEMPTS,
            "cooldown_until": cooldown if cooldown and cooldown > now else None,
        },
        "checkpoints": [
            {
                "roster_sha256": roster,
                "series_id": name,
                "anchor": anchor,
                "covered_until": end,
                "latest_valid_event": event,
                "coverage_lag_seconds": max(0, int((now - end).total_seconds())),
                "event_age_seconds": (now - event).total_seconds() if event else None,
                "event_status": (
                    "no_observation"
                    if event is None
                    else "old"
                    if (now - event).total_seconds() > event_warning
                    else "within_threshold"
                ),
            }
            for roster, name, anchor, end, event in series
        ],
    }


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    for name in ("migrate", "health"):
        commands.add_parser(name)
    abandoned = commands.add_parser("abandon-stopped-candidate")
    abandoned.add_argument("candidate", type=UUID)
    clear = commands.add_parser("close-stopped-request")
    clear.add_argument("request", type=UUID)
    stage = commands.add_parser("stage")
    stage.add_argument("step", choices=TASKS)
    for key in ("dag", "run", "cutoff"):
        stage.add_argument("--" + key, required=True)
    stage.add_argument("--attempt", type=int, required=True)
    return cli


def main(argv=None, *, workflow_factory=Workflow, test_runtime=None):
    args = parser().parse_args(argv)
    try:
        database = Database.from_env()
        with credentials():
            if args.command == "migrate":
                with closing(database.connect("water_owner")) as conn:
                    result = {
                        schema: migrate(conn, Path(folder), schema=schema)
                        for schema, folder in (
                            ("water_ops", "warehouse/migrations"),
                            ("analytics_ops", "analytics/migrations"),
                            ("orchestration_ops", "orchestration/migrations"),
                        )
                    }
            elif args.command == "abandon-stopped-candidate":
                with closing(database.connect("water_publish")) as conn:
                    result = abandon(conn, args.candidate)
            elif args.command == "close-stopped-request":
                result = {
                    "closed": DurableQuota(
                        lambda: database.connect("water_orchestrate"), "operator"
                    ).close_stopped(args.request)
                }
            else:
                runtime = test_runtime or Runtime.from_env()
                if args.command == "health":
                    result = health(database, runtime.mode)
                else:
                    if runtime.mode == "disabled":
                        raise WarehouseError("workflow_disabled")
                    result = execute_stage(
                        database, runtime, args, workflow_factory=workflow_factory
                    )
    except Exception as error:
        reason = classification(error, getattr(args, "step", None))
        result = {"status": "retryable" if reason in RETRYABLE else "failed", "reason": reason}
    print(json.dumps(result, default=str, sort_keys=True))
    return {"retryable": 75, "failed": 1}.get(result.get("status"), 0)


if __name__ == "__main__":
    raise SystemExit(main())
