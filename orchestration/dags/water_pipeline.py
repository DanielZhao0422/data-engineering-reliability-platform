"""Production DAG. All acquisition, reconciliation and release logic runs in the application."""

import json
import os
import subprocess
from datetime import UTC, datetime, timedelta

from airflow.sdk import dag, get_current_context, task
from airflow.sdk.exceptions import AirflowFailException

from water_reliability.orchestration.state import TASKS

PYTHON = "/opt/airflow/gate-venv/bin/python"
PIPELINE = "water_reliability_pipeline"
TIMEOUTS = {"acquire": 16 * 60, "build": 6 * 60, "reconcile": 5 * 60}


def make_pipeline(dag_id, schedule=None, entry=("-m", "water_reliability.orchestration.cli")):
    @dag(
        dag_id=dag_id,
        schedule=schedule,
        start_date=datetime(2024, 1, 1, tzinfo=UTC),
        catchup=False,
        max_active_runs=1,
        max_active_tasks=1,
        is_paused_upon_creation=True,
        auto_register=False,  # Each DAG file exposes its own object explicitly.
        dagrun_timeout=timedelta(minutes=40),
        tags=["water-reliability"],
    )
    def pipeline():
        @task(do_xcom_push=False)
        def run_stage(step, timeout):
            context = get_current_context()
            dag_run = context["dag_run"]
            interval_end = context.get("data_interval_end")
            if str(dag_run.run_type) == "scheduled":
                cutoff = interval_end.isoformat() if interval_end else None
            else:
                cutoff = (dag_run.conf or {}).get("cutoff")
            if not isinstance(cutoff, str) or len(cutoff) > 40:
                raise AirflowFailException("explicit_utc_cutoff_required")
            try:
                result = subprocess.run(
                    [
                        PYTHON,
                        "-B",
                        *entry,
                        "stage",
                        step,
                        "--dag",
                        dag_id,
                        "--run",
                        dag_run.run_id,
                        "--cutoff",
                        cutoff,
                        "--attempt",
                        str(context["ti"].try_number),
                    ],
                    cwd="/repo",
                    timeout=timeout,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                outcome = json.loads(result.stdout)
            except (ValueError, subprocess.TimeoutExpired):
                raise RuntimeError("orchestration_worker_timeout_or_invalid_result") from None
            print(json.dumps(outcome, sort_keys=True), flush=True)
            if result.returncode == 75:
                raise RuntimeError(outcome["reason"])
            if result.returncode != 0:
                raise AirflowFailException(outcome.get("reason", "task_execution_failed"))

        previous = None
        for step in TASKS:
            timeout = TIMEOUTS.get(step, 120)
            current = run_stage.override(
                task_id=step,
                retries=1
                if step in {"acquire", "reconcile", "freeze", "build", "seal", "publish"}
                else 0,
                retry_delay=timedelta(seconds=15),
                execution_timeout=timedelta(seconds=timeout + 15),
            )(step, timeout)
            if previous is not None:
                previous >> current
            previous = current

    return pipeline()


schedule = (
    "0 * * * *"
    if (
        os.environ.get("WATER_ORCHESTRATION_MODE") == "live"
        and os.environ.get("WATER_SCHEDULE_ENABLED") == "1"
        and os.environ.get("WATER_LIVE_AUTHORIZED") == "1"
    )
    else None
)
production_pipeline = make_pipeline(PIPELINE, schedule=schedule)
