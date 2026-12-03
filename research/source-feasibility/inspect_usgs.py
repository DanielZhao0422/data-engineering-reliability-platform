"""Run a small, anonymous USGS v1 inspection and emit one JSON line per attempt."""

from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from http.client import HTTPException
import json
import re
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


BASE = "https://api.waterdata.usgs.gov/ogcapi/v1/collections/"
PAGE_CAP = 128 * 1024
TOTAL_CAP = 25 * 1024 * 1024
MAX_REQUESTS = 50
TIMEOUT = 8
COLLECTIONS = {
    "continuous", "latest-continuous", "monitoring-locations", "time-series-metadata",
    "daily", "time-series-revisions",
}
QUERY_FIELDS = {
    "f", "limit", "monitoring_location_id", "monitoring_location_number", "agency_code",
    "parameter_code", "statistic_id", "time_series_id", "datetime", "last_modified",
    "sortby", "begin", "end", "offset", "cursor",
}
BUSINESS_FIELDS = (
    "monitoring_location_id", "parameter_code", "statistic_id", "value",
    "unit_of_measure", "approval_status", "qualifier", "method_category",
)
HEADERS = (
    "Content-Type", "Content-Length", "Content-Encoding", "Date", "Age",
    "Cache-Control", "ETag", "Last-Modified", "Retry-After",
    "X-RateLimit-Limit", "X-RateLimit-Remaining",
)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def stamp(value):
    return value.isoformat().replace("+00:00", "Z")


def parse_timestamp(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})", value
    ):
        raise ValueError("Expected an offset-aware timestamp with up to six fractional digits")
    return datetime.fromisoformat(value).astimezone(UTC)


def observation_key(feature):
    properties = feature["properties"]
    series = properties.get("time_series_id")
    if not isinstance(series, str) or not series.strip():
        return None
    try:
        return ("USGS", series, stamp(parse_timestamp(properties.get("time"))))
    except ValueError:
        return None


def measurement_kind(value):
    if value is None:
        return "null"
    if value == "":
        return "empty_string"
    if not isinstance(value, str):
        return "non_string"
    try:
        number = Decimal(value)
    except InvalidOperation:
        return "non_numeric"
    if not number.is_finite():
        return "non_finite"
    return "zero" if number.is_zero() else "numeric_nonzero"


def business_hash(feature):
    properties = feature["properties"]
    fields = {key: properties[key] for key in BUSINESS_FIELDS if key in properties}
    if measurement_kind(fields.get("value")) in ("zero", "numeric_nonzero"):
        # Decimal.normalize() would round at the current context precision.
        number = Decimal(fields["value"])
        sign, digits, exponent = number.as_tuple()
        if number.is_zero():
            sign, digits, exponent = 0, (0,), 0
        while len(digits) > 1 and digits[-1] == 0:
            digits = digits[:-1]
            exponent += 1
        fields["value"] = ["decimal", sign, digits, exponent]
    payload = json.dumps(fields, sort_keys=True, separators=(",", ":"))
    return sha256(payload.encode("utf-8")).hexdigest()


def compare_reads(first, second):
    def counts(rows, include_refresh):
        return Counter(
            (feature_id(row), observation_key(row), business_hash(row),
             json.dumps(row["properties"].get("last_modified"), sort_keys=True)
             if include_refresh else None)
            for row in rows
        )

    before, after = counts(first, False), counts(second, False)
    return {
        "first_count": len(first),
        "second_count": len(second),
        "first_only_business_rows": sum((before - after).values()),
        "second_only_business_rows": sum((after - before).values()),
        "business_rows_match": before == after,
        "rows_with_refresh_match": counts(first, True) == counts(second, True),
        "identity_order_matches": [(feature_id(r), observation_key(r)) for r in first]
        == [(feature_id(r), observation_key(r)) for r in second],
    }


def feature_id(row):
    identifier = row.get("id")
    return identifier if isinstance(identifier, str) and identifier else None


def parse_feature_collection(body):
    payload = json.loads(body)
    if not isinstance(payload, dict) or payload.get("type") != "FeatureCollection":
        raise ValueError("Expected a GeoJSON FeatureCollection")
    rows = payload.get("features")
    if not isinstance(rows, list) or any(
        not isinstance(row, dict) or not isinstance(row.get("properties"), dict) for row in rows
    ):
        raise ValueError("Expected a features array with object properties")
    return payload


def profile(rows):
    fields = ("time_series_id", "monitoring_location_id", "time", "last_modified",
              "value", "unit_of_measure", "parameter_code", "approval_status", "qualifier",
              "method_category")
    properties = [row["properties"] for row in rows]
    keys = [observation_key(row) for row in rows]
    complete = [key for key in keys if key is not None]
    ids = [identifier for row in rows if (identifier := feature_id(row)) is not None]
    value_kinds = Counter()
    times_by_series = {}
    modification_lags = []
    modification_times = []
    bad_timestamps = Counter()
    timestamp_precision = {"time": Counter(), "last_modified": Counter()}
    for p in properties:
        if "value" in p:
            value_kinds[measurement_kind(p["value"])] += 1
        parsed = {}
        for field in ("time", "last_modified"):
            if p.get(field) is not None:
                try:
                    parsed[field] = parse_timestamp(p[field])
                    fractional = re.search(r"\.(\d+)", p[field])
                    timestamp_precision[field][len(fractional[1]) if fractional else 0] += 1
                except (TypeError, ValueError):
                    bad_timestamps[field] += 1
        if "time" in parsed and isinstance(p.get("time_series_id"), str) and p["time_series_id"]:
            times_by_series.setdefault(p["time_series_id"], []).append(parsed["time"])
        if "last_modified" in parsed:
            modification_times.append(parsed["last_modified"])
        if parsed.keys() == {"time", "last_modified"}:
            modification_lags.append((parsed["last_modified"] - parsed["time"]).total_seconds())
    intervals = Counter()
    for times in times_by_series.values():
        ordered = sorted(set(times))
        intervals.update((b - a).total_seconds() for a, b in zip(ordered, ordered[1:]))
    return {
        "unique_candidate_keys": len(set(complete)),
        "duplicate_candidate_keys": len(complete) - len(set(complete)),
        "incomplete_candidate_keys": len(keys) - len(complete),
        "duplicate_feature_ids": len(ids) - len(set(ids)),
        "unique_feature_ids": len(set(ids)),
        "missing_feature_ids": len(rows) - len(ids),
        "invalid_feature_id_types": sum(row.get("id") is not None and not isinstance(row["id"], str)
                                        for row in rows),
        "absent": {f: sum(f not in p for p in properties) for f in fields},
        "null": {f: sum(f in p and p[f] is None for p in properties) for f in fields},
        "empty_string": {f: sum(p.get(f) == "" for p in properties) for f in fields},
        "types": {f: dict(Counter(type(p[f]).__name__ for p in properties if f in p))
                  for f in fields},
        "value_kinds": dict(value_kinds),
        "distinct": {f: sorted({str(p.get(f)) for p in properties})
                     for f in ("parameter_code", "unit_of_measure", "approval_status",
                               "qualifier", "method_category")},
        "observation_range_utc": time_range(t for times in times_by_series.values() for t in times),
        "modification_range_utc": time_range(modification_times),
        "bad_timestamp_fields": dict(bad_timestamps),
        "timestamp_fraction_digits": {field: dict(counts) for field, counts in timestamp_precision.items()},
        "interval_seconds": dict(intervals),
        "shared_modification_timestamps": len(modification_times) - len(set(modification_times)),
        "negative_modification_lags": sum(lag < 0 for lag in modification_lags),
        "modification_lag_seconds_range": (
            [min(modification_lags), max(modification_lags)] if modification_lags else None
        ),
    }


def time_range(values):
    values = list(values)
    return [stamp(t.astimezone(UTC)) for t in (min(values), max(values))] if values else None


def validate_destination(url):
    parsed = urlsplit(url)
    pairs = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
    query = dict(pairs)
    if (parsed.scheme != "https" or parsed.netloc != "api.waterdata.usgs.gov"
            or parsed.fragment or parsed.path not in {
                f"/ogcapi/v1/collections/{collection}/items" for collection in COLLECTIONS
            } or len(pairs) != len(query) or not query.keys() <= QUERY_FIELDS
            or query.get("f", "json") != "json"
            or not re.fullmatch(r"[0-9]{1,2}", query.get("limit", ""))
            or not 1 <= int(query["limit"]) <= 30):
        raise ValueError("Request escaped the anonymous bounded probe contract")
    return parsed, query


def validate_continuation(origin, candidate):
    parsed, original = validate_destination(origin)
    next_parsed, following = validate_destination(candidate)
    paging_fields = {"offset", "cursor", "f"}
    if (next_parsed.path != parsed.path
            or {k: v for k, v in following.items() if k not in paging_fields}
            != {k: v for k, v in original.items() if k not in paging_fields}
            or len({"offset", "cursor"} & following.keys()) != 1):
        raise ValueError("Next link changed query scope or did not advance")
    if "offset" in following:
        if (not following["offset"].isdecimal()
                or int(following["offset"]) <= int(original.get("offset", "0"))):
            raise ValueError("Invalid or non-advancing offset")
    elif not following["cursor"] or following["cursor"] == original.get("cursor"):
        raise ValueError("Invalid or non-advancing cursor")
    return following


class Inspection:
    def __init__(self):
        self.opener = build_opener(NoRedirect)
        self.downloaded = 0
        self.attempts = 0
        self.stopped = False

    def fetch(self, label, collection, query, limit=5):
        endpoint = BASE + collection + "/items"
        params = {"f": "json", "limit": limit, **query}
        return self.request(label, endpoint + "?" + urlencode(params))

    def request(self, label, url):
        if self.stopped or self.attempts >= MAX_REQUESTS or self.downloaded >= TOTAL_CAP:
            return {}
        parsed, query = validate_destination(url)
        log = {
            "probe": label, "endpoint": url.split("?")[0], "query": query,
            "started_utc": stamp(datetime.now(UTC)), "http_status": None,
            "response_bytes": 0, "records": None, "headers": {}, "pagination": None,
            "sha256": None, "issue": None,
        }
        started = monotonic()
        payload = {}
        self.attempts += 1
        try:
            request = Request(url, headers={
                "Accept": "application/geo+json, application/json",
                "Accept-Encoding": "identity", "User-Agent": "water-source-feasibility/1.0",
            })
            try:
                response = self.opener.open(request, timeout=TIMEOUT)
            except HTTPError as error:
                response = error
            with response:
                log["http_status"] = response.code
                log["headers"] = {k: response.headers[k] for k in HEADERS if k in response.headers}
                remaining = TOTAL_CAP - self.downloaded
                chunks = []
                bytes_allowed = min(PAGE_CAP, remaining)
                while log["response_bytes"] < bytes_allowed:
                    chunk = response.read1(min(8192, bytes_allowed - log["response_bytes"]))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    self.downloaded += len(chunk)
                    log["response_bytes"] += len(chunk)
                body = b"".join(chunks)
                log["sha256"] = sha256(body).hexdigest()
            if log["http_status"] == 429 or self.downloaded >= TOTAL_CAP:
                self.stopped = True
            if response.code != 200:
                log["issue"] = f"HTTP {response.code}"
            elif len(body) >= min(PAGE_CAP, remaining):
                log["issue"] = "Response hit byte cap. Payload excluded."
            elif log["headers"].get("Content-Length", str(len(body))) != str(len(body)):
                log["issue"] = "Response length differed from Content-Length"
            else:
                decoded = parse_feature_collection(body)
                rows = decoded["features"]
                log["records"] = len(rows)
                next_url = next((link["href"] for link in decoded.get("links", [])
                                 if link.get("rel") == "next"), None)
                if next_url:
                    try:
                        validate_continuation(url, next_url)
                    except ValueError:
                        next_url = None
                        log["issue"] = "Continuation rejected by scope guard"
                log["pagination"] = {
                    "numberMatched": decoded.get("numberMatched"),
                    "numberReturned": decoded.get("numberReturned"),
                    "timeStamp": decoded.get("timeStamp"),
                    "next": next_url,
                }
                if parsed.path.split("/")[-2] in ("continuous", "latest-continuous"):
                    log["profile"] = profile(rows)
                if log["issue"] is None:
                    payload = decoded
        except (OSError, HTTPException, ValueError, TypeError, KeyError) as error:
            log["issue"] = f"{type(error).__name__}: {error}"
        log["duration_seconds"] = round(monotonic() - started, 4)
        print(json.dumps(log), flush=True)
        if not self.stopped:
            delay = 1.0
            try:
                if 0 < int(log["headers"].get("X-RateLimit-Remaining", "1")):
                    sleep(delay)
                else:
                    self.stopped = True
            except ValueError:
                sleep(delay)
        return payload


def feature_keys(payload):
    return {key for row in payload.get("features", [])
            if (key := observation_key(row)) is not None}


def main():
    inspector = Inspection()
    history = "2024-12-01T00:00:00Z/2024-12-01T01:00:00Z"
    site = {"monitoring_location_id": "USGS-12113000"}
    discharge = {**site, "parameter_code": "00060"}
    fixed = {**discharge, "datetime": history}
    baseline = inspector.fetch("historical-control", "continuous", fixed, limit=24)
    control_rows = baseline.get("features", [])
    if not control_rows or any(link.get("rel") == "next" for link in baseline.get("links", [])):
        return
    repeat = inspector.fetch("historical-repeat", "continuous", fixed, limit=24)
    if repeat:
        print(json.dumps({"comparison": "repeated-reads",
                          **compare_reads(control_rows, repeat["features"])}))
    page = inspector.fetch("historical-page-one", "continuous", fixed, limit=2)
    paged_rows = list(page.get("features", []))
    page_count = int(bool(page))
    seen_links = set()
    while page:
        next_url = next((link["href"] for link in page.get("links", [])
                         if link.get("rel") == "next"), None)
        if not next_url:
            print(json.dumps({"comparison": "historical-pages", "pages": page_count,
                              **compare_reads(control_rows, paged_rows)}))
            break
        if next_url in seen_links or page_count >= 12:
            print(json.dumps({"comparison": "historical-pages", "issue": "Incomplete page chain"}))
            break
        seen_links.add(next_url)
        page = inspector.request(f"historical-page-{page_count + 1}", next_url)
        paged_rows.extend(page.get("features", []))
        page_count += int(bool(page))
    inspector.fetch("station", "monitoring-locations",
                    {"monitoring_location_number": "12113000", "agency_code": "USGS"}, limit=2)
    inspector.fetch("series-metadata", "time-series-metadata", discharge, limit=5)
    inspector.fetch("approved-revision-notices", "time-series-revisions", site)
    candidates = [row["properties"] for row in control_rows
                  if all(row["properties"].get(k) for k in ("last_modified", "time_series_id"))]
    if candidates:
        seed = candidates[0]
        try:
            point = parse_timestamp(seed["last_modified"])
        except ValueError:
            print(json.dumps({"comparison": "modification", "issue": "Unusable seed timestamp"}))
            return
        low, high = stamp(point - timedelta(seconds=1)), stamp(point + timedelta(seconds=1))
        scoped = {**discharge, "time_series_id": seed["time_series_id"]}
        for test, interval, selectors in (
            ("center", f"{low}/{high}", scoped),
            ("at-start", f"{stamp(point)}/{high}", scoped),
            ("at-end", f"{low}/{stamp(point)}", scoped),
            ("with-event-time", f"{low}/{high}", {**scoped, "datetime": history}),
        ):
            payload = inspector.fetch("modification-" + test, "continuous",
                                      {**selectors, "last_modified": interval}, limit=24)
            if payload:
                key = observation_key({"properties": seed})
                print(json.dumps({"comparison": test, "seed_found": key in feature_keys(payload),
                                  "complete": not any(l.get("rel") == "next" for l in payload.get("links", []))}))


if __name__ == "__main__":
    main()
