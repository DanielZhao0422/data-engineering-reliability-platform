"""Run dbt in a private candidate and attest its artifacts and materialized rows."""

import json
import os
import subprocess
import sys
from pathlib import Path

from ..raw_storage import read_bounded, sha256
from ..warehouse.artifacts import WarehouseError
from .contracts import DBT_PROJECT, MANDATORY_TESTS, MODELS, identity, project_digest, schemas
from .snapshot import fingerprint

PACKAGE = "water_analytics"
ARTIFACT_LIMIT = 16 * 1024 * 1024
BUILD_TIMEOUT = 90
OUTPUT_COLUMNS = {
    "series_catalog": "source_system series_id roster_sha location_id station_name huc8 parameter_code statistic_id unit",
    "discharge_daily": (
        "source_system series_id day_utc unit window_start window_end window_seconds queried_seconds "
        "expected_slots queried_slots unqueried_slots missing_queried_slots valid_queried_slots "
        "queried_valid_fraction observation_count present_count valid_count zero_count missing_value_count "
        "explicit_null_count provisional_count suspected_count withdrawn_count "
        "min_discharge max_discharge mean_discharge"
    ),
    "series_freshness": (
        "source_system series_id as_of latest_event latest_valid_event latest_acquired_at event_age_seconds "
        "latest_capture_completed_at latest_warehouse_recorded_at checkpoint_anchor recurring_covered_until"
    ),
    "revision_events": (
        "source_system series_id event_time version transition measurement value_present previous_measurement "
        "previous_value_present approval_status previous_approval_status measurement_revision "
        "value_presence_revision measurement_change signed_change absolute_change provisional_to_approved "
        "reversion recorded_at source_modified_at acquired_at event_to_recorded_seconds receipt_id content_receipt_id"
    ),
    "load_reliability": (
        "day_utc committed_loads empty_loads coverage_advances inserted revisions refreshes unchanged stale "
        "suspected withdrawn reappeared attempts applied_attempts receipt_reuses rejected_attempts busy_attempts "
        "rolled_back_attempts unknown_attempts unattributed_attempts quarantined_attempts conflicts "
        "quarantined_records mean_attempt_seconds recorded_failure_fraction"
    ),
}


def artifact_evidence(manifest, results, operation, output_schema):
    """Match enabled manifest nodes to actual successful invocation results."""
    try:
        nodes = {
            uid: node for uid, node in manifest["nodes"].items() if node["package_name"] == PACKAGE
        }
        models = {uid: node for uid, node in nodes.items() if node["resource_type"] == "model"}
        if (
            set(node["name"] for node in models.values()) != MODELS.keys()
            or len(models) != len(MODELS)
            or any(
                node["schema"] != output_schema
                or node["alias"] != node["name"]
                or node["config"]["materialized"] != "table"
                for node in models.values()
            )
        ):
            raise WarehouseError("dbt_model_inventory")
        tests = {uid: node for uid, node in nodes.items() if node["resource_type"] == "test"}
        if not MANDATORY_TESTS <= {node["name"] for node in tests.values()}:
            raise WarehouseError("dbt_test_inventory")
        invocation = identity(results["metadata"]["invocation_id"])
        if invocation != identity(manifest["metadata"]["invocation_id"]):
            raise WarehouseError("dbt_invocation_mismatch")
        entries = results["results"]
        expected = models if operation == "run" else tests
        if {row["unique_id"] for row in entries} != expected.keys() or len(entries) != len(
            expected
        ):
            raise WarehouseError("dbt_result_inventory")
        wanted = "success" if operation == "run" else "pass"
        if any(row["status"] != wanted for row in entries):
            raise WarehouseError("dbt_required_result_failed")
        return {
            "invocation_id": str(invocation),
            "execution_seconds": results["elapsed_time"],
            "results": {row["unique_id"]: row["status"] for row in entries},
        }
    except WarehouseError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError):
        raise WarehouseError("invalid_dbt_artifacts") from None


def invoke_dbt(database, schemas_for_build, project, evidence, operation):
    frozen, output = schemas_for_build
    target = evidence / operation
    target.mkdir()
    env = dict(
        os.environ,
        WATER_DB_HOST=database.host,
        WATER_DB_PORT=str(database.port),
        WATER_DB_NAME=database.name,
        WATER_DBT_INPUT_SCHEMA=frozen,
        WATER_DBT_OUTPUT_SCHEMA=output,
        DBT_SEND_ANONYMOUS_USAGE_STATS="false",
        DBT_LOG_PATH=str(target),
        DBT_PARTIAL_PARSE="false",
        DBT_USE_COLORS="false",
        PYTHONDONTWRITEBYTECODE="1",
        PGOPTIONS="-c timezone=UTC -c statement_timeout=50000 -c lock_timeout=3000",
    )
    try:
        with (target / "console.txt").open("xb") as console:
            result = subprocess.run(
                [
                    str(Path(sys.executable).with_name("dbt.exe" if os.name == "nt" else "dbt")),
                    operation,
                    "--project-dir",
                    str(project),
                    "--profiles-dir",
                    str(project),
                    "--target-path",
                    str(target),
                ],
                env=env,
                stdout=console,
                stderr=subprocess.STDOUT,
                timeout=BUILD_TIMEOUT,
                check=False,
            )
    except (OSError, subprocess.TimeoutExpired):
        raise WarehouseError("dbt_command_interrupted") from None
    artifacts = {}
    payload = {}
    for kind in ("manifest", "run_results"):
        try:
            raw = read_bounded(target / f"{kind}.json", ARTIFACT_LIMIT)
            artifacts[kind] = sha256(raw)
            payload[kind] = json.loads(raw)
        except (OSError, ValueError):
            if result.returncode:
                raise WarehouseError(f"dbt_{operation}_failed") from None
            raise WarehouseError("invalid_dbt_artifacts") from None
    if result.returncode:
        raise WarehouseError(f"dbt_{operation}_failed")
    return {
        **artifact_evidence(payload["manifest"], payload["run_results"], operation, output),
        "artifacts": artifacts,
    }


def inventory(conn, output, candidate, generation):
    from psycopg import sql

    results = {}
    tables = conn.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname = %s", (output,)
    ).fetchall()
    if {name for (name,) in tables} != MODELS.keys():
        raise WarehouseError("analytical_output_inventory")
    for name in MODELS:
        relation = sql.Identifier(output, name)
        columns = conn.execute(sql.SQL("SELECT * FROM {} LIMIT 0").format(relation)).description
        if {c.name for c in columns} != {
            *OUTPUT_COLUMNS[name].split(),
            "candidate_id",
            "generation",
        }:
            raise WarehouseError("analytical_output_schema")
        if conn.execute(
            sql.SQL(
                "SELECT EXISTS (SELECT 1 FROM {} WHERE "
                "(candidate_id, generation) IS DISTINCT FROM (%s,%s))"
            ).format(relation),
            (candidate, generation),
        ).fetchone()[0]:
            raise WarehouseError("analytical_output_identity")
        results[name] = fingerprint(conn, relation)
    return results


def output_snapshot(conn, output, candidate, generation):
    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        return inventory(conn, output, candidate, generation)


def evidence_inventory(directory):
    return {
        f"{phase}/{kind}": sha256(read_bounded(directory / phase / f"{kind}.json", ARTIFACT_LIMIT))
        for phase in ("run", "test")
        for kind in ("manifest", "run_results")
    }


def build(conn, database, candidate, evidence_root, *, project=DBT_PROJECT):
    from psycopg.types.json import Jsonb

    candidate = identity(candidate)
    project = Path(project).resolve()
    evidence = Path(evidence_root).resolve() / candidate.hex
    with conn.transaction():
        row = conn.execute(
            """
            SELECT state, generation, project_sha FROM analytics_ops.candidate
            WHERE candidate_id = %s FOR UPDATE
        """,
            (candidate,),
        ).fetchone()
        if not row or row[0] != "frozen":
            raise WarehouseError("candidate_not_frozen")
        _, generation, expected_project = row
        if project_digest(project) != expected_project:
            raise WarehouseError("analytical_project_changed")
        conn.execute(
            """
            UPDATE analytics_ops.candidate SET state = 'building', build_started_at = clock_timestamp()
            WHERE candidate_id = %s
        """,
            (candidate,),
        )
    _, output = names = schemas(candidate)
    evidence_by_phase = {}
    try:
        evidence.mkdir(parents=True)
        evidence_by_phase["run"] = invoke_dbt(database, names, project, evidence, "run")
        before_tests = output_snapshot(conn, output, candidate, generation)
        evidence_by_phase["test"] = invoke_dbt(database, names, project, evidence, "test")
        if before_tests != output_snapshot(conn, output, candidate, generation):
            raise WarehouseError("analytical_output_changed_during_tests")
        if project_digest(project) != expected_project:
            raise WarehouseError("analytical_project_changed")
    except Exception as error:
        reason = error.code if isinstance(error, WarehouseError) else "analytical_build_error"
        conn.execute(
            """
            UPDATE analytics_ops.candidate SET state = 'rejected', failure = %s,
                build_evidence = %s, build_finished_at = clock_timestamp()
            WHERE candidate_id = %s AND state = 'building'
        """,
            (reason, Jsonb(evidence_by_phase), candidate),
        )
        if isinstance(error, WarehouseError):
            raise
        raise WarehouseError(reason) from None
    changed = conn.execute(
        """
        UPDATE analytics_ops.candidate SET state = 'built', outputs = %s,
            build_evidence = %s, build_finished_at = clock_timestamp()
        WHERE candidate_id = %s AND state = 'building' RETURNING candidate_id
    """,
        (Jsonb(before_tests), Jsonb(evidence_by_phase), candidate),
    ).fetchone()
    if not changed:
        raise WarehouseError("candidate_build_state_changed")
    return {
        "candidate_id": str(candidate),
        "state": "built",
        "outputs": before_tests,
        "dbt": evidence_by_phase,
    }
