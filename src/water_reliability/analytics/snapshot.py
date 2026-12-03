"""Freeze one bounded set of warehouse inputs under the shared admission key."""

from contextlib import contextmanager

from ..warehouse.artifacts import WarehouseError
from ..warehouse.database import LOCK_KEY, admit
from .contracts import CONTRACT, identity, project_digest, schemas

INPUTS = {
    "series": """
        SELECT s.source_system, s.series_id, s.location_id, s.parameter_code, s.statistic_id, s.unit,
               s.location_feature -> 'properties' ->> 'monitoring_location_name' AS station_name,
               CASE WHEN s.location_feature -> 'properties' ->> 'hydrologic_unit_code' ~ '^[0-9]{{8,}}$'
                    THEN left(s.location_feature -> 'properties' ->> 'hydrologic_unit_code', 8)
               END AS huc8
        FROM water.series_metadata s JOIN {context} c ON c.roster_sha = s.roster_sha
    """,
    "observations": """
        SELECT o.* FROM water.current_observations o JOIN {series} USING (source_system, series_id)
        CROSS JOIN {context} c WHERE o.event_time >= c.window_start AND o.event_time < c.window_end
    """,
    "versions": """
        SELECT v.* FROM water.observation_version v
        JOIN {observations} o USING (source_system, series_id, event_time)
    """,
    "receipts": """
        SELECT r.receipt_id, r.roster_sha, r.source_system, r.series_id, r.reason,
               r.window_start, r.window_end, r.capture_completed_at, r.recorded_at, r.records,
               r.counts, r.processing_counts, r.checkpoint_before, r.checkpoint_after,
               r.manifest_sha, r.processing_sha, r.observations_sha
        FROM water_ops.receipt r JOIN {context} c ON c.roster_sha = r.roster_sha
        WHERE (r.window_start < c.window_end AND r.window_end > c.window_start)
           OR (r.recorded_at >= c.operations_start AND r.recorded_at < c.as_of)
    """,
    "checkpoints": """
        SELECT p.* FROM water_ops.checkpoint p JOIN {context} c ON c.roster_sha = p.roster_sha
    """,
    "attempts": """
        SELECT a.*, e.roster_sha IS NULL AS unattributed
        FROM water.load_outcomes a LEFT JOIN water_ops.execution e USING (execution_id)
        CROSS JOIN {context} c
        WHERE a.finished_at >= c.operations_start AND a.finished_at < c.as_of
        AND (e.roster_sha = c.roster_sha OR e.roster_sha IS NULL)
    """,
    "absence": """
        SELECT a.* FROM water_ops.absence a
        JOIN {observations} USING (source_system, series_id, event_time)
    """,
    "lineage": """
        SELECT l.source_system, l.series_id, l.event_time, l.source_uuid, l.receipt_id, l.page,
               l.feature, l.representative, p.body_sha, r.manifest_sha
        FROM water_ops.lineage l JOIN {observations} USING (source_system, series_id, event_time)
        JOIN water_ops.raw_page p ON (p.receipt_id, p.ordinal) = (l.receipt_id, l.page)
        JOIN water_ops.receipt r ON r.receipt_id = l.receipt_id
    """,
}


@contextmanager
def snapshot_admission(conn):
    # A repeatable-read snapshot must be obtained after the session has admission.
    if not conn.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]:
        raise WarehouseError("warehouse_busy")
    session_locked = True
    try:
        with conn.transaction():
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            admit(conn)
            conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
            session_locked = False
            yield
    finally:
        if session_locked:
            conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))


def generation(conn):
    return conn.execute("SELECT coalesce(max(receipt_id), 0) FROM water_ops.receipt").fetchone()[0]


def fingerprint(conn, relation, where=None, params=()):
    """Hash a multiset of canonical row JSON digests, independent of scan order."""
    from psycopg import sql

    query = sql.SQL("""
        SELECT count(*), encode(sha256(convert_to(coalesce(string_agg(h, '' ORDER BY h COLLATE "C"),
               ''), 'UTF8')), 'hex')
        FROM (SELECT encode(sha256(convert_to(to_jsonb(t)::text, 'UTF8')), 'hex') AS h
              FROM {} t {}) q
    """).format(relation, where or sql.SQL(""))
    count, digest = conn.execute(query, params).fetchone()
    return {"rows": count, "sha256": digest}


def checkpoints(conn, roster):
    from psycopg import sql

    return fingerprint(
        conn, sql.Identifier("water_ops", "checkpoint"), sql.SQL("WHERE roster_sha = %s"), (roster,)
    )


def freeze(conn, candidate, scope, *, digest=None, before_commit=None):
    from psycopg import sql
    from psycopg.types.json import Jsonb

    candidate = identity(candidate)
    digest = digest or project_digest()
    frozen, output = schemas(candidate)
    relations = {name: sql.Identifier(frozen, name) for name in ("context", *INPUTS)}
    with snapshot_admission(conn):
        request = (
            scope.roster,
            scope.start,
            scope.end,
            scope.operations_start,
            scope.as_of,
            digest,
        )
        policy = scope.coverage_policy()
        prior = conn.execute(
            """
            SELECT roster_sha, window_start, window_end, operations_start, as_of, project_sha,
                   coverage_policy, generation, state FROM analytics_ops.candidate WHERE candidate_id = %s
        """,
            (candidate,),
        ).fetchone()
        if prior:
            if prior[:7] != (*request, policy):
                raise WarehouseError("candidate_identity_conflict")
            return {"candidate_id": str(candidate), "generation": prior[7], "state": prior[8]}
        if not conn.execute("SELECT %s <= clock_timestamp()", (scope.as_of,)).fetchone()[0]:
            raise WarehouseError("analytical_reference_in_future")
        committed = generation(conn)
        if conn.execute(
            """
            SELECT EXISTS (SELECT 1 FROM water_ops.receipt WHERE recorded_at > %s)
        """,
            (scope.as_of,),
        ).fetchone()[0]:
            raise WarehouseError("analytical_reference_precedes_generation")
        release, epoch = conn.execute(
            "SELECT release_id, epoch FROM analytics_ops.publication"
        ).fetchone()
        for namespace in (frozen, output):
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(namespace)))
        conn.execute(
            sql.SQL("""
            CREATE TABLE {} (
                candidate_id uuid, contract text, generation bigint, roster_sha text,
                window_start timestamptz, window_end timestamptz, operations_start timestamptz,
                as_of timestamptz
            )
        """).format(relations["context"])
        )
        conn.execute(
            sql.SQL("INSERT INTO {} VALUES (%s,%s,%s,%s,%s,%s,%s,%s)").format(relations["context"]),
            (candidate, CONTRACT, committed, *request[:5]),
        )
        for name, query in INPUTS.items():
            conn.execute(
                sql.SQL("CREATE TABLE {} AS ").format(relations[name])
                + sql.SQL(query).format(**relations)
            )
        inventory = {name: fingerprint(conn, relation) for name, relation in relations.items()}
        if not inventory["series"]["rows"]:
            raise WarehouseError("analytical_roster_missing")
        conn.execute(
            sql.SQL("GRANT USAGE ON SCHEMA {} TO water_dbt, water_publish").format(
                sql.Identifier(frozen)
            )
        )
        conn.execute(
            sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO water_dbt, water_publish").format(
                sql.Identifier(frozen)
            )
        )
        conn.execute(
            sql.SQL("GRANT USAGE, CREATE ON SCHEMA {} TO water_dbt").format(sql.Identifier(output))
        )
        conn.execute(
            sql.SQL("GRANT USAGE ON SCHEMA {} TO water_publish").format(sql.Identifier(output))
        )
        conn.execute(
            """
            INSERT INTO analytics_ops.candidate
            (candidate_id, contract, generation, expected_release, expected_epoch,
             roster_sha, window_start, window_end, operations_start, as_of, project_sha,
             coverage_policy, checkpoint_signature, inputs)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
            (
                candidate,
                CONTRACT,
                committed,
                release,
                epoch,
                *request,
                Jsonb(policy),
                Jsonb(inventory["checkpoints"]),
                Jsonb(inventory),
            ),
        )
        if before_commit:
            before_commit()
    return {
        "candidate_id": str(candidate),
        "generation": committed,
        "state": "frozen",
        "inputs": inventory,
    }
