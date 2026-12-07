import io
import json
import tarfile
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qsl, urlsplit

from water_reliability import cli
from water_reliability.acquisition import (
    PageChain,
    Series,
    acquire_batch,
    export_replay,
    replay_manifest,
)
from water_reliability.config import load_settings
from water_reliability.contracts import RequestWindow, parse_timestamp
from water_reliability.live_validation import (
    CONTROL,
    STATIONS_WITH_FERNDALE,
    run_pilot,
    validate_roster,
)
from water_reliability.planning import PlannedBatch, plan_batches
from water_reliability.raw_storage import decode_json, encode_json, put, sha256
from water_reliability.request_guard import RequestBudget
from water_reliability.transport import (
    BoundedClient,
    HttpsTransport,
    Response,
    RollingQuota,
    retry_after,
)

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = load_settings(ROOT / "config/pilot.toml").acquisition
FIXTURE = ROOT / "tests/fixtures/synthetic_discharge.json"
START = parse_timestamp("2024-02-29T00:00:00Z")
END = START + timedelta(hours=1)
BATCH = PlannedBatch("synthetic-series", RequestWindow(START, END), "unit-test")
SERIES = Series(BATCH.series_id, CONTROL)


def feature(identifier=1, minute=0, **fields):
    item = json.loads(FIXTURE.read_bytes())
    item["id"] = f"00000000-0000-4000-8000-{identifier:012}"
    item["properties"].update(
        {"monitoring_location_id": CONTROL, "time": f"2024-02-29T00:{minute:02}:00Z"} | fields
    )
    return item


def payload(features=(), next_url=None, **fields):
    return encode_json(
        {
            "type": "FeatureCollection",
            "features": list(features),
            "numberReturned": len(features),
            "links": [{"rel": "next", "href": next_url}] if next_url else [],
        }
        | fields
    )


class Clock:
    now = 0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class ScriptedTransport:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.urls = []
        self.queries = []

    def __call__(self, url, budget, cap, deadline, *, query=None):
        self.urls.append(url)
        self.queries.append(query)
        value = next(self.replies)
        if callable(value):
            value = value(url)
        if isinstance(value, bytes):
            value = (200, value, None, None)
        status, body, error, retry_after_seconds = value
        budget.account_chunk(len(body))
        return Response(
            status, body, datetime.now(UTC), "application/geo+json", retry_after_seconds, error
        )


class PlanningTests(unittest.TestCase):
    def plan(self, mode, cutoff=END, **kwargs):
        return plan_batches(SETTINGS, ("a",), cutoff, mode, **kwargs)

    def test_bootstrap_leap_day_and_stable_identity(self):
        cutoff = parse_timestamp("2024-03-01T00:00:00Z")
        planned = self.plan("bootstrap", cutoff)
        self.assertEqual(len(planned), 90)
        self.assertEqual(planned[-1].window, RequestWindow(START, cutoff))
        self.assertEqual(planned[0].window.start, parse_timestamp("2023-12-02T00:00:00Z"))
        self.assertTrue(all(a.window.end == b.window.start for a, b in zip(planned, planned[1:])))
        self.assertEqual(
            planned, self.plan("bootstrap", parse_timestamp("2024-02-29T16:00:00-08:00"))
        )
        self.assertFalse(planned[-1].window.contains(cutoff))

    def test_overlap_and_bounded_outage_catchup(self):
        cp = START - timedelta(days=30)
        actual = self.plan("recurring", checkpoints={"a": cp})
        self.assertEqual(actual[0].window.start, cp - timedelta(hours=3))
        self.assertEqual(actual[-1].window.end, cp + timedelta(days=7))
        self.assertEqual(self.plan("recurring", checkpoints={"a": END}), ())
        with self.assertRaises(ValueError):
            self.plan("recurring", checkpoints={"a": END + timedelta(hours=1)})
        with self.assertRaises(ValueError):
            self.plan("recurring")

    def test_recent_rotation_and_manual_bound(self):
        (recent,) = self.plan("recent")
        self.assertEqual(recent.window.end, START)
        (first,) = self.plan("older")
        (second,) = self.plan("older", END + timedelta(days=1))
        self.assertNotEqual(first.window, second.window)
        self.assertLessEqual(first.window.end, recent.window.start)
        with self.assertRaises(ValueError):
            self.plan("manual", manual_window=RequestWindow(END - timedelta(days=91), END))
        (manual,) = self.plan("manual", manual_window=RequestWindow(START, END))
        self.assertEqual(
            manual.batch_id, PlannedBatch("a", RequestWindow(START, END), "other").batch_id
        )


class AcquisitionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def run_batch(self, *responses, max_pages=4, attempts=10, max_bytes=65536, duration=30):
        transport = ScriptedTransport(*responses)
        clock = Clock()
        client = BoundedClient(
            transport,
            RequestBudget(attempts, max_bytes),
            duration=duration,
            request_timeout=10,
            clock=clock.time,
            sleep=clock.sleep,
        )
        manifest = acquire_batch(
            self.root,
            f"x-{len(list(self.root.glob('usgs/*')))}",
            BATCH,
            SERIES,
            client,
            page_size=10,
            max_pages=max_pages,
        )
        return manifest, decode_json(manifest.read_bytes()), transport

    def test_multiple_pages_retry_duplicates_and_deterministic_export(self):
        value = "12345678901234567890.1234567890"
        first = feature(value=value)
        duplicate = feature(
            4,
            time="2024-02-28T16:00:00-08:00",
            value="12345678901234567890.123456789",
            last_modified="2024-03-03T00:00:00Z",
        )
        last = feature(2, 15, value="0")
        boundary = feature(3, time="2024-02-29T01:00:00Z", value="99")
        manifest, summary, transport = self.run_batch(
            (503, b"temporarily unavailable", None, 1),
            lambda url: payload([first, last], url + "&cursor=opaque-one", numberMatched=4),
            payload([duplicate, boundary], numberMatched=4),
        )
        self.assertEqual(summary["status"], "complete")
        self.assertEqual((summary["requests"], summary["retries"], summary["features"]), (3, 1, 4))
        self.assertTrue(transport.urls[-1].endswith("&cursor=opaque-one"))
        self.assertNotIn(b"opaque-one", manifest.read_bytes())
        result = replay_manifest(manifest)
        self.assertEqual(
            result["counts"],
            {
                "observations_accepted": 2,
                "quarantine": 0,
                "right_boundary": 1,
                "identical_duplicates": 1,
            },
        )
        self.assertEqual(
            [r["measurement"] for r in result["records"]], ["12345678901234567890123456789e-9", "0"]
        )
        self.assertEqual(result["records"][0]["measurement_text"], value)
        self.assertEqual(len(result["records"][0]["sources"]), 2)
        self.assertEqual(result, replay_manifest(manifest))
        export = self.root / "stage"
        export_replay(result, export)
        export_replay(replay_manifest(manifest), export)
        marker = decode_json((export / "processing.json").read_bytes())
        self.assertEqual(
            marker["artifacts"]["observations.ndjson"]["sha256"],
            sha256((export / "observations.ndjson").read_bytes()),
        )

    def test_empty_is_complete_and_distinct_from_failure(self):
        path, report, _ = self.run_batch(payload())
        self.assertEqual(report["status"], "complete")
        self.assertEqual(replay_manifest(path)["records"], [])
        path, report, _ = self.run_batch(b"{broken")
        self.assertEqual((report["status"], report["failure"]), ("partial", "invalid_json"))
        self.assertFalse((path.parent / "complete.json").exists())
        with self.assertRaises(ValueError):
            replay_manifest(path)

    def test_conflicts_source_uuid_reuse_and_row_rejection(self):
        missing = feature(6, 30)
        del missing["properties"]["value"]
        body = payload(
            [
                feature(1, value="2"),
                feature(2, value="3"),
                feature(3, 15),
                feature(3, 16),
                feature(4, 18, value="Ice"),
                feature(5, 29, value=None),
                missing,
                feature(7, 35, unit_of_measure="m³/s"),
                feature(8, 40, time="2024-03-29T00:00:00Z"),
                feature(9, 45, time="bad"),
            ]
        )
        manifest, _, _ = self.run_batch(body)
        result = replay_manifest(manifest)
        self.assertFalse(result["warehouse_eligible"])
        self.assertEqual(len(result["records"]), 2)
        self.assertIn("value", result["records"][0]["present_business_fields"])
        self.assertNotIn("value", result["records"][1]["present_business_fields"])
        self.assertNotEqual(
            result["records"][0]["business_hash"], result["records"][1]["business_hash"]
        )
        self.assertCountEqual(
            [entry["code"] for entry in result["rejections"]],
            [
                "conflicting_business_content",
                "conflicting_business_content",
                "source_uuid_reuse",
                "source_uuid_reuse",
                "invalid_measurement",
                "unexpected_unit",
                "out_of_scope_time",
                "invalid_timestamp",
            ],
        )

    def test_rejects_bad_counts_structure_and_duplicate_json_keys(self):
        for body, code in (
            (payload(numberReturned=2), "invalid_returned_count"),
            (payload(type="Feature"), "unsupported_envelope"),
            (payload([feature()], numberMatched=2), "incomplete_matched_count"),
            (b'{"type":"FeatureCollection","type":"ignored"}', "invalid_json"),
        ):
            with self.subTest(code=code):
                _, report, _ = self.run_batch(body)
                self.assertEqual(report["failure"], code)

    def test_unsafe_redirect_nonretryable_and_429(self):
        for status in (302, 400, 403, 429):
            with self.subTest(status=status):
                _, report, transport = self.run_batch((status, b"response", None, 900))
                self.assertEqual(
                    report["failure"], "rate_limited" if status == 429 else f"http_{status}"
                )
                self.assertEqual(len(transport.urls), 1)

    def test_pagination_rejects_repeated_and_out_of_scope_links(self):
        for suffix in (
            "&cursor=a",
            "&cursor=b&api_key=not-allowed",
            "&cursor=b&statistic_id=00011",
        ):
            with self.subTest(suffix=suffix):
                _, report, _ = self.run_batch(
                    lambda url: payload([feature()], url + "&cursor=a"),
                    lambda url: payload([feature(2)], url.rsplit("&cursor=", 1)[0] + suffix),
                )
                self.assertEqual(
                    (report["status"], report["failure"]), ("partial", "unsafe_continuation")
                )
        _, report, transport = self.run_batch(
            lambda url: payload(
                [feature()], url.replace("api.waterdata.usgs.gov", "example.org") + "&cursor=a"
            )
        )
        self.assertEqual(report["failure"], "unsafe_continuation")
        self.assertEqual(len(transport.urls), 1)

    def test_request_page_and_byte_limits_retain_only_partial_coverage(self):
        for limits, reason in (
            ({"max_pages": 1}, "page_budget_exhausted"),
            ({"attempts": 1}, "execution_budget_exhausted"),
            ({"max_bytes": 1000}, "execution_budget_exhausted"),
        ):
            with self.subTest(limits=limits):

                def first(url):
                    # Exactly exhaust the byte budget for that case, while still returning a full envelope.
                    body = payload([feature()], url + "&cursor=a")
                    cap = limits.get("max_bytes", len(body))
                    return body + b" " * (cap - len(body))

                path, report, _ = self.run_batch(first, **limits)
                self.assertEqual(report["failure"], reason)
                self.assertEqual(path.name, "incomplete.json")

    def test_truncated_bodies_charged_and_retry_wait_bounded(self):
        path, report, _ = self.run_batch((200, b"truncated", "truncated_response", None), payload())
        self.assertEqual(report["downloaded_bytes"], 9 + len(payload()))
        self.assertEqual(report["requests"], 2)
        self.assertTrue(any(f.read_bytes() == b"truncated" for f in path.parent.glob("*.body")))
        _, deferred, _ = self.run_batch((503, b"", None, 120), duration=5)
        self.assertEqual((deferred["failure"], deferred["requests"]), ("execution_deadline", 1))

    def test_immutable_file_conflict_symlink_and_corruption_detection(self):
        path, report, _ = self.run_batch(payload([feature()]))
        page = path.parent / report["pages"][0]["file"]
        put(page, page.read_bytes())
        with self.assertRaises(FileExistsError):
            put(page, b"replacement")
        page.unlink()
        with self.assertRaises(ValueError):
            replay_manifest(path)
        page.write_bytes(b"wrong")
        with self.assertRaises(ValueError):
            replay_manifest(path)
        with self.assertRaises(ValueError):
            acquire_batch(self.root, "../unsafe", BATCH, SERIES, None, page_size=3, max_pages=1)

    def test_archived_page_chain_unchanged(self):
        archive = (
            ROOT
            / "research/source-feasibility/external-runs/usgs-20261202T153408Z-cnf3d46d-review/responses"
        )
        try:
            bodies = [(archive / f"{index:03}.body").read_bytes() for index in (4, 5, 6)]
        except (FileNotFoundError, PermissionError):
            self.skipTest("private archived fixtures are absent or access-restricted")
        next_link = next(
            link["href"] for link in decode_json(bodies[0])["links"] if link["rel"] == "next"
        )
        link = urlsplit(next_link)
        params = dict(parse_qsl(link.query))
        params.pop("cursor")
        params["limit"] = int(params["limit"])
        chain = PageChain(params)
        counts = [len(chain.read(body)[0]) for body in bodies]
        self.assertEqual(counts, [2, 2, 1])
        self.assertIsNone(chain.url)


class TransportTests(unittest.TestCase):
    def test_tls_transport_bounds_reads_and_does_not_follow_redirect(self):
        connection = Mock()
        reply = connection.getresponse.return_value
        reply.__enter__ = Mock(return_value=reply)
        reply.__exit__ = Mock(return_value=None)
        reply.status, reply.length = 302, 4
        reply.getheader.side_effect = lambda name, default=None: {
            "Location": "https://example.org/",
            "Content-Type": "application/json",
        }.get(name, default)
        reply.isclosed.side_effect = [False, True]
        reply.read1.return_value = b"body"
        budget = RequestBudget(1, 100)
        budget.reserve_attempt()
        with patch(
            "water_reliability.transport.http.client.HTTPSConnection", return_value=connection
        ) as factory:
            client = HttpsTransport(1, 1, "synthetic-token")
            result = client(
                PageChain(
                    {
                        "f": "json",
                        "limit": 1,
                        "time_series_id": "s",
                        "datetime": BATCH.window.source_interval,
                    }
                ).url,
                budget,
                20,
                float("inf"),
            )
        self.assertEqual((result.status, budget.downloaded_bytes), (302, 4))
        self.assertEqual(factory.call_count, 1)
        self.assertEqual(
            connection.request.call_args.kwargs["headers"]["X-Api-Key"], "synthetic-token"
        )
        self.assertNotIn("synthetic-token", str(result))

    def test_partial_read_and_credential_echo(self):
        import http.client

        connection = Mock()
        reply = connection.getresponse.return_value
        reply.__enter__ = Mock(return_value=reply)
        reply.__exit__ = Mock(return_value=None)
        reply.status, reply.length = 200, 20
        reply.getheader.side_effect = (
            lambda name, default=None: "application/json" if name == "Content-Type" else default
        )
        reply.isclosed.return_value = False
        reply.read1.side_effect = http.client.IncompleteRead(b"secret-key", 10)
        budget = RequestBudget(1, 100)
        budget.reserve_attempt()
        with patch(
            "water_reliability.transport.http.client.HTTPSConnection", return_value=connection
        ):
            response = HttpsTransport(1, 1, "secret-key")(
                PageChain(
                    {
                        "f": "json",
                        "limit": 1,
                        "time_series_id": "s",
                        "datetime": BATCH.window.source_interval,
                    }
                ).url,
                budget,
                40,
                float("inf"),
            )
        self.assertEqual(
            (response.body, response.error, budget.downloaded_bytes), (b"", "credential_echo", 10)
        )

    def test_retry_after_and_rolling_attempt_limits(self):
        self.assertEqual(retry_after("120", START), 120)
        self.assertEqual(retry_after("Thu, 29 Feb 2024 00:01:00 GMT", START), 60)
        self.assertIsNone(retry_after("invalid", START))
        quota = RollingQuota()
        for hour in range(8):
            for _ in range(40):
                quota.debit(hour * 3600)
        with self.assertRaisesRegex(ValueError, "rolling_attempt_limit"):
            quota.debit(9 * 3600)
        quota.debit(86400)

    def test_cli_retires_legacy_live_dispatch(self):
        for command in ("roster", "pilot"):
            with redirect_stderr(io.StringIO()) as error:
                self.assertEqual(cli.main([command, "--live", "--raw-root", "unused"]), 2)
            self.assertIn("Legacy live dispatch is retired", error.getvalue())
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["validate-config"]), 0)
        self.assertEqual(json.loads(out.getvalue())["configured_series"], 10)


class RosterWorkflowTests(unittest.TestCase):
    def test_real_metadata_distinguishes_delayed_end_from_old_series(self):
        run = "20261203T102830Z-8e49aec50fb6"
        archive = ROOT / f"artifacts/acquisition/{run}.tar.gz"
        if not archive.is_file():
            self.skipTest("private live roster archive is outside Git")
        with tarfile.open(archive) as bundle:
            replies = []
            for number, collection in enumerate(
                ("monitoring-locations", "time-series-metadata"), 1
            ):
                prefix = f"runs/{run}/{collection}"
                journal = json.load(bundle.extractfile(f"{prefix}/request-{number:03}.result.json"))
                payload_bytes = bundle.extractfile(f"{prefix}/{journal['file']}").read()
                self.assertEqual(sha256(payload_bytes), journal["sha256"])
                self.assertEqual(
                    (journal["http_status"], len(payload_bytes)), (200, journal["response_bytes"])
                )
                replies.append(payload_bytes)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            transport = ScriptedTransport(*replies)
            client = BoundedClient(
                transport, RequestBudget(24, 4 * 1024 * 1024), duration=180, request_timeout=25
            )
            report = validate_roster(
                root,
                "archive-replay",
                root,
                parse_timestamp("2026-12-03T09:00:00Z"),
                client,
                90,
            )
        self.assertEqual(report["failure"], "fewer_than_ten_metadata_eligible_stations")
        self.assertEqual((report["requests"], report["downloaded_bytes"]), (2, 27564))
        self.assertEqual(
            report["series_record_counts"],
            {
                "joined": 10,
                "parameter_and_statistic": 10,
                "expected_unit": 10,
                "primary_instantaneous": 10,
            },
        )
        self.assertEqual(report["selection_funnel"]["historical_metadata_eligible"], 9)
        self.assertEqual(report["selection_funnel"]["roster-recent"], 0)
        self.assertEqual(
            report["rejections_by_reason"], {"metadata_ends_before_historical_sample": 1}
        )
        self.assertEqual(len(report["geography"]["valid_location_huc8"]), 10)
        self.assertTrue(all(item["pagination_complete"] for item in report["metadata"]))
        candidates = {candidate["station"]: candidate for candidate in report["candidates"]}
        self.assertEqual(candidates[CONTROL]["coverage"]["seconds_before_recent_start"], 4500)
        self.assertEqual(candidates["USGS-12210500"]["coverage"]["end_utc"], "2005-09-30T06:45:00Z")

    def test_metadata_next_link_stops_and_retains_pagination_diagnostic(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            transport = ScriptedTransport(payload([feature()], "https://example.invalid/opaque"))
            client = BoundedClient(
                transport, RequestBudget(24, 4096), duration=180, request_timeout=25
            )
            report = validate_roster(
                root,
                "unverified-pages",
                root,
                parse_timestamp("2026-12-03T09:00:00Z"),
                client,
                90,
            )
        self.assertEqual(report["failure"], "metadata_page_not_terminal")
        self.assertEqual(report["requests"], 1)
        self.assertFalse(report["metadata"][0]["pagination_complete"])
        self.assertTrue(report["metadata"][0]["has_next"])

    def test_pilot_rejects_unreviewable_roster_before_network(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            invalid = root / "bad.json"
            invalid.write_bytes(encode_json({"status": "incomplete"}))
            transport = Mock(side_effect=AssertionError("live request from invalid roster"))
            client = BoundedClient(
                transport, RequestBudget(12, 1024), duration=120, request_timeout=20
            )
            report = run_pilot(root, "not-ready", root, invalid, client)
            self.assertEqual(
                (report["failure"], report["requests"]), ("pilot_requires_completed_roster", 0)
            )
            transport.assert_not_called()

    def test_bounded_roster_then_pilot(self):
        cutoff = parse_timestamp("2026-12-02T00:00:00Z")
        locations, series = [], []
        for position, location in enumerate(STATIONS_WITH_FERNDALE):
            locations.append(
                {
                    "id": location,
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [-122, 47]},
                    "properties": {
                        "id": location,
                        "monitoring_location_name": "Synthetic",
                        "state_code": "53",
                        "site_type_code": "ST",
                        "hydrologic_unit_code": f"1711{position:04}0101",
                    },
                }
            )
            identifier = f"fixture-{position}"
            series.append(
                {
                    "id": identifier,
                    "type": "Feature",
                    "properties": {
                        "id": identifier,
                        "monitoring_location_id": location,
                        "parameter_code": "00060",
                        "statistic_id": "00011",
                        "unit_of_measure": "ft^3/s",
                        "primary": "Primary",
                        "computation_identifier": "Instantaneous",
                        "computation_period_identifier": "Points",
                        "begin": "2000-01-01T00:00:00Z",
                        "end": "2026-12-01T21:45:00Z",
                    },
                }
            )

        def observations(url, limit=3):
            params = dict(parse_qsl(urlsplit(url).query))
            identifier = params["time_series_id"]
            index = int(identifier.split("-")[-1])
            start = parse_timestamp(params["datetime"].split("/")[0])
            return payload(
                [
                    feature(
                        offset + 1,
                        time=(start + timedelta(minutes=15 * offset)).isoformat(),
                        time_series_id=identifier,
                        monitoring_location_id=STATIONS_WITH_FERNDALE[index],
                    )
                    for offset in range(limit)
                ]
            )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            evidence = root / "roster"
            evidence.mkdir()
            transport = ScriptedTransport(
                payload(locations), payload(series), *([observations] * 20)
            )
            clock = Clock()
            client = BoundedClient(
                transport,
                RequestBudget(24, 4 * 1024 * 1024),
                duration=180,
                request_timeout=20,
                clock=clock.time,
                sleep=clock.sleep,
            )
            report = validate_roster(
                root, "roster-1", evidence, cutoff, client, 90, use_ferndale=True
            )
            self.assertEqual(report["status"], "ready_for_review")
            self.assertEqual((report["requests"], len(report["series"])), (22, 10))
            self.assertTrue(
                all(row["coverage"]["end_before_recent_start"] for row in report["candidates"])
            )
            for request in transport.queries[:2]:
                self.assertIn(b"USGS-12213100", request)
                self.assertNotIn(b"USGS-12210500", request)
            self.assertEqual(report["selection_funnel"]["roster-historical"], 10)
            self.assertEqual(
                report["candidates"][0]["samples"][0]["observed_median_gap_seconds"], 900
            )
            pilot = root / "pilot"
            pilot.mkdir()
            client = BoundedClient(
                ScriptedTransport(*([lambda url: observations(url, 2)] * 2)),
                RequestBudget(12, 1024 * 1024),
                duration=120,
                request_timeout=20,
                clock=clock.time,
                sleep=clock.sleep,
            )
            report = run_pilot(root, "pilot-1", pilot, evidence / "roster-evidence.json", client)
            self.assertEqual((report["status"], report["requests"]), ("ready_for_review", 2))
            self.assertFalse(report["pagination_observed"])
