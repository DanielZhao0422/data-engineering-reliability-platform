"""Offline verification. All response bodies here are synthetic."""

from contextlib import redirect_stdout
from copy import deepcopy
from datetime import UTC
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import inspect_usgs as probe


def feature(identifier="synthetic-1", **properties):
    return {"id": identifier, "properties": {
        "time_series_id": "synthetic-series", "time": "2024-12-01T00:00:00Z",
        "last_modified": "2024-12-02T00:00:00Z", "value": "1.25",
        "approval_status": "Approved", **properties,
    }}


class SyntheticResponse(BytesIO):
    def __init__(self, body, status=200, headers=None):
        super().__init__(body)
        self.code = status
        self.headers = headers or {}


class InspectionTests(unittest.TestCase):
    url = probe.BASE + "continuous/items?f=json&limit=2&monitoring_location_id=USGS-12113000"

    def test_destination_and_continuation(self):
        self.assertEqual(probe.validate_continuation(self.url, self.url + "&offset=2")["offset"], "2")
        self.assertEqual(probe.validate_continuation(self.url, self.url + "&cursor=next")["cursor"], "next")
        for invalid in (
            self.url.replace("https:", "http:"),
            self.url.replace("api.waterdata.usgs.gov", "api.waterdata.usgs.gov.example"),
            self.url.replace("continuous/items", "daily/items"),
            self.url.replace("USGS-12113000", "USGS-12134500"),
            self.url.replace("limit=2", "limit=30"),
            self.url + "&offset=0",
            self.url + "&limit=2",
            self.url + "&api_key=placeholder",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                probe.validate_continuation(self.url, invalid)
        with self.assertRaises(ValueError):
            probe.validate_destination(self.url.replace("limit=2", "limit=1001"))
        with self.assertRaises(ValueError):
            probe.validate_continuation(self.url + "&offset=4", self.url + "&offset=2")
        self.assertIsNone(probe.NoRedirect().redirect_request(None, None, 302, "", {}, self.url))

    def test_response_parsing_and_digest(self):
        body = json.dumps({"type": "FeatureCollection", "features": [feature()]}).encode()
        for invalid in (b"{", b"{}", b'{"type":"FeatureCollection","features":[42]}'):
            with self.assertRaises(ValueError):
                probe.parse_feature_collection(invalid)
        inspector = probe.Inspection()
        inspector.opener = Mock()
        inspector.opener.open.return_value = SyntheticResponse(body)
        with patch.object(probe, "sleep"), redirect_stdout(StringIO()) as output:
            result = inspector.request("synthetic", self.url)
        evidence = json.loads(output.getvalue())
        self.assertEqual(result["features"][0]["properties"]["value"], "1.25")
        self.assertEqual((evidence["http_status"], evidence["records"]), (200, 1))
        self.assertEqual((evidence["response_bytes"], evidence["sha256"]), (len(body), sha256(body).hexdigest()))

    def test_request_and_byte_budgets(self):
        self.assertEqual(probe.MAX_REQUESTS, 50)
        self.assertEqual(probe.TOTAL_CAP, 25 * 1024 * 1024)
        inspector = probe.Inspection()
        inspector.opener = Mock()
        inspector.opener.open.side_effect = lambda *a, **kw: SyntheticResponse(b"{}")
        with patch.object(probe, "sleep"), redirect_stdout(StringIO()) as output:
            for _ in range(51):
                inspector.request("synthetic", self.url)
        self.assertEqual(inspector.opener.open.call_count, 50)
        self.assertEqual(len(output.getvalue().splitlines()), 50)

        inspector = probe.Inspection()
        inspector.downloaded = probe.TOTAL_CAP - 3
        inspector.opener = Mock()
        inspector.opener.open.return_value = SyntheticResponse(b"0123456789")
        with patch.object(probe, "sleep"), redirect_stdout(StringIO()) as output:
            self.assertEqual(inspector.request("synthetic", self.url), {})
            self.assertEqual(inspector.request("blocked-by-budget", self.url), {})
        self.assertEqual(inspector.downloaded, probe.TOTAL_CAP)
        self.assertEqual(json.loads(output.getvalue())["response_bytes"], 3)
        self.assertEqual(inspector.opener.open.call_count, 1)

    def test_rate_limit_stops_probe(self):
        inspector = probe.Inspection()
        inspector.opener = Mock()
        inspector.opener.open.return_value = SyntheticResponse(b"{}", status=429, headers={"Retry-After": "60"})
        with patch.object(probe, "sleep"), redirect_stdout(StringIO()) as output:
            inspector.request("rate-limited", self.url)
            inspector.request("suppressed", self.url)
        self.assertEqual(inspector.opener.open.call_count, 1)
        self.assertEqual(json.loads(output.getvalue())["headers"]["Retry-After"], "60")

    def test_timestamps_and_candidate_identity(self):
        row = feature(time="2024-11-30T16:00:00.000000-08:00")
        self.assertEqual(probe.observation_key(row), ("USGS", "synthetic-series", "2024-12-01T00:00:00Z"))
        self.assertEqual(probe.parse_timestamp("2024-12-01T00:00:00.123456Z").tzinfo, UTC)
        for invalid in ("2024-12-01", "2024-12-01T00:00:00", "2024-12-01T00:00:00.1234567Z"):
            with self.assertRaises(ValueError):
                probe.parse_timestamp(invalid)
        self.assertIsNone(probe.observation_key(feature(time=None)))
        result = probe.profile([row, feature("synthetic-2"), feature("synthetic-2")])
        self.assertEqual(result["unique_candidate_keys"], 1)
        self.assertEqual(result["duplicate_candidate_keys"], 2)
        self.assertEqual(result["duplicate_feature_ids"], 1)

    def test_decimal_hashes_and_missing_values(self):
        row = feature(value="1.234567890123456789012345678901")
        equivalent = feature(value=row["properties"]["value"] + "00")
        rounded = feature(value="1.234567890123456789012345678902")
        self.assertEqual(probe.business_hash(row), probe.business_hash(equivalent))
        self.assertNotEqual(probe.business_hash(row), probe.business_hash(rounded))
        absent = feature()
        del absent["properties"]["value"]
        rows = [feature(value=value) for value in ("-0", None, "", "Ice", "NaN", 0)]
        result = probe.profile(rows + [absent])
        self.assertEqual(result["value_kinds"], dict.fromkeys(
            ("zero", "null", "empty_string", "non_numeric", "non_finite", "non_string"), 1))
        self.assertEqual(result["absent"]["value"], 1)
        self.assertNotEqual(probe.business_hash(absent), probe.business_hash(feature(value=None)))

    def test_read_comparison(self):
        original = [feature(), feature("synthetic-2", time="2024-12-01T00:15:00Z")]
        refreshed = deepcopy(original[::-1])
        refreshed[0]["properties"]["last_modified"] = "2024-12-03T00:00:00Z"
        result = probe.compare_reads(original, refreshed)
        self.assertTrue(result["business_rows_match"])
        self.assertFalse(result["rows_with_refresh_match"])
        self.assertFalse(result["identity_order_matches"])
        changed = deepcopy(original)
        changed[0]["properties"]["approval_status"] = "Provisional"
        changed.append(changed[1])
        result = probe.compare_reads(original, changed)
        self.assertEqual((result["first_only_business_rows"], result["second_only_business_rows"]), (1, 2))

    def test_recorded_evidence_integrity(self):
        folder = Path(__file__).parent
        history = (folder / "request-log.jsonl").read_bytes()
        self.assertEqual(sha256(history).hexdigest(),
                         "2967e1e22e94854ebec0947e61707f06a03a59cec90eb8c50449522ac45cfee6")
        rows = (folder / "live-validation-request-log.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(rows), 1)
        row = json.loads(rows[0])
        self.assertEqual(row["probe"], "event-time-control")
        self.assertEqual(row["endpoint"], probe.BASE + "continuous/items")
        probe.parse_timestamp(row["started_utc"])
        self.assertTrue(row["query"].keys() <= probe.QUERY_FIELDS)
        self.assertIsNone(row["http_status"])
        self.assertIsNone(row["records"])
        self.assertIsNone(row["sha256"])
        self.assertEqual(row["response_bytes"], 0)
        self.assertIn("WinError 10013", row["issue"])


if __name__ == "__main__":
    unittest.main()
