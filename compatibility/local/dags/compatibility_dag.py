"""A manually triggered, synthetic LocalExecutor compatibility DAG."""

import subprocess
from datetime import datetime, timedelta, timezone

from airflow.sdk import dag, get_current_context, task

TASKS = ("prepare", "validate_raw", "reconcile", "build_candidate", "quality", "publish", "report")


@dag(
    dag_id="synthetic_compatibility",
    schedule=None,
    start_date=datetime(2024, 1, 1, tzinfo=timezone.utc),
    catchup=False,
    max_active_runs=1,
    dagrun_timeout=timedelta(minutes=7),
    default_args={"execution_timeout": timedelta(minutes=3), "retries": 0},
)
def compatibility():
    @task
    def run_step(step):
        release = get_current_context()["dag_run"].conf["release"]
        subprocess.run(
            ["/opt/airflow/gate-venv/bin/python", "/opt/gate/gate.py", "task", step, release],
            check=True,
            timeout=150,
        )

    previous = None
    for step in TASKS:
        current = run_step.override(task_id=step)(step)
        if previous is not None:
            previous >> current
        previous = current


compatibility()
