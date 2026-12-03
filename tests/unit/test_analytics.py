"""Offline analytical contracts. PostgreSQL and dbt behavior is exercised by the owner gate."""

import copy
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID

from water_reliability.analytics.build import artifact_evidence
from water_reliability.analytics.contracts import (
    MANDATORY_TESTS,
    MODELS,
    Scope,
    identity,
    project_digest,
    schemas,
)
from water_reliability.analytics.snapshot import generation, snapshot_admission
from water_reliability.warehouse.artifacts import WarehouseError
from water_reliability.warehouse.database import LOCK_KEY, migrate

CANDIDATE = UUID("10000000-0000-4000-8000-000000000001")
INVOCATION = "20000000-0000-4000-8000-000000000001"
ROSTER = "a" * 64
START = "2026-11-15T00:00:00Z"
END = "2026-11-15T01:00:00Z"
AS_OF = "2026-11-15T02:00:00Z"


class AnalyticalContractTests(unittest.TestCase):
    def test_schema_names_use_canonical_identity(self):
        expected = ("input_" + CANDIDATE.hex, "candidate_" + CANDIDATE.hex)
        self.assertEqual(schemas(str(CANDIDATE).upper()), expected)
        for invalid in ("../untrusted", "", None, UUID(int=0)):
            with (
                self.subTest(invalid=invalid),
                self.assertRaisesRegex(WarehouseError, "invalid_analytical_identity"),
            ):
                identity(invalid)

    def test_default_coverage_policy_requires_roster_and_full_scope(self):
        scope = Scope.parse(ROSTER, START, END, AS_OF, START)
        self.assertEqual(
            scope.coverage_policy(),
            {
                "series": [],
                "start": "2026-11-15T00:00:00+00:00",
                "end": "2026-11-15T01:00:00+00:00",
            },
        )

    def test_explicit_validation_policy_is_canonical_and_in_scope(self):
        scope = Scope.parse(
            ROSTER,
            START,
            END,
            AS_OF,
            START,
            required_series=["second", "first", "second"],
            required_window=(START, "2026-11-15T00:15:00Z"),
        )
        self.assertEqual(scope.coverage_policy()["series"], ["first", "second"])
        self.assertEqual(scope.coverage_policy()["end"], "2026-11-15T00:15:00+00:00")

    def test_invalid_analytical_ranges(self):
        for bounds in (
            (START, START, AS_OF, START),
            (START, END, START, START),
            (START, END, AS_OF, AS_OF),
            ("2026-01-01T00:00:00Z", END, AS_OF, START),
        ):
            with (
                self.subTest(bounds=bounds),
                self.assertRaisesRegex(WarehouseError, "invalid_analytical_scope"),
            ):
                Scope.parse(ROSTER, *bounds)
        with self.assertRaisesRegex(WarehouseError, "invalid_analytical_scope"):
            Scope.parse(ROSTER, START, END, AS_OF, START, required_window=(START, AS_OF))

    def test_production_dbt_files_match_declared_inventory(self):
        project = Path(__file__).resolve().parents[2] / "analytics" / "dbt"
        self.assertEqual({p.stem for p in (project / "models").glob("*.sql")}, MODELS.keys())
        self.assertEqual({p.stem for p in (project / "tests").glob("*.sql")}, MANDATORY_TESTS)
        self.assertRegex(project_digest(project), "^[0-9a-f]{64}$")


def artifacts(operation):
    output = schemas(CANDIDATE)[1]
    models = {
        f"model.water_analytics.{model}": {
            "name": model,
            "package_name": "water_analytics",
            "resource_type": "model",
            "schema": output,
            "alias": model,
            "config": {"materialized": "table"},
        }
        for model in MODELS
    }
    tests = {
        f"test.water_analytics.{name}": {
            "name": name,
            "package_name": "water_analytics",
            "resource_type": "test",
        }
        for name in (*sorted(MANDATORY_TESTS), "generic_fixture")
    }
    manifest = {"metadata": {"invocation_id": INVOCATION}, "nodes": {**models, **tests}}
    results = {
        "metadata": {"invocation_id": INVOCATION},
        "elapsed_time": 1.25,
        "results": [
            {"unique_id": node, "status": "success" if operation == "run" else "pass"}
            for node in (models if operation == "run" else tests)
        ],
    }
    return manifest, results, output


class DbtEvidenceTests(unittest.TestCase):
    def check(self, operation, fixture):
        manifest, result, output = fixture
        return artifact_evidence(manifest, result, operation, output)

    def test_success_attests_both_invocation_inventories(self):
        for operation, count in (("run", len(MODELS)), ("test", len(MANDATORY_TESTS) + 1)):
            with self.subTest(operation=operation):
                detail = self.check(operation, artifacts(operation))
                self.assertEqual(detail["invocation_id"], INVOCATION)
                self.assertEqual(len(detail["results"]), count)

    def test_missing_and_duplicate_model_results_are_rejected(self):
        for duplicate in (False, True):
            with self.subTest(duplicate=duplicate):
                fixture = artifacts("run")
                results = fixture[1]["results"]
                row = results.pop()
                if duplicate:
                    results.extend([row, copy.copy(row)])
                with self.assertRaisesRegex(WarehouseError, "dbt_result_inventory"):
                    self.check("run", fixture)

    def test_wrong_schema_does_not_qualify_output(self):
        fixture = artifacts("run")
        fixture[0]["nodes"]["model.water_analytics.discharge_daily"]["schema"] = "wrong_schema"
        with self.assertRaisesRegex(WarehouseError, "dbt_model_inventory"):
            self.check("run", fixture)

    def test_missing_test_manifest_entry_cannot_be_hidden(self):
        fixture = artifacts("test")
        uid = "test.water_analytics.coverage_invariants"
        del fixture[0]["nodes"][uid]
        fixture[1]["results"] = [row for row in fixture[1]["results"] if row["unique_id"] != uid]
        with self.assertRaisesRegex(WarehouseError, "dbt_test_inventory"):
            self.check("test", fixture)

    def test_skips_warns_and_test_failures_are_not_passes(self):
        for status in ("skipped", "warn", "fail", "error"):
            with self.subTest(status=status):
                fixture = artifacts("test")
                fixture[1]["results"][0]["status"] = status
                with self.assertRaisesRegex(WarehouseError, "dbt_required_result_failed"):
                    self.check("test", fixture)

    def test_results_from_another_invocation_are_rejected(self):
        fixture = artifacts("test")
        fixture[1]["metadata"]["invocation_id"] = str(CANDIDATE)
        with self.assertRaisesRegex(WarehouseError, "dbt_invocation_mismatch"):
            self.check("test", fixture)


class AdmissionContractTests(unittest.TestCase):
    def test_repeatable_read_is_established_after_session_admission(self):
        conn = Mock()
        conn.transaction.return_value = nullcontext()
        conn.execute.return_value.fetchone.return_value = (True,)
        with snapshot_admission(conn):
            conn.execute("SELECT candidate_inputs")
        self.assertEqual(
            [call.args for call in conn.execute.call_args_list],
            [
                ("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)),
                ("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ",),
                ("SELECT pg_try_advisory_xact_lock(%s)", (LOCK_KEY,)),
                ("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,)),
                ("SELECT candidate_inputs",),
            ],
        )

    def test_refused_session_has_no_transaction(self):
        conn = Mock()
        conn.execute.return_value.fetchone.return_value = (False,)
        with self.assertRaisesRegex(WarehouseError, "warehouse_busy"), snapshot_admission(conn):
            self.fail("busy caller entered snapshot")
        conn.transaction.assert_not_called()

    def test_generation_uses_receipt_table_and_accepts_gaps(self):
        conn = Mock()
        conn.execute.return_value.fetchone.return_value = (17,)
        self.assertEqual(generation(conn), 17)
        self.assertIn("max(receipt_id)", conn.execute.call_args.args[0])
        self.assertIn("water_ops.receipt", conn.execute.call_args.args[0])

    def test_migration_schema_must_be_allowlisted(self):
        conn = Mock()
        with self.assertRaisesRegex(WarehouseError, "invalid_migration_schema"):
            migrate(conn, Path("analytics/migrations"), schema="arbitrary_schema")
        conn.execute.assert_not_called()
