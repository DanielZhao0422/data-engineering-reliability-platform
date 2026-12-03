"""Seal tested candidate rows, atomically publish, and read pinned releases."""

from pathlib import Path

from ..warehouse.artifacts import WarehouseError
from ..warehouse.database import admit
from .build import evidence_inventory, inventory
from .contracts import CONTRACT, MODELS, identity, schemas
from .snapshot import INPUTS, checkpoints, fingerprint, generation


def require_coverage(conn, frozen, policy):
    from psycopg import sql

    query = sql.SQL("""
        SELECT count(*) > 0 AND coalesce(bool_and(covered), false) AND
               (cardinality(%(series)s::text[]) = 0 OR count(*) = cardinality(%(series)s::text[]))
        FROM (
            SELECT s.series_id, coalesce((range_agg(tstzrange(r.window_start, r.window_end, '[)'))
                FILTER (WHERE r.receipt_id IS NOT NULL))
                @> tstzrange(%(start)s::timestamptz, %(end)s::timestamptz, '[)'), false) AS covered
            FROM {} s LEFT JOIN {} r USING (source_system, series_id)
            WHERE cardinality(%(series)s::text[]) = 0 OR s.series_id = ANY(%(series)s::text[])
            GROUP BY s.series_id
        ) q
    """).format(sql.Identifier(frozen, "series"), sql.Identifier(frozen, "receipts"))
    if not conn.execute(query, policy).fetchone()[0]:
        raise WarehouseError("candidate_required_coverage_missing")


def _seal(conn, candidate, frozen, output, row):
    from psycopg import sql

    _, generation_id, contract, policy, inputs, expected, _ = row
    if contract != CONTRACT:
        raise WarehouseError("unsupported_analytical_contract")
    current_inputs = {
        name: fingerprint(conn, sql.Identifier(frozen, name)) for name in ("context", *INPUTS)
    }
    if inputs != current_inputs:
        raise WarehouseError("frozen_input_mismatch")
    if expected != inventory(conn, output, candidate, generation_id):
        raise WarehouseError("candidate_output_mismatch")
    require_coverage(conn, frozen, policy)
    days = conn.execute(
        sql.SQL("""
        SELECT ((window_end - interval '1 microsecond') AT TIME ZONE 'UTC')::date
             - (window_start AT TIME ZONE 'UTC')::date + 1 FROM {}
    """).format(sql.Identifier(frozen, "context"))
    ).fetchone()[0]
    series = inputs["series"]["rows"]
    for name, count in (
        ("series_catalog", series),
        ("discharge_daily", days * series),
        ("series_freshness", series),
        ("revision_events", inputs["versions"]["rows"]),
    ):
        if expected[name]["rows"] != count:
            raise WarehouseError("analytical_output_cardinality")
    for name, columns in MODELS.items():
        relation = sql.Identifier(output, name)
        keys = sql.SQL(", ").join(sql.Identifier(col) for col in columns)
        inserted = conn.execute(
            sql.SQL("""
            INSERT INTO analytics_ops.validated_row (candidate_id, model, row_key, payload)
            SELECT %s, %s, jsonb_build_array({}), to_jsonb(t) FROM {} t
        """).format(keys, relation),
            (candidate, name),
        ).rowcount
        if inserted != expected[name]["rows"]:
            raise WarehouseError("analytical_output_cardinality")


def validate(conn, candidate, evidence_root):
    candidate = identity(candidate)
    frozen, output = schemas(candidate)
    try:
        with conn.transaction():
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            row = conn.execute(
                """
                SELECT state, generation, contract, coverage_policy, inputs, outputs, build_evidence
                FROM analytics_ops.candidate WHERE candidate_id = %s FOR UPDATE
            """,
                (candidate,),
            ).fetchone()
            if not row or row[0] not in ("built", "validated"):
                raise WarehouseError("candidate_not_built")
            if row[0] == "validated":
                return {"candidate_id": str(candidate), "state": "validated", "outputs": row[5]}
            expected_artifacts = {
                f"{phase}/{kind}": digest
                for phase, evidence in row[6].items()
                for kind, digest in evidence["artifacts"].items()
            }
            try:
                actual_artifacts = evidence_inventory(Path(evidence_root) / candidate.hex)
            except (OSError, ValueError):
                raise WarehouseError("candidate_artifacts_unavailable") from None
            if actual_artifacts != expected_artifacts:
                raise WarehouseError("candidate_artifact_mismatch")
            _seal(conn, candidate, frozen, output, row)
            conn.execute(
                """
                UPDATE analytics_ops.candidate SET state = 'validated', validated_at = clock_timestamp()
                WHERE candidate_id = %s
            """,
                (candidate,),
            )
    except WarehouseError as error:
        if error.code != "candidate_not_built":
            conn.execute(
                """
                UPDATE analytics_ops.candidate SET state = 'rejected', failure = %s
                WHERE candidate_id = %s AND state = 'built'
            """,
                (error.code, candidate),
            )
        raise
    return {"candidate_id": str(candidate), "state": "validated", "outputs": row[5]}


def abandon(conn, candidate):
    candidate = identity(candidate)
    row = conn.execute(
        """
        UPDATE analytics_ops.candidate SET state = 'abandoned', failure = 'operator_abandoned'
        WHERE candidate_id = %s AND state IN ('frozen','building','built','abandoned')
        RETURNING state
    """,
        (candidate,),
    ).fetchone()
    if not row:
        raise WarehouseError("candidate_not_abandonable")
    return {"candidate_id": str(candidate), "state": row[0]}


def _promote(conn, target, previous, epoch, highest, published_through):
    row = conn.execute(
        """
        SELECT state, contract, generation, expected_release, expected_epoch, roster_sha,
               checkpoint_signature, (coverage_policy->>'end')::timestamptz, as_of, outputs
        FROM analytics_ops.candidate WHERE candidate_id = %s FOR UPDATE
    """,
        (target,),
    ).fetchone()
    if not row or row[0] != "validated" or row[1] != CONTRACT:
        raise WarehouseError("candidate_not_validated")
    (
        _,
        _,
        committed,
        expected_release,
        expected_epoch,
        roster,
        checkpoint,
        through,
        as_of,
        outputs,
    ) = row
    if (expected_release, expected_epoch) != (previous, epoch) or (
        generation(conn) != committed
        or committed < highest
        or checkpoints(conn, roster) != checkpoint
    ):
        raise WarehouseError("candidate_stale")
    latest_through, latest_as_of = conn.execute("""
        SELECT max((coverage_policy->>'end')::timestamptz), max(as_of) FROM analytics_ops.release
    """).fetchone()
    if (
        (latest_through is not None and through < latest_through)
        or (latest_as_of is not None and as_of < latest_as_of)
        or (published_through is not None and through < published_through)
    ):
        raise WarehouseError("publication_checkpoint_regression")
    conn.execute(
        """
        INSERT INTO analytics_ops.release
        (release_id, generation, contract, roster_sha, window_start, window_end, as_of,
         coverage_policy, output_inventory)
        SELECT candidate_id, generation, contract, roster_sha, window_start, window_end, as_of,
               coverage_policy, outputs
        FROM analytics_ops.candidate WHERE candidate_id = %s
    """,
        (target,),
    )
    conn.execute(
        """
        INSERT INTO analytics_ops.release_row (release_id, model, row_key, payload)
        SELECT candidate_id, model, row_key, payload FROM analytics_ops.validated_row
        WHERE candidate_id = %s
    """,
        (target,),
    )
    stored = dict(
        conn.execute(
            """
        SELECT model, count(*) FROM analytics_ops.release_row WHERE release_id = %s GROUP BY model
    """,
            (target,),
        ).fetchall()
    )
    if stored != {name: value["rows"] for name, value in outputs.items() if value["rows"]}:
        raise WarehouseError("published_output_cardinality")
    conn.execute("DELETE FROM analytics_ops.validated_row WHERE candidate_id = %s", (target,))
    conn.execute(
        "UPDATE analytics_ops.candidate SET state = 'published' WHERE candidate_id = %s", (target,)
    )
    return committed, through


def change_release(conn, operation, target, *, rollback_epoch=None, fault=None):
    """Existing operation IDs resolve before freshness checks, even after later releases."""
    operation, target = identity(operation), identity(target)
    action = "publish" if rollback_epoch is None else "rollback"
    with conn.transaction():
        admit(conn)
        current, epoch, high, published_through = conn.execute("""
            SELECT release_id, epoch, highest_generation, published_through
            FROM analytics_ops.publication FOR UPDATE
        """).fetchone()
        prior = conn.execute(
            """
            SELECT action, release_id, expected_epoch, resulting_epoch, generation, highest_generation,
                   published_through FROM analytics_ops.publication_receipt WHERE operation_id = %s
        """,
            (operation,),
        ).fetchone()
        if prior:
            if prior[:2] != (action, target) or (
                rollback_epoch is not None and prior[2] != rollback_epoch
            ):
                raise WarehouseError("publication_identity_conflict")
            return _operation_result(operation, target, action, "replayed", *prior[3:])
        if rollback_epoch is None:
            committed, through = _promote(conn, target, current, epoch, high, published_through)
        else:
            retained = conn.execute(
                """
                SELECT generation, (coverage_policy->>'end')::timestamptz
                FROM analytics_ops.release WHERE release_id = %s
            """,
                (target,),
            ).fetchone()
            if not retained or target == current or rollback_epoch != epoch:
                raise WarehouseError("invalid_rollback_target_or_epoch")
            committed, through = retained
        next_epoch, high = epoch + 1, max(committed, high)
        conn.execute(
            """
            UPDATE analytics_ops.publication SET release_id = %s, epoch = %s,
                highest_generation = %s, published_through = %s
        """,
            (target, next_epoch, high, through),
        )
        conn.execute(
            """
            INSERT INTO analytics_ops.publication_receipt
            (operation_id, action, release_id, previous_release_id, expected_epoch,
             resulting_epoch, generation, highest_generation, published_through)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
            (operation, action, target, current, epoch, next_epoch, committed, high, through),
        )
        if fault:
            fault("before_commit")
    if fault:
        fault("after_commit")
    return _operation_result(
        operation, target, action, "committed", next_epoch, committed, high, through
    )


def _operation_result(operation, target, action, status, epoch, generation_id, high, through):
    return {
        "operation_id": str(operation),
        "release_id": str(target),
        "action": action,
        "status": status,
        "epoch": epoch,
        "generation": generation_id,
        "highest_generation": high,
        "published_through": through.isoformat(),
    }


def current(conn):
    row = conn.execute("SELECT to_jsonb(r) FROM analytics_release.current_release r").fetchone()
    return row[0] if row else None


def export(conn, release_id, *, max_rows=10000, max_bytes=16 * 1024 * 1024):
    release_id = identity(release_id)
    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        header = conn.execute(
            """
            SELECT jsonb_build_object('type', 'release', 'release', to_jsonb(r))::text
            FROM analytics_release.releases r WHERE release_id = %s
        """,
            (release_id,),
        ).fetchone()
        if not header:
            raise WarehouseError("unknown_analytical_release")
        chunks = [header[0].encode() + b"\n"]
        size = len(chunks[0])
        with conn.cursor(name="water_release_export") as cursor:
            cursor.execute(
                """
                SELECT jsonb_build_object('type', 'row', 'release_id', release_id,
                    'model', model, 'key', row_key, 'data', payload)::text
                FROM analytics_release.rows WHERE release_id = %s
                ORDER BY model, row_key LIMIT %s
            """,
                (release_id, max_rows + 1),
            )
            for ordinal, (row,) in enumerate(cursor, 1):
                line = row.encode() + b"\n"
                size += len(line)
                if ordinal > max_rows or size > max_bytes:
                    raise WarehouseError("analytical_export_limit")
                chunks.append(line)
    return b"".join(chunks)
