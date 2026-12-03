"""Collect bounded, anonymous USGS evidence for offline review."""

import argparse
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from hashlib import sha256
from http.client import HTTPException, HTTPSConnection, IncompleteRead
import json
from pathlib import Path
from tempfile import mkdtemp
from time import monotonic, sleep
from urllib.parse import urlencode
from uuid import UUID

from inspect_usgs import (
    BASE, HEADERS, MAX_REQUESTS, PAGE_CAP, TOTAL_CAP, compare_reads, feature_id,
    observation_key, parse_feature_collection, parse_timestamp, profile, stamp,
    validate_continuation, validate_destination,
)


LOCATION = "USGS-12113000"
PARAMETER = "00060"
EVENT = "2024-12-01T00:00:00Z/2024-12-01T01:00:00Z"
CONTROL = {"monitoring_location_id": LOCATION, "parameter_code": PARAMETER, "datetime": EVENT}
CONNECT_TIMEOUT = 5
RESPONSE_TIMEOUT = 10
MAX_PAGES = 12
TRANSIENT_HTTP = {408, 500, 502, 503, 504}


def now():
    return stamp(datetime.now(UTC))


def item_url(collection, filters, limit):
    return BASE + collection + "/items?" + urlencode({"f": "json", "limit": limit, **filters})


def retry_delay(header):
    if not header:
        return 1
    try:
        return max(1, int(header))
    except ValueError:
        try:
            return max(1, (parsedate_to_datetime(header) - datetime.now(UTC)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return None


class Evidence:
    def __init__(self, root):
        root.mkdir(parents=True, exist_ok=True)
        self.directory = Path(mkdtemp(prefix="usgs-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-"),
                                      dir=root))
        self.responses = self.directory / "responses"
        self.responses.mkdir()
        self.log = self.directory / "requests.jsonl"
        self.log.touch()
        self.summary = {
            "schema_version": 1, "status": "running", "started_utc": now(),
            "tests": {}, "limits": {
                "requests": MAX_REQUESTS, "aggregate_body_bytes": TOTAL_CAP,
                "requested_page_size": 30, "body_bytes_per_response": PAGE_CAP,
                "connection_timeout_seconds": CONNECT_TIMEOUT,
                "response_timeout_seconds": RESPONSE_TIMEOUT, "retries_per_probe": 1,
            },
        }
        self.write()

    def write(self):
        temporary = self.directory / "summary.tmp"
        temporary.write_text(json.dumps(self.summary, indent=2) + "\n", encoding="utf-8")
        temporary.replace(self.directory / "summary.json")

    def append(self, record):
        with self.log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record) + "\n")

    def record(self, test, status, **details):
        self.summary["tests"][test] = {"status": status, **details}
        self.write()


class Client:
    def __init__(self, evidence, connection_factory=HTTPSConnection, pause=sleep):
        self.evidence = evidence
        self.connection_factory = connection_factory
        self.pause = pause
        self.attempts = 0
        self.bytes = 0
        self.finished = []
        self.stop_reason = None

    def fetch(self, label, collection, filters, limit=24):
        return self.request(label, item_url(collection, filters, limit))

    def request(self, label, url):
        parsed, query = validate_destination(url)
        for retry in range(2):
            if self.stop_reason:
                return None
            if self.attempts >= MAX_REQUESTS or self.bytes >= TOTAL_CAP:
                self.stop_reason = "request_or_byte_budget_reached"
                return None
            if self.attempts and retry == 0:
                self.pause(1)
            safe_query = {**query}
            if "cursor" in safe_query:
                safe_query["cursor"] = "<redacted>"
            self.attempts += 1
            record = {
                "attempt": self.attempts, "probe": label, "retry": retry,
                "endpoint": f"https://{parsed.netloc}{parsed.path}", "query": safe_query,
                "started_utc": now(),
            }
            self.evidence.append({"event": "started", **record})
            payload, retryable = self.receive(parsed, record)
            if payload is not None:
                return payload
            if self.stop_reason or not retryable or retry:
                return None
            delay = retry_delay(record["headers"].get("Retry-After"))
            if delay is None or delay > RESPONSE_TIMEOUT:
                self.stop_reason = "retry_after_exceeds_run_wait"
                return None
            self.pause(delay)
        return None

    def receive(self, parsed, record):
        path = self.evidence.responses / f"{record['attempt']:03}.body"
        record.update(http_status=None, headers={}, response_bytes=0, records=None,
                      sha256=None, body_file=None, body_complete=False, error=None)
        start = monotonic()
        connection = None
        payload = None
        retryable = False
        digest = sha256()
        stage = "connect"
        try:
            connection = self.connection_factory(parsed.hostname, timeout=CONNECT_TIMEOUT)
            connection.connect()
            connection.sock.settimeout(RESPONSE_TIMEOUT)
            deadline = monotonic() + RESPONSE_TIMEOUT
            stage = "http_headers"
            connection.request("GET", parsed.path + "?" + parsed.query, headers={
                "Accept": "application/geo+json, application/json", "Accept-Encoding": "identity",
                "User-Agent": "water-source-feasibility/1.2",
            })
            response = connection.getresponse()
            record["http_status"] = response.status
            record["headers"] = {key: value for key in HEADERS
                                 if (value := response.getheader(key)) is not None}
            if response.status == 429 or record["headers"].get("X-RateLimit-Remaining", "").strip() == "0":
                self.stop_reason = "rate_limit"
            if 300 <= response.status < 400 and response.getheader("Location"):
                record["redirect_offered"] = True
            length = response.getheader("Content-Length")
            declared = int(length) if length is not None and length.isascii() and length.isdecimal() else None
            allowed = min(PAGE_CAP, TOTAL_CAP - self.bytes)
            stage = "response_body"
            with path.open("xb") as stream:
                record["body_file"] = path.relative_to(self.evidence.directory).as_posix()
                while record["response_bytes"] < allowed:
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Response deadline reached")
                    # HTTPConnection detaches its socket on Connection: close.
                    # read1 still has the initial socket timeout in that case.
                    if connection.sock is not None:
                        connection.sock.settimeout(remaining)
                    size = min(8192, allowed - record["response_bytes"])
                    try:
                        chunk = response.read1(size)
                    except IncompleteRead as error:
                        self.save_chunk(stream, record, digest, error.partial)
                        raise
                    if not chunk:
                        break
                    self.save_chunk(stream, record, digest, chunk)
            size = record["response_bytes"]
            record["body_complete"] = (size == declared if declared is not None else size < allowed)
            if not record["body_complete"]:
                record["error"] = "Body reached a byte limit or was shorter than Content-Length"
                retryable = size < allowed and (response.status == 200 or response.status in TRANSIENT_HTTP)
            elif response.status != 200:
                record["error"] = f"HTTP {response.status}"
                retryable = response.status in TRANSIENT_HTTP
            elif record["headers"].get("Content-Encoding", "identity").lower() != "identity":
                record["error"] = "Unexpected response content encoding"
            else:
                stage = "response_json"
                payload = parse_feature_collection(path.read_bytes())
                record["records"] = len(payload["features"])
                record["server_counts"] = {key: payload.get(key)
                                           for key in ("numberMatched", "numberReturned", "timeStamp")}
                continuation = next_link(payload)
                record["next_link_present"] = bool(continuation)
                if continuation:
                    try:
                        following = validate_continuation(
                            f"https://{parsed.netloc}{parsed.path}?{parsed.query}", continuation)
                        record["continuation"] = {"offset": following.get("offset"),
                                                  "cursor_present": "cursor" in following}
                    except ValueError:
                        record["continuation"] = {"rejected": True}
                if record["records"] > int(record["query"]["limit"]):
                    record["error"] = "Returned feature count exceeded requested page size"
                    payload = None
        except (TimeoutError, ConnectionResetError, IncompleteRead) as error:
            record["error"] = type(error).__name__
            retryable = record["http_status"] is None or record["http_status"] == 200 or record["http_status"] in TRANSIENT_HTTP
        except (OSError, HTTPException, ValueError) as error:
            payload = None
            record["error"] = type(error).__name__
            code = getattr(error, "winerror", None) or getattr(error, "errno", None)
            if code is not None:
                record["error"] += f" ({code})"
            if isinstance(error, json.JSONDecodeError):
                record["json_error"] = {"line": error.lineno, "column": error.colno}
        except KeyboardInterrupt:
            record["error"] = "Interrupted"
            raise
        finally:
            if connection is not None:
                connection.close()
            if record["body_file"] is not None:
                record["sha256"] = digest.hexdigest()
            if record["error"] is not None:
                record["error_stage"] = stage
            record["duration_seconds"] = round(monotonic() - start, 6)
            record["finished_utc"] = now()
            self.finished.append(record)
            self.evidence.append({"event": "finished", **record})
        return payload, retryable

    def save_chunk(self, stream, record, digest, chunk):
        self.bytes += len(chunk)
        record["response_bytes"] += len(chunk)
        stream.write(chunk)
        stream.flush()
        digest.update(chunk)


def next_link(payload):
    links = payload.get("links", [])
    if not isinstance(links, list) or any(not isinstance(link, dict) for link in links):
        raise ValueError("Invalid GeoJSON links")
    candidates = [link.get("href") for link in links if link.get("rel") == "next"]
    if not candidates:
        return None
    if len(candidates) != 1 or not isinstance(candidates[0], str) or not candidates[0]:
        raise ValueError("Invalid GeoJSON continuation")
    return candidates[0]


def complete_page(payload):
    rows = payload["features"]
    matched = payload.get("numberMatched")
    returned = payload.get("numberReturned")
    return (not next_link(payload)
            and (type(matched) is not int or matched == len(rows))
            and (type(returned) is not int or returned == len(rows)))


def scoped_rows(rows, filters, window, field="time"):
    low, high = (parse_timestamp(value) for value in window.split("/"))
    valid, invalid = [], []
    for row in rows:
        properties = row["properties"]
        try:
            point = parse_timestamp(properties.get(field))
        except ValueError:
            invalid.append(feature_id(row))
            continue
        if low <= point <= high and all(properties.get(k) == v for k, v in filters.items()):
            valid.append(row)
        else:
            invalid.append(feature_id(row))
    return valid, invalid


def modification_probes(rows, selectors, event):
    for row in rows:
        key = observation_key(row)
        try:
            point = parse_timestamp(row["properties"].get("last_modified"))
        except ValueError:
            continue
        if key is not None:
            break
    else:
        return None, []
    low, high = point - timedelta(seconds=1), point + timedelta(seconds=1)
    after = point + timedelta(microseconds=1)
    event_filters = {**selectors, "datetime": event}
    return {"key": key, "feature_id": feature_id(row), "last_modified": stamp(point)}, [
        (label, {**filters, "last_modified": f"{stamp(start)}/{stamp(end)}"})
        for label, filters, start, end in (
            ("center-with-event", event_filters, low, high),
            ("lower-bound", event_filters, point, high),
            ("upper-bound", event_filters, low, point),
            ("excludes-seed", event_filters, after, high),
            ("series-without-event", selectors, low, high),
        )
    ]


def identities(rows):
    by_key, by_id = defaultdict(set), defaultdict(set)
    all_ids, all_keys = set(), set()
    invalid_uuid = 0
    for row in rows:
        key, identifier = observation_key(row), feature_id(row)
        if key is not None:
            all_keys.add(key)
        if identifier is not None:
            all_ids.add(identifier)
            try:
                UUID(identifier)
            except ValueError:
                invalid_uuid += 1
        if key is not None and identifier is not None:
            by_key[key].add(identifier)
            by_id[identifier].add(key)
    return {
        "feature_ids": sorted(all_ids), "logical_keys": sorted(all_keys),
        "keys_with_multiple_ids": [{"key": key, "ids": sorted(ids)}
                                   for key, ids in sorted(by_key.items()) if len(ids) > 1],
        "ids_with_multiple_keys": [{"id": identifier, "keys": sorted(keys)}
                                   for identifier, keys in sorted(by_id.items()) if len(keys) > 1],
        "non_uuid_ids": invalid_uuid,
    }


def compare_identity_sets(reference, observed):
    return {
        "missing_feature_ids": sorted(set(reference["feature_ids"]) - set(observed["feature_ids"])),
        "additional_feature_ids": sorted(set(observed["feature_ids"]) - set(reference["feature_ids"])),
        "missing_logical_keys": sorted(set(reference["logical_keys"]) - set(observed["logical_keys"])),
        "additional_logical_keys": sorted(set(observed["logical_keys"]) - set(reference["logical_keys"])),
    }


def inspect_metadata(observations, location_rows, series_rows):
    locations, series = defaultdict(list), defaultdict(list)
    for row in location_rows:
        locations[feature_id(row)].append(row["properties"])
    for row in series_rows:
        series[feature_id(row)].append(row["properties"])
    counts = Counter()
    for row in observations:
        p = row["properties"]
        location_matches = locations.get(p.get("monitoring_location_id")) if isinstance(
            p.get("monitoring_location_id"), str) else None
        series_matches = series.get(p.get("time_series_id")) if isinstance(p.get("time_series_id"), str) else None
        for name, matches in (("location", location_matches), ("series", series_matches)):
            counts[f"{name}_{'missing' if not matches else 'unique' if len(matches) == 1 else 'multiple'}"] += 1
        if series_matches and len(series_matches) == 1:
            for field in ("monitoring_location_id", "parameter_code", "unit_of_measure"):
                left, right = p.get(field), series_matches[0].get(field)
                result = "unknown" if left is None or right is None else "match" if left == right else "mismatch"
                counts[f"{field}_{result}"] += 1
    return {
        "observations": len(observations), "join_counts": dict(counts),
        "duplicate_location_ids": sorted(key for key, items in locations.items() if key and len(items) > 1),
        "duplicate_series_ids": sorted(key for key, items in series.items() if key and len(items) > 1),
        "missing_location_ids": len(locations.get(None, [])),
        "missing_series_ids": len(series.get(None, [])),
        "series_metadata": [
            {"id": feature_id(row), **{field: row["properties"].get(field) for field in (
                "begin", "end", "primary", "data_gap_interval", "unit_of_measure",
                "parameter_code", "monitoring_location_id", "web_description", "sublocation_identifier",
            )}} for row in series_rows
        ],
    }


def paginate(client, selectors, control):
    page_size = 1 if len(control) == 2 else 2
    url = item_url("continuous", selectors, page_size)
    records, visited, counts = [], set(), []
    for _ in range(MAX_PAGES):
        visited.add(url)
        payload = client.request("pagination", url)
        if payload is None:
            return {"complete": False, "pages": len(counts), "counts": counts, "issue": "Page unavailable"}
        page = payload["features"]
        records.extend(page)
        counts.append({"count": len(page), "matched": payload.get("numberMatched"),
                       "returned": payload.get("numberReturned")})
        continuation = next_link(payload)
        if not continuation:
            claimed = [page["matched"] for page in counts if type(page["matched"]) is int]
            complete = (all(total == len(records) for total in claimed)
                        and all(type(page["returned"]) is not int or page["returned"] == page["count"]
                                for page in counts))
            observed = identities(records)
            return {"complete": complete, "pages": len(counts), "counts": counts,
                    "identity": observed, "profile": profile(records),
                    "identity_differences": compare_identity_sets(identities(control), observed),
                    "comparison": compare_reads(control, records)}
        try:
            validate_continuation(url, continuation)
        except ValueError:
            return {"complete": False, "pages": len(counts), "counts": counts,
                    "issue": "Continuation failed destination or scope checks"}
        if continuation in visited:
            break
        url = continuation
    return {"complete": False, "pages": len(counts), "counts": counts, "issue": "Page cap or loop"}


def run_workflow(client, evidence):
    control = client.fetch("event-control", "continuous", CONTROL, limit=10)
    event = EVENT
    if control is not None and not control["features"] and not client.stop_reason:
        event = "2024-12-01T00:00:00Z/2024-12-01T04:00:00Z"
        control = client.fetch("event-control-fallback", "continuous", {**CONTROL, "datetime": event})
    if control is None:
        evidence.record("A", "unavailable")
        return
    observations = control["features"]
    valid, invalid = scoped_rows(observations, {"monitoring_location_id": LOCATION,
                                               "parameter_code": PARAMETER}, event)
    series_counts = Counter(key[1] for row in valid if (key := observation_key(row)) is not None)
    if not series_counts or invalid:
        evidence.record("A", "inconclusive", feature_count=len(observations), outside_or_invalid=invalid)
        evidence.record("G", "measured", profile=profile(observations))
        return
    series = min(series_counts, key=lambda identifier: (-series_counts[identifier], identifier))
    selectors = {"monitoring_location_id": LOCATION, "parameter_code": PARAMETER, "time_series_id": series}
    scope = {**selectors, "datetime": event}
    evidence.record("A", "measured", event=event, feature_count=len(observations),
                    selected_series=series, series_counts=series_counts, next_page=bool(next_link(control)))
    evidence.record("G", "measured", profile=profile(observations), identity=identities(observations))

    independent = client.fetch("independent-series-control", "continuous", scope, limit=30)
    reference = independent["features"] if independent is not None else []
    reference_valid, rejected = scoped_rows(reference, selectors, event)
    reference_complete = bool(reference_valid) and not rejected and complete_page(independent)
    if reference_complete:
        repeated = client.fetch("repeat-series-control", "continuous", scope, limit=30)
        if repeated is not None:
            outside = scoped_rows(repeated["features"], selectors, event)[1]
            first_identity = identities(reference)
            repeat_identity = identities(repeated["features"])
            evidence.record("D", "measured" if complete_page(repeated) and not outside else "inconclusive",
                            **compare_reads(reference, repeated["features"]),
                            outside_or_invalid=outside,
                            first_identity=first_identity, repeat_identity=repeat_identity,
                            identity_differences=compare_identity_sets(first_identity, repeat_identity),
                            combined_identity=identities(reference + repeated["features"]))
        if len(reference) >= 2:
            paged = paginate(client, scope, reference)
            evidence.record("C", "measured" if paged["complete"] and paged["pages"] >= 2 else "inconclusive",
                            **paged)
    seed_rows = reference if reference_complete else [
        row for row in valid if row["properties"].get("time_series_id") == series
    ]
    seed, tests = modification_probes(seed_rows, selectors, event)
    if tests:
        modification_results = {}
        for label, filters in tests:
            payload = client.fetch(label, "continuous", filters)
            if payload is None:
                modification_results[label] = {"status": "unavailable"}
                continue
            rows = payload["features"]
            interval = filters["last_modified"]
            matching, outside = scoped_rows(rows, selectors, interval, field="last_modified")
            expected, _ = scoped_rows(seed_rows, selectors, interval, field="last_modified")
            event_outside = scoped_rows(rows, selectors, event)[1] if "datetime" in filters else None
            observed_in_event, _ = scoped_rows(rows, selectors, event)
            modification_results[label] = {
                "status": "measured", "query": filters, "rows": len(rows),
                "more_pages": bool(next_link(payload)), "within_refresh_bounds": len(matching),
                "outside_refresh_or_scope_ids": outside, "outside_event_or_scope_ids": event_outside,
                "seed_key_returned": any(observation_key(row) == tuple(seed["key"]) for row in rows),
                "event_subset_comparison": compare_reads(expected, observed_in_event),
            }
        evidence.record("B", "measured" if all(item["status"] == "measured" for item in modification_results.values())
                        else "partial", seed=seed, reference_complete=reference_complete, probes=modification_results)

    locations = client.fetch("location-metadata", "monitoring-locations",
                             {"agency_code": "USGS", "monitoring_location_number": "12113000"}, limit=5)
    series_page = client.fetch("series-metadata", "time-series-metadata",
                               {"monitoring_location_id": LOCATION, "parameter_code": PARAMETER}, limit=24)
    if locations is not None and series_page is not None:
        evidence.record("E", "measured" if complete_page(locations) and complete_page(series_page) else "inconclusive",
                        **inspect_metadata(seed_rows, locations["features"], series_page["features"]))

    revisions = client.fetch("revision-notices", "time-series-revisions",
                             {"monitoring_location_id": LOCATION, "time_series_id": series}, limit=5)
    if revisions is not None:
        notice_rows = revisions["features"]
        outside = [feature_id(row) for row in notice_rows if
                   row["properties"].get("monitoring_location_id") != LOCATION
                   or row["properties"].get("time_series_id") != series]
        evidence.record("F", "inconclusive" if outside else "measured", more_pages=bool(next_link(revisions)),
                        outside_or_invalid=outside,
                        notices=[{"id": feature_id(row), **{k: row["properties"].get(k) for k in (
                            "monitoring_location_id", "time_series_id", "begin", "end", "revision_note",
                            "revision_type", "change_type", "revision_created", "revision_modified",
                        )}} for row in notice_rows])

    latest = client.fetch("latest-conditions", "latest-continuous", selectors, limit=5)
    if latest is not None:
        ages = []
        retrieval = parse_timestamp(client.finished[-1]["finished_utc"])
        matched = [row for row in latest["features"]
                   if all(row["properties"].get(k) == v for k, v in selectors.items())]
        for row in matched:
            try:
                ages.append((retrieval - parse_timestamp(row["properties"].get("time"))).total_seconds())
            except ValueError:
                continue
        evidence.record("H", "measured" if ages and len(matched) == len(latest["features"]) else "inconclusive",
                        latest_profile=profile(latest["features"]), retrieval_utc=stamp(retrieval),
                        observation_age_seconds=ages,
                        reference_intervals_seconds=profile(seed_rows)["interval_seconds"])


def execute(root, connection_factory=HTTPSConnection, pause=sleep):
    evidence = Evidence(root)
    client = Client(evidence, connection_factory, pause)
    status = "partial"
    exit_code = 2
    try:
        run_workflow(client, evidence)
        if all(evidence.summary["tests"].get(test, {}).get("status") == "measured" for test in "ABCDEFGH"):
            status, exit_code = "completed", 0
    except KeyboardInterrupt:
        status, exit_code = "interrupted", 130
    except (OSError, ValueError, HTTPException) as error:
        evidence.summary["execution_issue"] = type(error).__name__
    finally:
        for test in "ABCDEFGH":
            evidence.summary["tests"].setdefault(test, {"status": "unavailable"})
        evidence.summary.update(
            status=status, finished_utc=now(), attempts=client.attempts,
            http_responses=sum(item["http_status"] is not None for item in client.finished),
            response_bytes=client.bytes, stop_reason=client.stop_reason,
            response_metrics=[
                {"attempt": item["attempt"], "probe": item["probe"], "bytes": item["response_bytes"],
                 "features": item["records"], "seconds": item["duration_seconds"],
                 "bytes_per_feature": round(item["response_bytes"] / item["records"], 2)
                 if item["records"] else None}
                for item in client.finished
            ],
        )
        evidence.write()
    print(f"USGS validation {status} | attempts={client.attempts} | HTTP={evidence.summary['http_responses']}"
          f" | bytes={client.bytes} | evidence={evidence.directory}")
    return exit_code


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    return execute(Path(__file__).resolve().parent / "external-runs")


if __name__ == "__main__":
    raise SystemExit(main())
