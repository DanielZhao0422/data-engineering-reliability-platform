"""Serialize dispatch reservations and shared cooldown in the warehouse database."""

from contextlib import closing
from dataclasses import dataclass
from enum import Enum
from uuid import uuid4

from ..transport import AcquisitionError
from .state import workflow_id

HOURLY_ATTEMPTS = 40
DAILY_ATTEMPTS = 320
DEFAULT_COOLDOWN_SECONDS = 3600
HISTORICAL_WORKFLOW = "water_reliability_historical"
BOOTSTRAP_RUN = "historical-20260904-20261203-v1"


@dataclass(frozen=True)
class Limits:
    hourly: int = HOURLY_ATTEMPTS
    daily: int = DAILY_ATTEMPTS

    def __post_init__(self):
        if (
            type(self.hourly) is not int
            or type(self.daily) is not int
            or not 1 <= self.hourly <= min(HOURLY_ATTEMPTS, self.daily)
            or self.daily > DAILY_ATTEMPTS
        ):
            raise ValueError("invalid request limits")


class BootstrapLimits(Enum):
    APPROVED = (250, 1200)

    @property
    def hourly(self):
        return self.value[0]

    @property
    def daily(self):
        return self.value[1]


BOOTSTRAP_LIMITS = BootstrapLimits.APPROVED


def usage(conn, at):
    return conn.execute(
        """
        SELECT count(*) FILTER (WHERE charged_at IS NULL OR charged_at > %s - interval '1 hour'),
               count(*) FILTER (WHERE charged_at IS NULL OR charged_at > %s - interval '1 day'),
               count(*) FILTER (WHERE charged_at IS NULL)
        FROM orchestration_ops.request
        WHERE charged_at IS NULL OR charged_at > %s - interval '1 day'
        """,
        (at, at, at),
    ).fetchone()


def enforce(counts, hourly, daily, cooling):
    if cooling:
        raise AcquisitionError("shared_rate_limit_cooldown")
    if counts[0] >= hourly or counts[1] >= daily:
        raise AcquisitionError("durable_attempt_limit")


def lock_quota(conn):
    return conn.execute(
        "SELECT cooldown_until FROM orchestration_ops.quota WHERE singleton FOR UPDATE"
    ).fetchone()[0]


class DurableQuota:
    def __init__(self, connect, execution_id, *, limits=Limits()):
        self.connect = connect
        self.execution_id = execution_id
        self.limits = limits

    def debit(self, _monotonic_now):
        request = uuid4()
        with closing(self.connect()) as conn, conn.transaction():
            cooldown = lock_quota(conn)
            if self.limits is BOOTSTRAP_LIMITS:
                authorized = conn.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM orchestration_ops.intent
                        WHERE workflow_id = %s AND name LIKE 'capture:%%'
                          AND value ->> 'execution_id' = %s
                    )
                    """,
                    (workflow_id(HISTORICAL_WORKFLOW, BOOTSTRAP_RUN), self.execution_id),
                ).fetchone()[0]
                if not authorized:
                    raise AcquisitionError("bootstrap_quota_scope_required")
            now = conn.execute("SELECT clock_timestamp()").fetchone()[0]
            enforce(
                usage(conn, now),
                self.limits.hourly,
                self.limits.daily,
                cooldown is not None and cooldown > now,
            )
            conn.execute(
                """
                INSERT INTO orchestration_ops.request (request_id, execution_id, reserved_at)
                VALUES (%s, %s, %s)
                """,
                (request, self.execution_id, now),
            )
        return request

    def response(self, request, response):
        # Bound any explicit delay by this process's supported calendar range.
        # A larger declared delay remains indefinite in PostgreSQL.
        cooldown = response.retry_after_seconds
        lower_provider_limit = (
            self.limits is BOOTSTRAP_LIMITS
            and response.rate_limit is not None
            and response.rate_limit < self.limits.hourly
        )
        if response.status == 429 or response.rate_remaining == 0 or lower_provider_limit:
            cooldown = max(DEFAULT_COOLDOWN_SECONDS, cooldown or 0)
        else:
            cooldown = 0
        with closing(self.connect()) as conn, conn.transaction():
            lock_quota(conn)
            conn.execute(
                """
                UPDATE orchestration_ops.request
                SET charged_at = clock_timestamp(), disposition = 'response',
                    http_status = %s, response_bytes = %s
                WHERE request_id = %s AND charged_at IS NULL
                """,
                (response.status, len(response.body), request),
            )
            if cooldown:
                conn.execute(
                    """
                    UPDATE orchestration_ops.quota SET cooldown_until = greatest(
                        cooldown_until,
                        CASE WHEN %s > 315360000 THEN '9998-01-01 UTC'::timestamptz
                             ELSE clock_timestamp() + %s * interval '1 second' END)
                    WHERE singleton
                    """,
                    (cooldown, cooldown),
                )

    def close_stopped(self, request):
        """Charge from now after an operator establishes the worker cannot dispatch."""
        with closing(self.connect()) as conn, conn.transaction():
            lock_quota(conn)
            return bool(
                conn.execute(
                    """
                    UPDATE orchestration_ops.request
                    SET charged_at = clock_timestamp(), disposition = 'uncertain'
                    WHERE request_id = %s AND charged_at IS NULL
                    RETURNING request_id
                    """,
                    (request,),
                ).fetchone()
            )
