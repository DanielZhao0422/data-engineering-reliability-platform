"""Correlate Airflow attempts with stable application identities and short writes."""

from contextlib import contextmanager
from uuid import NAMESPACE_URL, uuid5

from ..warehouse.artifacts import WarehouseError

WORKFLOW_LOCK = 7824501703935
TASKS = ("plan", "acquire", "verify", "reconcile", "freeze", "build", "seal", "publish", "report")
RETRYABLE = {
    "warehouse_busy",
    "workflow_busy",
    "commit_unknown",
    "database_connection_failed",
    "database_outcome_uncertain",
    "database_unavailable",
    "task_ack_lost",
    "previous_builder_unconfirmed",
}


def child(identity, purpose):
    return uuid5(identity, purpose)


def workflow_id(dag, run):
    return uuid5(NAMESPACE_URL, f"water-orchestration-v1/{dag}/{run}")


class State:
    def __init__(self, conn, dag, run, cutoff, mode):
        self.conn = conn
        self.identity = workflow_id(dag, run)
        self.cutoff = cutoff
        self.mode = mode
        self.conn.execute(
            """
            INSERT INTO orchestration_ops.workflow (workflow_id, dag_id, run_id, cutoff, mode)
            VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING
            """,
            (self.identity, dag, run, cutoff, mode),
        )
        actual = self.conn.execute(
            "SELECT cutoff, mode FROM orchestration_ops.workflow WHERE workflow_id = %s",
            (self.identity,),
        ).fetchone()
        if actual != (cutoff, mode):
            raise WarehouseError("workflow_identity_conflict")

    @contextmanager
    def admission(self):
        if not self.conn.execute("SELECT pg_try_advisory_lock(%s)", (WORKFLOW_LOCK,)).fetchone()[0]:
            raise WarehouseError("workflow_busy")
        try:
            yield
        finally:
            self.conn.execute("SELECT pg_advisory_unlock(%s)", (WORKFLOW_LOCK,))

    def get(self, name):
        row = self.conn.execute(
            "SELECT value FROM orchestration_ops.intent WHERE workflow_id = %s AND name = %s",
            (self.identity, name),
        ).fetchone()
        return row[0] if row else None

    def remember(self, name, value):
        from psycopg.types.json import Jsonb

        self.conn.execute(
            """
            INSERT INTO orchestration_ops.intent (workflow_id, name, value)
            VALUES (%s, %s, %s) ON CONFLICT DO NOTHING
            """,
            (self.identity, name, Jsonb(value)),
        )
        actual = self.get(name)
        if actual != value:
            raise WarehouseError("workflow_intent_conflict")
        return actual

    def require(self, step):
        value = self.get(step)
        if value is None:
            raise WarehouseError("previous_task_result_missing")
        return value

    def start(self, step, attempt):
        # A subsequent attempt can identify earlier tasks whose worker vanished.
        self.conn.execute(
            """
            UPDATE orchestration_ops.task_attempt
            SET status = 'retryable', finished_at = clock_timestamp(),
                result = '{"reason":"worker_interrupted"}'::jsonb
            WHERE workflow_id = %s AND task = %s AND try_number < %s AND status = 'running'
            """,
            (self.identity, step, attempt),
        )
        self.conn.execute(
            """
            INSERT INTO orchestration_ops.task_attempt (workflow_id, task, try_number)
            VALUES (%s, %s, %s) ON CONFLICT DO NOTHING
            """,
            (self.identity, step, attempt),
        )

    def finish(self, step, attempt, status, result):
        from psycopg.types.json import Jsonb

        self.conn.execute(
            """
            UPDATE orchestration_ops.task_attempt
            SET finished_at = clock_timestamp(), status = %s, result = %s
            WHERE workflow_id = %s AND task = %s AND try_number = %s
            """,
            (status, Jsonb(result), self.identity, step, attempt),
        )
