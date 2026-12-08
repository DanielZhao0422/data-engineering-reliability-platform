import runpy
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from warehouse_fixtures import SERIES
from warehouse_fixtures import START as FIXTURE_START

from water_reliability.acquisition import acquire_batch, replay_manifest
from water_reliability.config import load_settings
from water_reliability.contracts import RequestWindow
from water_reliability.orchestration.cli import classification
from water_reliability.orchestration.configuration import Runtime
from water_reliability.orchestration.planning import recurring_group, restore_batch
from water_reliability.orchestration.quota import Limits, enforce
from water_reliability.orchestration.state import RETRYABLE, child, workflow_id
from water_reliability.orchestration.workflow import complete_group, confined
from water_reliability.planning import PlannedBatch
from water_reliability.raw_storage import decode_json
from water_reliability.request_guard import RequestBudget
from water_reliability.transport import AcquisitionError, BoundedClient, Response
from water_reliability.warehouse.artifacts import WarehouseError

START = datetime(2026, 11, 15, tzinfo=UTC)
HOUR = timedelta(hours=1)


class WorkflowPlanningTests(unittest.TestCase):
    settings = load_settings(Path("config/pilot.toml")).acquisition

    def test_gap_first_and_fair_required_group(self):
        checkpoints = {"a": START, "b": START + 2 * HOUR}
        plan = recurring_group(self.settings, ("a", "b"), START + 5 * HOUR, checkpoints)
        batches = [b for b in plan["batches"] if b["required"]]
        self.assertEqual(
            [(b["series_id"], b["window"][1]) for b in batches], [("a", "2026-11-15T01:00:00Z")]
        )
        self.assertEqual(plan["remaining_seconds"], 14400)
        self.assertEqual(plan["series"], ["a", "b"])

    def test_equal_checkpoints_do_not_plan_http(self):
        plan = recurring_group(self.settings, ("a",), START, {"a": START})
        self.assertEqual(plan["batches"], [])

    def test_required_group_rejects_missing_checkpoints(self):
        with self.assertRaisesRegex(WarehouseError, "recurring_checkpoints_required"):
            recurring_group(self.settings, ("a", "b"), START, {"a": START})

    def test_forward_overlap_and_daily_reconciliation_have_separate_required_flags(self):
        plan = recurring_group(self.settings, ("a",), START + 2 * HOUR, {"a": START + HOUR})
        required = [b for b in plan["batches"] if b["required"]]
        optional = [b for b in plan["batches"] if not b["required"]]
        self.assertEqual(required[0]["window"], ["2026-11-15T00:00:00Z", "2026-11-15T02:00:00Z"])
        self.assertIn("recent", {b["reason"] for b in optional})

    def test_required_coverage_checks_receipts_and_ignores_optional_failure(self):
        plan = {
            "batches": [{"batch_id": "x", "required": True}, {"batch_id": "y", "required": False}]
        }
        complete_group(plan, {"x": {"status": "applied"}, "y": {"status": "incomplete"}})
        complete_group(plan, {"x": {"status": "replayed"}})
        with self.assertRaisesRegex(WarehouseError, "required_load_group_incomplete"):
            complete_group(plan, {"x": {"status": "rejected"}})

    def test_tampered_batch_reference_refused(self):
        from water_reliability.contracts import parse_timestamp

        plan = recurring_group(self.settings, ("a",), START + HOUR, {"a": START})
        entry = next(b for b in plan["batches"] if b["required"])
        self.assertEqual(restore_batch(entry, parse_timestamp).batch_id, entry["batch_id"])
        with self.assertRaisesRegex(WarehouseError, "batch_identity_conflict"):
            restore_batch({**entry, "batch_id": "invalid"}, parse_timestamp)


class RequestBudgetTests(unittest.TestCase):
    def test_configured_bounds_cannot_exceed_provisional_policy(self):
        self.assertEqual((Limits().hourly, Limits().daily), (40, 320))
        for bounds in [(41, 320), (40, 321), (5, 4), (0, 20)]:
            with self.subTest(bounds=bounds), self.assertRaises(ValueError):
                Limits(*bounds)

    def test_accounting_denial_and_shared_cooldown_codes(self):
        enforce((39, 319, 1), 40, 320, False)
        for counts in ((40, 40, 0), (0, 320, 0)):
            with self.assertRaisesRegex(AcquisitionError, "durable_attempt_limit"):
                enforce(counts, 40, 320, False)
        with self.assertRaisesRegex(AcquisitionError, "shared_rate_limit_cooldown"):
            enforce((0, 0, 0), 40, 320, True)

    def test_retry_and_response_events_each_associate_a_distinct_reservation(self):
        quota = Mock()
        quota.debit.side_effect = ["first", "second"]
        transport = Mock(
            side_effect=[
                Response(503, b"", START),
                Response(200, b"{}", START, "application/json"),
            ]
        )
        client = BoundedClient(
            transport,
            RequestBudget(4, 1024),
            duration=5,
            request_timeout=4,
            quota=quota,
            sleep=lambda _: None,
        )
        with patch.object(client, "_wait"):
            result = client.fetch("simulated", Mock())
        self.assertEqual(result[0], 2)
        self.assertEqual(
            [call.args[0] for call in quota.response.call_args_list], ["first", "second"]
        )

    def test_budget_failure_prevents_dispatch(self):
        quota = Mock()
        quota.debit.side_effect = AcquisitionError("durable_attempt_limit")
        transport = Mock()
        client = BoundedClient(
            transport, RequestBudget(2, 1024), duration=5, request_timeout=4, quota=quota
        )
        with self.assertRaisesRegex(AcquisitionError, "durable_attempt_limit"):
            client.fetch("simulated", Mock())
        transport.assert_not_called()


class IdentityAndActivationTests(unittest.TestCase):
    def test_only_dag_and_run_determine_operation_identity(self):
        original = workflow_id("pipeline", "manual-1")
        self.assertEqual(original, workflow_id("pipeline", "manual-1"))
        self.assertNotEqual(original, workflow_id("pipeline", "manual-2"))
        self.assertNotEqual(original, workflow_id("gate", "manual-1"))
        self.assertNotEqual(child(original, "publish"), child(original, "freeze"))

    def test_safe_mode_is_explicit_and_gate_mode_cannot_be_selected_from_environment(self):
        self.assertEqual(Runtime.from_env({}).mode, "disabled")
        self.assertEqual(Runtime.from_env({"WATER_ORCHESTRATION_MODE": "archive"}).mode, "archive")
        with self.assertRaisesRegex(WarehouseError, "invalid_orchestration_configuration"):
            Runtime.from_env({"WATER_ORCHESTRATION_MODE": "fixture"})

    def test_live_mode_needs_two_controls_and_offline_modes_reject_controls(self):
        with self.assertRaisesRegex(WarehouseError, "live_acquisition_disabled"):
            Runtime.from_env({"WATER_ORCHESTRATION_MODE": "live", "WATER_SCHEDULE_ENABLED": "1"})
        with self.assertRaisesRegex(WarehouseError, "invalid_orchestration_configuration"):
            Runtime.from_env({"WATER_ORCHESTRATION_MODE": "archive", "WATER_LIVE_AUTHORIZED": "1"})
        config = Runtime.from_env(
            {
                "WATER_ORCHESTRATION_MODE": "live",
                "WATER_SCHEDULE_ENABLED": "1",
                "WATER_LIVE_AUTHORIZED": "1",
            }
        )
        self.assertEqual(config.mode, "live")
        with self.assertRaisesRegex(WarehouseError, "live_acquisition_disabled"):
            Runtime.from_env({}).transport(None)

    def test_permanent_rejections_do_not_consume_an_airflow_retry(self):
        for code in ("candidate_stale", "dbt_test_failed", "required_load_group_incomplete"):
            self.assertEqual(classification(WarehouseError(code), "publish"), code)
            self.assertNotIn(code, RETRYABLE)
        self.assertIn("warehouse_busy", RETRYABLE)
        self.assertIn("database_outcome_uncertain", RETRYABLE)

    def test_references_cannot_escape_private_volume(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            self.assertEqual(confined(root, "run/complete.json"), root / "run/complete.json")
            with self.assertRaisesRegex(WarehouseError, "unsafe_manifest_reference"):
                confined(root, "../unapproved.json")

    def test_production_dag_uses_private_configuration_by_default(self):
        compose = Path("orchestration/local/compose.yaml").read_text()
        ui = Path("orchestration/local/ui.yaml").read_text()
        self.assertNotIn("ports:", compose)
        self.assertIn("internal: true", compose)
        self.assertIn('SIMPLE_AUTH_MANAGER_ALL_ADMINS: "false"', compose)
        self.assertIn("127.0.0.1:", ui)
        self.assertNotIn("WATER_LIVE_AUTHORIZED", compose)


class FixtureTransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = runpy.run_path("orchestration/verification/gate.py")["Fixture"]

    def capture(self, folder, scenario, *, page_bytes=128 * 1024):
        batch = PlannedBatch(
            SERIES.series_id, RequestWindow(FIXTURE_START, FIXTURE_START + HOUR), "recurring"
        )
        return acquire_batch(
            Path(folder),
            scenario,
            batch,
            SERIES,
            BoundedClient(
                self.fixture(scenario),
                RequestBudget(6, 256 * 1024),
                page_bytes=page_bytes,
                duration=5,
                request_timeout=4,
                sleep=lambda _: None,
            ),
            page_size=100,
            max_pages=4,
        )

    def test_real_replay_checks_pagination_retry_and_equivalent_duplicates(self):
        with TemporaryDirectory() as folder:
            path = self.capture(folder, "initial")
            manifest = decode_json(path.read_bytes())
            self.assertEqual(
                (manifest["requests"], len(manifest["pages"]), manifest["retries"]), (3, 2, 1)
            )
            result = replay_manifest(path)
            self.assertEqual(len(result["records"]), 1)
            self.assertEqual(result["counts"]["identical_duplicates"], 1)

    def test_conflicting_duplicate_is_quarantined(self):
        with TemporaryDirectory() as folder:
            result = replay_manifest(self.capture(folder, "conflict"))
            self.assertFalse(result["warehouse_eligible"])
            self.assertGreater(result["counts"]["quarantine"], 0)

    def test_oversized_fixture_stays_incomplete(self):
        with TemporaryDirectory() as folder:
            path = self.capture(folder, "oversize", page_bytes=20)
            self.assertEqual(path.name, "incomplete.json")
            self.assertEqual(decode_json(path.read_bytes())["failure"], "response_byte_limit")

    def test_revision_absence_and_return_keep_the_observation_key(self):
        with TemporaryDirectory() as folder:
            original = replay_manifest(self.capture(folder, "initial"))["records"][0]
            revised = replay_manifest(self.capture(folder, "revision"))["records"][0]
            absent = replay_manifest(self.capture(folder, "absence"))
            returned = replay_manifest(self.capture(folder, "reappearance"))["records"][0]
            self.assertEqual(absent["records"], [])
            fields = ("source_system", "time_series_id", "observation_time_utc", "source_uuid")
            self.assertEqual([revised[k] for k in fields], [original[k] for k in fields])
            self.assertNotEqual(revised["business_hash"], original["business_hash"])
            self.assertEqual(returned["business_hash"], original["business_hash"])
