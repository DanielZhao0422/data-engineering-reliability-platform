"""Offline harness tests. Every HTTP response is synthetic."""

from contextlib import redirect_stdout
from datetime import timedelta
from hashlib import sha256
from http.client import IncompleteRead
from io import BytesIO, StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qsl, urlencode, urlsplit

import run_live_validation as run


SERIES = "synthetic-series"


def feature(index, **changes):
    time = run.parse_timestamp(run.EVENT.split("/")[0]) + timedelta(minutes=index * 15)
    return {
        "type": "Feature", "id": f"00000000-0000-4000-8000-{index:012d}",
        "properties": {
            "time_series_id": SERIES, "monitoring_location_id": run.LOCATION,
            "parameter_code": run.PARAMETER, "time": run.stamp(time),
            "last_modified": "2025-01-01T12:00:00.123456Z", "value": "101.12",
            "unit_of_measure": "ft3/s", "approval_status": "Approved",
            "qualifier": None, **changes,
        },
    }


def envelope(rows, **fields):
    return {"type": "FeatureCollection", "features": rows, **fields}


class Response(BytesIO):
    def __init__(self, body, status=200, headers=None):
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        super().__init__(body)
        self.status = status
        self.headers = {"Content-Length": str(len(body)), **(headers or {})}

    def getheader(self, name):
        return self.headers.get(name)


class FakeNetwork:
    def __init__(self, respond):
        self.respond = respond
        self.calls = []

    def __call__(self, host, timeout):
        assert host == "api.waterdata.usgs.gov"
        assert timeout == run.CONNECT_TIMEOUT
        connection = Mock()

        def request(method, target, headers):
            assert method == "GET"
            assert not {"Authorization", "X-Api-Key"} & headers.keys()
            self.calls.append(target)
            connection.getresponse.side_effect = lambda: self.respond(target)

        connection.request.side_effect = request
        return connection


class HarnessTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def evidence_files(self):
        directory, = self.root.iterdir()
        summary = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
        log = [json.loads(line) for line in (directory / "requests.jsonl").read_text(encoding="utf-8").splitlines()]
        return directory, summary, log

    def test_complete_workflow(self):
        rows = [feature(i) for i in range(5)]

        def respond(target):
            parsed = urlsplit(target)
            collection = parsed.path.split("/")[-2]
            query = dict(parse_qsl(parsed.query))
            if collection == "monitoring-locations":
                return Response(envelope([{"id": run.LOCATION, "properties": {}}]))
            if collection == "time-series-metadata":
                return Response(envelope([{"id": SERIES, "properties": {
                    "unit_of_measure": "ft3/s", "monitoring_location_id": run.LOCATION,
                    "parameter_code": run.PARAMETER, "data_gap_interval": "PT1H",
                }}]))
            if collection == "time-series-revisions":
                return Response(envelope([]))
            if collection == "latest-continuous":
                return Response(envelope([rows[-1]]))
            limit, offset = int(query["limit"]), int(query.get("offset", 0))
            filtered = rows
            if "last_modified" in query:
                filtered, _ = run.scoped_rows(rows, {}, query["last_modified"], field="last_modified")
            page = filtered[offset:offset + limit]
            links = []
            if offset + limit < len(filtered):
                following = urlencode({**query, "offset": offset + limit})
                links.append({"rel": "next", "href": f"https://api.waterdata.usgs.gov{parsed.path}?{following}"})
            return Response(envelope(page, links=links, numberMatched=len(filtered), numberReturned=len(page)))

        network = FakeNetwork(respond)
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(run.execute(self.root, network, Mock()), 0)
        directory, summary, log = self.evidence_files()
        expected = urlsplit(run.item_url("continuous", run.CONTROL, 10))
        self.assertEqual(network.calls[0], expected.path + "?" + expected.query)
        self.assertEqual(summary["status"], "completed")
        self.assertIn(str(directory), output.getvalue())
        tests = summary["tests"]
        self.assertEqual(set(tests), set("ABCDEFGH"))
        self.assertEqual(tests["A"]["selected_series"], SERIES)
        self.assertTrue(tests["B"]["probes"]["lower-bound"]["seed_key_returned"])
        self.assertTrue(tests["B"]["probes"]["upper-bound"]["seed_key_returned"])
        self.assertFalse(tests["B"]["probes"]["excludes-seed"]["seed_key_returned"])
        self.assertNotIn("datetime", tests["B"]["probes"]["series-without-event"]["query"])
        self.assertEqual(tests["C"]["pages"], 3)
        self.assertTrue(tests["C"]["comparison"]["business_rows_match"])
        self.assertTrue(all(not values for values in tests["C"]["identity_differences"].values()))
        self.assertTrue(tests["D"]["rows_with_refresh_match"])
        self.assertEqual(tests["E"]["join_counts"]["unit_of_measure_match"], 5)
        self.assertEqual(tests["F"]["notices"], [])
        self.assertEqual(tests["G"]["profile"]["unique_candidate_keys"], 5)
        self.assertEqual(tests["G"]["profile"]["timestamp_fraction_digits"]["last_modified"], {"6": 5})
        self.assertEqual(tests["H"]["reference_intervals_seconds"], {"900.0": 4})
        finished = [entry for entry in log if entry["event"] == "finished"]
        self.assertEqual(summary["attempts"], len(network.calls))
        self.assertEqual(len(finished) * 2, len(log))
        self.assertTrue(any(entry.get("continuation", {}).get("offset") == "2" for entry in finished))
        self.assertEqual(sum(entry["response_bytes"] for entry in finished), summary["response_bytes"])
        for entry in finished:
            body = (directory / entry["body_file"]).read_bytes()
            self.assertEqual(len(body), entry["response_bytes"])
            self.assertEqual(sha256(body).hexdigest(), entry["sha256"])

    def test_retries_consume_request_and_body_budget(self):
        evidence = run.Evidence(self.root)
        network = FakeNetwork(lambda _: Response(b"busy", 503, {"Retry-After": "2"}))
        pause = Mock()
        client = run.Client(evidence, network, pause)
        with patch.object(run, "MAX_REQUESTS", 2):
            self.assertIsNone(client.fetch("busy", "continuous", run.CONTROL, 10))
            self.assertIsNone(client.fetch("over-budget", "continuous", run.CONTROL, 10))
        self.assertEqual(len(network.calls), 2)
        self.assertEqual(client.bytes, 8)
        self.assertEqual([entry["retry"] for entry in client.finished], [0, 1])
        pause.assert_called_once_with(2)

    def test_full_budget_values_and_truncated_body(self):
        evidence = run.Evidence(self.root)
        self.assertEqual(evidence.summary["limits"]["requests"], 50)
        self.assertEqual(evidence.summary["limits"]["aggregate_body_bytes"], 25 * 1024 * 1024)
        network = FakeNetwork(lambda _: Response(b"x" * 16))
        client = run.Client(evidence, network, Mock())
        client.bytes = run.TOTAL_CAP - 7
        self.assertIsNone(client.fetch("truncated", "continuous", run.CONTROL, 10))
        self.assertIsNone(client.fetch("over-budget", "continuous", run.CONTROL, 10))
        self.assertEqual(client.bytes, run.TOTAL_CAP)
        self.assertEqual(len(network.calls), 1)
        entry, = client.finished
        self.assertEqual(entry["response_bytes"], 7)
        self.assertFalse(entry["body_complete"])
        self.assertEqual((evidence.directory / entry["body_file"]).read_bytes(), b"x" * 7)

    def test_redirect_rate_limit_and_invalid_json(self):
        for status, body, headers in (
            (302, b"moved", {"Location": "https://invalid.example/"}),
            (429, b"slow down", {"Retry-After": "7200"}),
            (503, b"unavailable", {"Retry-After": "7200"}),
            (200, b'{"features":', {}),
        ):
            with self.subTest(status=status):
                network = FakeNetwork(lambda _: Response(body, status, headers))
                with redirect_stdout(StringIO()):
                    self.assertEqual(run.execute(self.root, network, Mock()), 2)
                self.assertEqual(len(network.calls), 1)
        self.assertEqual(len(list(self.root.iterdir())), 4)
        for directory in self.root.iterdir():
            summary = json.loads((directory / "summary.json").read_text())
            self.assertEqual(summary["status"], "partial")
            self.assertEqual(summary["attempts"], 1)
            self.assertEqual(summary["http_responses"], 1)

    def test_untrusted_continuation_is_not_followed(self):
        rows = [feature(0), feature(1)]
        body = envelope(rows, links=[{"rel": "next", "href": "https://invalid.example/"}])
        evidence = run.Evidence(self.root)
        network = FakeNetwork(lambda _: Response(body))
        client = run.Client(evidence, network, Mock())
        paged = run.paginate(client, run.CONTROL, rows + [feature(2)])
        self.assertFalse(paged["complete"])
        self.assertEqual(len(network.calls), 1)
        self.assertTrue(client.finished[0]["continuation"]["rejected"])
        with self.assertRaises(ValueError):
            client.request("bad-destination", "https://invalid.example/")
        self.assertEqual(len(network.calls), 1)

    def test_interrupted_run_retains_partial_body_and_noncomplete_summary(self):
        class InterruptedResponse(Response):
            def read1(self, size):
                if self.tell():
                    raise KeyboardInterrupt
                return self.read(3)

        network = FakeNetwork(lambda _: InterruptedResponse(b"abcdefghijkl"))
        with redirect_stdout(StringIO()):
            self.assertEqual(run.execute(self.root, network, Mock()), 130)
        directory, summary, log = self.evidence_files()
        self.assertEqual(summary["status"], "interrupted")
        self.assertEqual([entry["event"] for entry in log], ["started", "finished"])
        self.assertEqual(log[-1]["error"], "Interrupted")
        self.assertFalse(log[-1]["body_complete"])
        self.assertEqual((directory / log[-1]["body_file"]).read_bytes(), b"abc")

    def test_incomplete_read_counts_partial_bytes_and_retries(self):
        class TruncatedResponse(Response):
            def read1(self, size):
                raise IncompleteRead(b"abc", 7)

        evidence = run.Evidence(self.root)
        network = FakeNetwork(lambda _: TruncatedResponse(b"abcdefghij"))
        client = run.Client(evidence, network, Mock())
        self.assertIsNone(client.fetch("incomplete", "continuous", run.CONTROL, 10))
        self.assertEqual(client.bytes, 6)
        self.assertEqual([entry["error"] for entry in client.finished], ["IncompleteRead"] * 2)
        self.assertTrue(all(entry["sha256"] == sha256(b"abc").hexdigest() for entry in client.finished))

    def test_metadata_reports_ambiguity_and_mismatch(self):
        station = {"id": run.LOCATION, "properties": {}}
        series = {"id": SERIES, "properties": {"unit_of_measure": "m3/s"}}
        rows = [feature(0), feature(1, time_series_id="missing")]
        evidence = run.inspect_metadata(rows, [station, station], [series])
        counts = evidence["join_counts"]
        self.assertEqual(counts["location_multiple"], 2)
        self.assertEqual(counts["series_missing"], 1)
        self.assertEqual(counts["unit_of_measure_mismatch"], 1)
        self.assertEqual(evidence["duplicate_location_ids"], [run.LOCATION])


if __name__ == "__main__":
    unittest.main()
