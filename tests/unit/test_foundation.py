import json
import tempfile
import unittest
from datetime import datetime
from decimal import Decimal, localcontext
from pathlib import Path
from urllib.parse import urlencode

from water_reliability.config import load_settings
from water_reliability.contracts import (
    AcquisitionOutcome,
    BatchManifest,
    MonitoringLocation,
    Observation,
    RequestWindow,
    RetrievedPage,
    TimeSeries,
    canonical_decimal,
    parse_measurement,
    parse_timestamp,
)
from water_reliability.request_guard import ITEMS_ENDPOINT, PaginationChain, RequestBudget

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "config" / "pilot.toml"
FIXTURE = ROOT / "tests" / "fixtures" / "synthetic_discharge.json"
START = parse_timestamp("2024-01-01T00:00:00Z")
END = parse_timestamp("2024-01-01T01:00:00Z")
WINDOW = RequestWindow(START, END)


def feature(**overrides):
    row = json.loads(FIXTURE.read_text(encoding="utf-8"))
    row["properties"].update(overrides)
    return row


def observation(**overrides):
    return Observation.from_feature(feature(**overrides), END)


def url(**overrides):
    params = dict(
        f="json", limit=2, time_series_id="synthetic-series", datetime=WINDOW.source_interval
    )
    params.update(overrides)
    return f"{ITEMS_ENDPOINT}?{urlencode(params)}"


class ConfigurationTests(unittest.TestCase):
    def test_safe_default(self):
        config = load_settings(CONFIG)
        self.assertEqual(config.runtime.environment, "offline")
        self.assertEqual(config.source.series_ids, ())
        self.assertIsNone(config.cloud.project_id)
        self.assertEqual(config.acquisition.overlap_hours, 3)

    def test_invalid_configuration(self):
        baseline = CONFIG.read_text(encoding="utf-8")
        for old, new in (
            ('"offline"', '"cloud"'),
            ('"https://api.waterdata.usgs.gov', '"http://api.waterdata.usgs.gov'),
            ("page_size = 100", "page_size = true"),
            ("max_requests = 40", "max_requests = 41"),
            ("max_retries = 1", "max_retries = 2"),
            ("series_ids = []", 'series_ids = ["s", "s"]'),
            ("connect_timeout_seconds = 5", "unexpected = 5"),
        ):
            with self.subTest(new=new), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "settings.toml"
                self.assertIn(old, baseline)
                path.write_text(baseline.replace(old, new), encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_settings(path)

    def test_explicit_cloud_settings(self):
        config = CONFIG.read_text(encoding="utf-8").replace('"offline"', '"cloud"')
        config = config.replace("series_ids = []", 'series_ids = ["synthetic-series"]')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cloud.toml"
            path.write_text(
                config + 'project_id = "synthetic-project"\nraw_bucket = "synthetic-bucket"\n'
                'warehouse_dataset = "synthetic_dataset"\n',
                encoding="utf-8",
            )
            self.assertEqual(load_settings(path).source.series_ids, ("synthetic-series",))


class TimeAndIdentityTests(unittest.TestCase):
    def test_utc_and_half_open_boundaries(self):
        self.assertEqual(parse_timestamp("2023-12-31T16:00:00-08:00"), START)
        self.assertTrue(WINDOW.contains(START))
        self.assertFalse(WINDOW.contains(END))
        self.assertEqual(WINDOW.source_interval, "2024-01-01T00:00:00Z/2024-01-01T01:00:00Z")
        for invalid in (
            "2024-01-01T00:00:00",
            "2024-01-01T00:00:00.0000001Z",
            "2024-01-01T00:00:00+00:60",
            "2024-01-01T00:00:00-00:00",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                parse_timestamp(invalid)
        with self.assertRaises(ValueError):
            WINDOW.contains(datetime(2024, 1, 1))
        with self.assertRaises(ValueError):
            RequestWindow(END, START)

    def test_preserves_uuid_and_constructs_duplicate_logical_key(self):
        first = observation()
        changed = feature(time="2023-12-31T16:00:00-08:00")
        changed["id"] = "00000000-0000-4000-8000-000000000002"
        second = Observation.from_feature(changed, END)
        self.assertEqual(first.key, second.key)
        self.assertEqual(len({first.key, second.key}), 1)
        self.assertNotEqual(first.source_uuid, second.source_uuid)
        self.assertEqual(first.business_hash, second.business_hash)

    def test_required_identifiers_and_feature_shape(self):
        for value in (None, "", " padded", 123):
            with self.subTest(value=value), self.assertRaises(ValueError):
                observation(time_series_id=value)
        for invalid in ({}, {"type": "FeatureCollection", "features": []}, None):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                Observation.from_feature(invalid, END)
        row = feature()
        row.pop("id")
        with self.assertRaises(ValueError):
            Observation.from_feature(row, END)

    def test_exact_decimal_and_original_text(self):
        self.assertEqual(observation().measurement_text, "0.000")
        self.assertEqual(observation().measurement, Decimal(0))
        self.assertIsNone(observation(value=None).measurement)
        self.assertNotEqual(observation().business_hash, observation(value=None).business_hash)
        with localcontext() as ctx:
            ctx.prec = 2
            a = parse_measurement("12345678901234567890.1234567890")
            b = parse_measurement("12345678901234567890.123456789")
            self.assertEqual(canonical_decimal(a), canonical_decimal(b))
            self.assertEqual(canonical_decimal(a), "12345678901234567890123456789e-9")
        for invalid in ("NaN", "Infinity", "Ice", "", "1_000", 1, True, "1e" + "9" * 100):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                parse_measurement(invalid)

    def test_business_changes_and_refresh_metadata(self):
        base = observation(value="2.000")
        equivalent = Observation.from_feature(
            feature(value="2e0", last_modified="2024-02-01T00:00:00Z"),
            START,
        )
        self.assertNotEqual(base.source_modified_at, equivalent.source_modified_at)
        self.assertEqual(base.business_hash, equivalent.business_hash)
        for change in (
            {"approval_status": "Approved"},
            {"qualifier": "Ice"},
            {"method_category": "synthetic-method"},
            {"value": "3"},
        ):
            with self.subTest(change=change):
                changed = observation(**({"value": "2"} | change))
                self.assertNotEqual(base.business_hash, changed.business_hash)
        row = feature(value="2")
        del row["properties"]["qualifier"]
        self.assertNotEqual(base.business_hash, Observation.from_feature(row, START).business_hash)
        self.assertNotEqual(
            observation(qualifier="A,B").business_hash,
            observation(qualifier="B,A").business_hash,
        )

    def test_metadata_features_key_by_id_and_preserve_zone_less_refresh(self):
        station = {
            "type": "Feature",
            "id": "synthetic-station",
            "properties": {"id": "synthetic-station", "monitoring_location_name": "Synthetic"},
        }
        series = {
            "type": "Feature",
            "id": "synthetic-series",
            "properties": {
                "id": "synthetic-series",
                "monitoring_location_id": station["id"],
                "parameter_code": "00060",
                "last_modified": "2024-01-01T01:00:00",
                "data_gap_interval": "PT1H12M",
            },
        }
        station_record = MonitoringLocation.from_feature(station)
        parsed = TimeSeries.from_feature(series)
        self.assertEqual(parsed.time_series_id, observation().key.time_series_id)
        self.assertEqual(parsed.monitoring_location_id, station_record.monitoring_location_id)
        self.assertEqual(parsed.modified_text, "2024-01-01T01:00:00")
        self.assertEqual(parsed.gap_interval_text, "PT1H12M")
        series["properties"]["id"] = "other"
        with self.assertRaises(ValueError):
            TimeSeries.from_feature(series)


class ManifestTests(unittest.TestCase):
    def batch(self, outcome, *pages):
        return BatchManifest("batch-01", "attempt-01", WINDOW, "synthetic-series", pages, outcome)

    def test_completed_empty_observation_page_is_valid(self):
        page = RetrievedPage(1, "a" * 64, 80, 0, END, False)
        completed = self.batch(AcquisitionOutcome.COMPLETE, page)
        self.assertIs(completed.outcome, AcquisitionOutcome.COMPLETE)

    def test_incomplete_or_unordered_pages_cannot_complete(self):
        first = RetrievedPage(1, "a" * 64, 80, 2, END, True)
        second = RetrievedPage(2, "b" * 64, 80, 1, END, False)
        self.batch(AcquisitionOutcome.COMPLETE, first, second)
        self.batch(AcquisitionOutcome.PARTIAL, first)
        self.batch(AcquisitionOutcome.FAILED)
        for pages in [(), (first,), (second, first), (second,)]:
            with self.subTest(pages=pages), self.assertRaises(ValueError):
                self.batch(AcquisitionOutcome.COMPLETE, *pages)
        with self.assertRaises(ValueError):
            self.batch(AcquisitionOutcome.FAILED, first)
        with self.assertRaises(ValueError):
            RetrievedPage(1, "invalid checksum", 80, 0, END, False)


class GuardTests(unittest.TestCase):
    def test_continuation_accepts_cursor_and_rejects_cycles_or_scope_changes(self):
        chain = PaginationChain(url())
        self.assertEqual(chain.accept_next(url(cursor="opaque")), url(cursor="opaque"))
        for rejected in (
            url(),
            url(cursor="opaque"),
            url(cursor="new", limit=3),
            url(cursor="new", monitoring_location_id="changed"),
        ):
            with self.subTest(rejected=rejected), self.assertRaises(ValueError):
                chain.accept_next(rejected)
        self.assertEqual(chain.accept_next(url(cursor="new")), url(cursor="new"))

    def test_invalid_destination_and_budget_parameters(self):
        for invalid in (
            url().replace("https://", "http://"),
            url().replace("api.waterdata.usgs.gov", "api.waterdata.usgs.gov.example"),
            url().replace("api.waterdata.usgs.gov", "user@api.waterdata.usgs.gov"),
            url().replace("api.waterdata.usgs.gov", "api.waterdata.usgs.gov:443"),
            url() + "#next",
            url() + "&api_key=synthetic",
            url() + "&limit=2",
            url(limit=1001),
            url(datetime="2024-01-01T00:00:00Z"),
            url(time_series_id=""),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                PaginationChain(invalid)

    def test_attempts_include_retries_and_partial_body_bytes(self):
        budget = RequestBudget(max_requests=2, max_bytes=8)
        budget.reserve_attempt()
        budget.account_chunk(3)
        budget.reserve_attempt()
        with self.assertRaises(ValueError):
            budget.account_chunk(6)
        budget.account_chunk(5)
        self.assertEqual(budget.bytes_remaining, 0)
        with self.assertRaises(ValueError):
            budget.reserve_attempt()
        budget = RequestBudget(max_requests=1, max_bytes=8)
        budget.reserve_attempt()
        with self.assertRaises(ValueError):
            budget.reserve_attempt()
