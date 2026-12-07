import io
import json
import unittest
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import UUID

from warehouse_fixtures import HOUR, SERIES, START, observation, roster

from water_reliability.config import load_settings
from water_reliability.contracts import RequestWindow
from water_reliability.orchestration import historical
from water_reliability.orchestration.quota import BOOTSTRAP_LIMITS, DurableQuota, Limits, enforce
from water_reliability.planning import PlannedBatch
from water_reliability.raw_storage import encode_json
from water_reliability.transport import AcquisitionError, Response
from water_reliability.warehouse.artifacts import WarehouseError

SETTINGS = load_settings(Path("config/pilot.toml"))
KEY = "x" * 40
BATCH = PlannedBatch(SERIES.series_id, RequestWindow(START, START + HOUR), "bootstrap")


class MemoryState:
    identity = UUID("12345678-1234-1234-1234-123456789abc")
    cutoff = historical.VALIDATION_END

    def __init__(self):
        self.storage = {}
        self.conn = Mock()
        self.conn.execute.return_value.fetchone.return_value = (historical.END + HOUR,)

    def get(self, name):
        return self.storage.get(name)

    def remember(self, name, value):
        actual = self.storage.setdefault(name, value)
        if actual != value:
            raise AssertionError("intent conflict")
        return actual

    def admission(self):
        return nullcontext()


class HistoricalPlanningTests(unittest.TestCase):
    def test_refresh_uses_eight_new_captures_with_ordinary_policy(self):
        args = historical.parser().parse_args(["refresh", "--live"])
        approved = SimpleNamespace(
            digest="digest", entries=dict.fromkeys(SETTINGS.source.series_ids)
        )
        state = MemoryState()
        reused = {
            batch.batch_id: (Path("capture"), "digest") for batch in historical.validation_batches()
        }
        with (
            patch.object(historical, "State", return_value=state),
            patch.object(historical, "accepted_scopes", return_value=[]),
            patch.object(historical, "require_linux_storage"),
            patch.object(historical, "audit_validation", return_value=reused),
            patch.object(historical, "load_capture") as load,
            patch.object(historical, "collect", return_value=("complete", 8)) as collect,
            redirect_stdout(io.StringIO()),
        ):
            result = historical.execute_refresh(
                args,
                Mock(),
                SimpleNamespace(raw=Path("raw")),
                KEY,
                state.conn,
                SETTINGS,
                approved,
                [],
            )
        self.assertEqual(result, 0)
        self.assertEqual(load.call_count, 2)
        dispatched = collect.call_args.args[5]
        self.assertEqual(len(dispatched), 8)
        self.assertTrue(all(batch.batch_id not in reused for batch in dispatched))
        self.assertEqual({batch.window.start for batch in dispatched}, {historical.END})
        self.assertEqual({batch.window.end for batch in dispatched}, {historical.VALIDATION_END})
        self.assertEqual(collect.call_args.kwargs, {"validation": False})

    def test_refresh_replay_requires_all_committed_receipts_before_loading(self):
        args = historical.parser().parse_args(["refresh-replay"])
        batches = historical.validation_batches()
        approved = SimpleNamespace(
            digest="digest", entries={batch.series_id: None for batch in batches}
        )
        state = MemoryState()
        state.conn.execute.return_value.fetchone.side_effect = [
            (historical.VALIDATION_END,),
            (1,),
            None,
        ]
        captures = {batch.batch_id: (Path("capture"), "digest") for batch in batches}
        proof = SimpleNamespace(
            context={"execution_id": "execution", "processing_id": "processing"}
        )
        with (
            patch.object(historical, "State", return_value=state),
            patch.object(historical, "accepted_scopes", return_value=[]),
            patch.object(historical, "require_linux_storage"),
            patch.object(historical, "audit_validation", return_value=captures),
            patch.object(historical, "verified_batch", return_value=proof),
            patch.object(historical, "load_capture") as load,
            patch.object(historical, "collect") as collect,
            self.assertRaisesRegex(WarehouseError, "refresh_committed_receipt_required"),
        ):
            historical.execute_refresh(
                args,
                Mock(),
                SimpleNamespace(raw=Path("raw")),
                None,
                state.conn,
                SETTINGS,
                approved,
                [],
            )
        load.assert_not_called()
        collect.assert_not_called()

    def test_refresh_publication_uses_exact_trailing_window(self):
        state = MemoryState()
        with (
            patch.object(historical, "freeze", return_value={"state": "published"}) as freeze,
            patch.object(historical, "change_release", return_value={}),
            redirect_stdout(io.StringIO()),
        ):
            historical.publish_history(Mock(), state, roster(), Path("."), 1, refresh=True)
        scope = freeze.call_args.args[2]
        self.assertEqual(scope.start, historical.START + HOUR)
        self.assertEqual(scope.end, historical.VALIDATION_END)

    def test_refresh_publication_waits_for_refresh_coverage(self):
        args = historical.parser().parse_args(["refresh-publish", "--publish"])
        approved = SimpleNamespace(digest="digest", entries={SERIES.series_id: SERIES})
        state = MemoryState()
        with (
            patch.object(historical, "State", return_value=state),
            patch.object(historical, "accepted_scopes", return_value=[]),
            patch.object(historical, "publish_history") as publish,
            self.assertRaisesRegex(WarehouseError, "refresh_coverage_incomplete"),
        ):
            historical.execute_refresh(
                args, Mock(), Mock(), None, state.conn, SETTINGS, approved, []
            )
        publish.assert_not_called()

    def test_frozen_scope_contains_900_unique_daily_batches(self):
        approved = SimpleNamespace(entries=dict.fromkeys(SETTINGS.source.series_ids))
        batches = historical.historical_batches(SETTINGS, approved)
        self.assertEqual(len({batch.batch_id for batch in batches}), 900)
        self.assertEqual(batches[0].window.start, historical.START)
        self.assertEqual(batches[-1].window.end, historical.END)
        self.assertEqual({b.window.end - b.window.start for b in batches}, {timedelta(days=1)})

    def test_only_matching_full_coverage_skips_a_batch(self):
        for series, start, end in [
            (SERIES.series_id, START, START + HOUR - timedelta(seconds=1)),
            (SERIES.series_id, START + HOUR, START + 2 * HOUR),
            ("other", START, START + HOUR),
        ]:
            self.assertEqual(historical.remaining_batches([BATCH], [(series, start, end)]), [BATCH])
        self.assertEqual(
            historical.remaining_batches([BATCH], [(SERIES.series_id, START, START + HOUR)]), []
        )

    def test_publish_with_a_gap_never_freezes(self):
        runtime = Mock()
        runtime.inputs.return_value = SETTINGS, roster()
        args = historical.parser().parse_args(["publish", "--publish"])
        with (
            patch.object(historical, "historical_batches", return_value=[BATCH]),
            patch.object(historical, "accepted_scopes", return_value=[]),
            patch.object(historical, "state_for", return_value=MemoryState()),
            patch.object(historical, "publish_history") as publish,
            self.assertRaisesRegex(WarehouseError, "historical_coverage_incomplete"),
        ):
            historical.execute(args, Mock(), runtime, None)
        publish.assert_not_called()

    def test_publication_reuses_candidate_scope_and_operation_id(self):
        state = MemoryState()
        with (
            patch.object(
                historical, "freeze", side_effect=[{"state": "built"}, {"state": "published"}]
            ) as freeze,
            patch.object(historical, "build") as build,
            patch.object(historical, "validate") as validate,
            patch.object(historical, "change_release", return_value={}) as publish,
            redirect_stdout(io.StringIO()),
        ):
            historical.publish_history(Mock(), state, roster(), Path("."), 1)
            historical.publish_history(Mock(), state, roster(), Path("."), 1)
        build.assert_not_called()
        validate.assert_called_once()
        self.assertEqual(freeze.call_args_list[0].args[1:], freeze.call_args_list[1].args[1:])
        self.assertEqual(publish.call_args_list[0].args[1:], publish.call_args_list[1].args[1:])

    def test_status_serializes_cooldown_and_measures_pinned_daily_rows(self):
        conn = Mock()
        conn.execute.return_value.fetchone.return_value = (2, 20, 19, 1, 1024)
        conn.execute.return_value.fetchall.return_value = [
            ("recorded-request", "capture-id", historical.END)
        ]
        database = Mock()
        database.connect.return_value.execute.return_value.fetchall.return_value = [
            ('{"valid":1}',)
        ]
        report = {
            "publication": {"release_id": str(MemoryState.identity)},
            "checkpoints": [{"covered_until": historical.END}],
            "request_budget": {"cooldown_until": historical.END + HOUR},
        }
        with (
            patch.object(historical, "health", return_value=report),
            redirect_stdout(io.StringIO()) as out,
        ):
            historical.report_status(database, conn, roster(), [BATCH])
        result = json.loads(out.getvalue())
        self.assertEqual(result["remaining_batches"], 1)
        self.assertEqual(result["request_budget"]["cooldown_until"], "2026-12-03T01:00:00Z")
        self.assertEqual(result["pending_requests"][0]["request_id"], "recorded-request")
        self.assertEqual(result["pinned_daily_sample"]["rows"], 1)
        self.assertEqual(result["pinned_daily_sample"]["ndjson_payload_bytes"], 12)


class HistoricalCaptureTests(unittest.TestCase):
    def test_shared_admission_error_keeps_its_stop_reason_in_cli(self):
        with (
            patch.object(historical, "credentials", return_value=nullcontext()),
            patch.object(
                historical, "execute", side_effect=AcquisitionError("durable_attempt_limit")
            ),
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertEqual(historical.main(["status"]), 1)
        self.assertEqual(json.loads(out.getvalue())["reason"], "durable_attempt_limit")

    def test_activation_and_stdin_credential_are_explicit(self):
        for args in (
            ["validate-key"],
            ["bootstrap"],
            ["publish"],
            ["validate-key", "--live", "--bootstrap-quota"],
        ):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                historical.parser().parse_args(args)
        self.assertEqual(historical.read_key(io.BytesIO((KEY + "\n").encode())), KEY)
        raw = ("bad:" + KEY).encode()
        with self.assertRaisesRegex(WarehouseError, "^registered_key_required$"):
            historical.read_key(io.BytesIO(raw))
        for args in (
            ["bootstrap", "--live", "--batches", "31"],
            ["bootstrap", "--live", "--bootstrap-quota", "--batches", "251"],
        ):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                historical.main(args)

    def test_elevated_group_preserves_per_capture_request_and_shared_byte_bounds(self):
        state = MemoryState()
        state.identity = historical.workflow_id(historical.WORKFLOW, historical.HISTORY)
        limits_seen = []

        def capture(_root, _execution, _batch, _series, client, **_kwargs):
            limits_seen.append((client.budget.max_requests, client.budget.bytes_remaining))
            client.budget.reserve_attempt()
            client.budget.account_chunk(100)
            return Path("complete.json")

        manifest = encode_json(
            {
                "reason": "bootstrap",
                "requests": 1,
                "retries": 0,
                "downloaded_bytes": 100,
                "elapsed_seconds": 0.1,
            }
        )
        with (
            patch.object(historical, "next_capture", return_value=("capture", "id", None)),
            patch.object(
                historical, "disk_usage", return_value=SimpleNamespace(free=2 * historical.MIN_FREE)
            ),
            patch.object(historical, "require_quota") as preflight,
            patch.object(historical, "DurableQuota") as quota,
            patch.object(historical, "acquire_batch", side_effect=capture),
            patch.object(historical, "read_bounded", return_value=manifest),
            patch.object(historical, "verify_capture", return_value=("digest", {}, True)),
            patch.object(historical, "response_summary", return_value=[]),
            patch.object(historical, "load", return_value={"status": "applied"}),
            patch.object(historical, "sleep") as pause,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(
                historical.collect(
                    Mock(),
                    state,
                    Path("."),
                    SETTINGS,
                    roster(),
                    [BATCH] * 251,
                    KEY,
                    validation=False,
                    limits=BOOTSTRAP_LIMITS,
                ),
                ("paused", 250),
            )
        self.assertEqual(quota.call_count, 250)
        self.assertTrue(
            all(call.kwargs["limits"] is BOOTSTRAP_LIMITS for call in quota.call_args_list)
        )
        self.assertTrue(all(call.args[1] is BOOTSTRAP_LIMITS for call in preflight.call_args_list))
        self.assertEqual(pause.call_count, 249)
        cap = SETTINGS.acquisition.max_download_bytes
        self.assertEqual(limits_seen, [(min(40, 250 - i), cap - 100 * i) for i in range(250)])

    def test_elevated_caps_apply_to_totals_including_pending(self):
        enforce((249, 1199, 3), BOOTSTRAP_LIMITS.hourly, BOOTSTRAP_LIMITS.daily, False)
        for counts in ((250, 250, 3), (249, 1200, 3)):
            with self.assertRaisesRegex(AcquisitionError, "durable_attempt_limit"):
                enforce(counts, BOOTSTRAP_LIMITS.hourly, BOOTSTRAP_LIMITS.daily, False)
        with self.assertRaisesRegex(AcquisitionError, "shared_rate_limit_cooldown"):
            enforce((0, 0, 0), BOOTSTRAP_LIMITS.hourly, BOOTSTRAP_LIMITS.daily, True)

    def test_elevated_admission_requires_the_persisted_bootstrap_capture(self):
        conn = Mock()
        conn.transaction.return_value = nullcontext()
        conn.execute.return_value.fetchone.side_effect = [(None,), (False,)]
        quota = DurableQuota(lambda: conn, "unrelated", limits=BOOTSTRAP_LIMITS)
        with self.assertRaisesRegex(AcquisitionError, "bootstrap_quota_scope_required"):
            quota.debit(0)
        self.assertEqual(conn.execute.call_count, 2)
        self.assertEqual((Limits().hourly, Limits().daily), (40, 320))

    def test_lower_provider_limit_sets_cooldown_for_elevated_policy(self):
        conn = Mock()
        conn.transaction.return_value = nullcontext()
        conn.execute.return_value.fetchone.return_value = (None,)
        quota = DurableQuota(lambda: conn, "historical", limits=BOOTSTRAP_LIMITS)
        quota.response(UUID(int=1), Response(200, b"{}", START, rate_limit=200))
        statement, params = conn.execute.call_args.args
        self.assertIn("UPDATE orchestration_ops.quota", statement)
        self.assertEqual(params, (3600, 3600))

    def test_interrupted_attempt_gets_distinct_identity_and_missing_verified_capture_stops(self):
        state = MemoryState()
        with TemporaryDirectory() as folder:
            root = Path(folder)
            name, execution, _ = historical.next_capture(state, root, BATCH)
            state.remember(name, {"execution_id": execution})
            _, next_execution, _ = historical.next_capture(state, root, BATCH)
            self.assertNotEqual(execution, next_execution)
            state.remember(f"verified:{BATCH.batch_id}", {"execution_id": execution})
            with self.assertRaisesRegex(WarehouseError, "verified_capture_missing"):
                historical.next_capture(state, root, BATCH)

    def test_real_capture_and_replay_after_uncertain_load_use_one_reserved_request(self):
        state = MemoryState()
        events = []

        def debit(_):
            events.append("reserved")
            return "reservation"

        def transport(_url, budget, *_args, **_kwargs):
            events.append("http")
            body = encode_json(
                {
                    "type": "FeatureCollection",
                    "features": [observation()],
                    "links": [],
                    "numberReturned": 1,
                }
            )
            budget.account_chunk(len(body))
            return Response(200, body, datetime.now(UTC), "application/json", rate_limit=1000)

        with (
            TemporaryDirectory() as folder,
            patch.object(
                historical, "disk_usage", return_value=SimpleNamespace(free=2 * historical.MIN_FREE)
            ),
            patch.object(historical, "require_quota"),
            patch.object(historical, "DurableQuota") as quota,
            patch.object(historical, "HttpsTransport", return_value=transport),
            patch.object(
                historical,
                "load",
                side_effect=[
                    {"status": "commit_unknown", "reason": "commit_acknowledgment_uncertain"},
                    {"status": "replayed", "batch_id": BATCH.batch_id, "receipt_id": 1},
                ],
            ) as load,
            redirect_stdout(io.StringIO()) as output,
        ):
            quota.return_value.debit.side_effect = debit
            root = Path(folder)
            with self.assertRaisesRegex(WarehouseError, "commit_acknowledgment_uncertain"):
                historical.collect(
                    Mock(), state, root, SETTINGS, roster(), [BATCH], KEY, validation=False
                )
            self.assertEqual(
                historical.collect(
                    Mock(), state, root, SETTINGS, roster(), [BATCH], KEY, validation=False
                ),
                ("complete", 1),
            )
            self.assertEqual(load.call_args_list[0].args[1:], load.call_args_list[1].args[1:])
            self.assertEqual(events, ["reserved", "http"])
            self.assertNotIn(KEY, output.getvalue())
            self.assertIn('"rate_limit": 1000', output.getvalue())
            quota.return_value.response.assert_called_once()

    def test_shared_ledger_rejection_blocks_transport(self):
        state = MemoryState()
        with (
            TemporaryDirectory() as folder,
            patch.object(
                historical, "disk_usage", return_value=SimpleNamespace(free=2 * historical.MIN_FREE)
            ),
            patch.object(historical, "require_quota"),
            patch.object(historical, "DurableQuota") as quota,
            patch.object(historical, "HttpsTransport") as transport,
            redirect_stdout(io.StringIO()),
        ):
            quota.return_value.debit.side_effect = AcquisitionError("shared_rate_limit_cooldown")
            with self.assertRaisesRegex(WarehouseError, "shared_rate_limit_cooldown"):
                historical.collect(
                    Mock(), state, Path(folder), SETTINGS, roster(), [BATCH], KEY, validation=False
                )
            transport.return_value.assert_not_called()

    def test_validation_attempt_limit_counts_prior_uncertain_reservations(self):
        state = MemoryState()
        state.conn.execute.return_value.fetchone.return_value = (4,)
        with (
            TemporaryDirectory() as folder,
            patch.object(historical, "HttpsTransport") as transport,
        ):
            self.assertEqual(
                historical.collect(
                    Mock(), state, Path(folder), SETTINGS, roster(), [BATCH], KEY, validation=True
                ),
                ("paused", 0),
            )
            self.assertEqual(state.conn.execute.call_args.args[1], (state.identity,))
            transport.return_value.assert_not_called()
