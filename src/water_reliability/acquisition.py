"""Acquisition and offline replay of bounded continuous observation batches."""

import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode
from uuid import UUID

from .config import MAX_DOWNLOAD_BYTES, MAX_PAGE_BYTES, MAX_PAGE_SIZE, MAX_REQUESTS, SOURCE_SYSTEM
from .contracts import (
    AcquisitionOutcome,
    BatchManifest,
    Observation,
    RequestWindow,
    RetrievedPage,
    canonical_decimal,
    parse_measurement,
    parse_timestamp,
    properties,
    utc_text,
)
from .planning import DAY, PlannedBatch
from .raw_storage import decode_json, directory, encode_json, put, read_bounded, safe_id, sha256
from .request_guard import ITEMS_ENDPOINT, PaginationChain
from .transport import MAX_URL, MEDIA, AcquisitionError, BoundedClient, Response

CONTRACT = "usgs-continuous-acquisition-v1"
MANIFEST_BYTES = 128 * 1024


@dataclass(frozen=True)
class Series:
    series_id: str
    location_id: str
    unit: str = "ft^3/s"
    parameter: str = "00060"
    statistic: str = "00011"

    def __post_init__(self):
        safe_id(self.series_id)
        if not re.fullmatch(r"USGS-[0-9]{8,15}", self.location_id):
            raise ValueError("expected a USGS monitoring location ID")
        if (self.unit, self.parameter, self.statistic) != ("ft^3/s", "00060", "00011"):
            raise ValueError("series must match the instantaneous discharge contract")


def envelope(body: bytes, limit: int) -> tuple[list, str | None, int | None, datetime | None]:
    try:
        payload = decode_json(body)
    except (ValueError, RecursionError):
        raise AcquisitionError("invalid_json") from None
    if not isinstance(payload, dict) or payload.get("type") != "FeatureCollection":
        raise AcquisitionError("unsupported_envelope")
    features, links = payload.get("features"), payload.get("links")
    if not isinstance(features, list) or len(features) > limit or not isinstance(links, list):
        raise AcquisitionError("invalid_feature_or_link_list")
    returned, matched = payload.get("numberReturned"), payload.get("numberMatched")
    if type(returned) is not int or returned != len(features):
        raise AcquisitionError("invalid_returned_count")
    if "numberMatched" in payload and (type(matched) is not int or matched < returned):
        raise AcquisitionError("invalid_matched_count")
    if any(not isinstance(link, dict) or not isinstance(link.get("rel"), str) for link in links):
        raise AcquisitionError("invalid_pagination_links")
    continuations = [link.get("href") for link in links if link["rel"] == "next"]
    if (
        len(continuations) > 1
        or any(not isinstance(link, str) or not 1 <= len(link) <= MAX_URL for link in continuations)
        or (continuations and not features)
    ):
        raise AcquisitionError("invalid_pagination_links")
    clock = payload.get("timeStamp")
    try:
        stamp = parse_timestamp(clock) if clock is not None else None
    except (ValueError, OverflowError):
        raise AcquisitionError("invalid_source_response_time") from None
    return features, continuations[0] if continuations else None, matched, stamp


def request_parameters(batch: PlannedBatch, page_size: int) -> dict:
    if type(page_size) is not int or not 1 <= page_size <= MAX_PAGE_SIZE:
        raise ValueError("invalid page size")
    return {
        "f": "json",
        "limit": page_size,
        "time_series_id": batch.series_id,
        "datetime": batch.window.source_interval,
    }


class PageChain:
    def __init__(self, params: dict):
        self.url = f"{ITEMS_ENDPOINT}?{urlencode(params)}"
        self.chain = PaginationChain(self.url)
        self.limit = params["limit"]
        self.retrieved = 0
        self.matched = None
        self.digests = set()

    def read(self, body: bytes) -> tuple[list, datetime | None]:
        if self.url is None:
            raise AcquisitionError("page_after_terminal")
        digest = sha256(body)
        if digest in self.digests:
            raise AcquisitionError("duplicate_page")
        self.digests.add(digest)
        features, link, matched, stamp = envelope(body, self.limit)
        self.retrieved += len(features)
        if matched is not None:
            if self.matched is not None and matched != self.matched:
                raise AcquisitionError("changing_matched_count")
            self.matched = matched
        if self.matched is not None and (
            self.retrieved > self.matched or (link is None and self.retrieved != self.matched)
        ):
            raise AcquisitionError("incomplete_matched_count")
        try:
            self.url = self.chain.accept_next(link) if link else None
        except (ValueError, OverflowError):
            raise AcquisitionError("unsafe_continuation") from None
        return features, stamp


def filename(ordinal: int, attempt: int, digest: str) -> str:
    return f"page-{ordinal:03}-request-{attempt:03}-{digest}.body"


def record_response(folder: Path, ordinal: int, number: int, response: Response | None) -> None:
    prefix = f"request-{number:03}"
    if response is None:
        put(
            folder / f"{prefix}.started.json",
            encode_json(
                {"request": number, "page": ordinal, "started_utc": utc_text(datetime.now(UTC))}
            ),
        )
        return
    digest = sha256(response.body)
    name = filename(ordinal, number, digest) if response.body else None
    if name:
        put(folder / name, response.body)
    put(
        folder / f"{prefix}.result.json",
        encode_json(
            {
                "request": number,
                "page": ordinal,
                "http_status": response.status,
                "error": response.error,
                "acquired_at": utc_text(response.acquired_at),
                "retry_after_seconds": response.retry_after_seconds,
                "response_bytes": len(response.body),
                "sha256": digest if name else None,
                "file": name,
                "content_type": response.content_type,
                "rate_limit": response.rate_limit,
                "rate_remaining": response.rate_remaining,
            }
        ),
    )


def batch_folder(root: Path, execution_id: str, batch: PlannedBatch) -> Path:
    window_name = batch.window.source_interval.replace(":", "").replace("/", "_")
    return (
        root
        / SOURCE_SYSTEM
        / safe_id(execution_id)
        / batch.series_id
        / (f"{window_name}_{batch.batch_id[:12]}")
    )


def acquire_batch(
    root: Path,
    execution_id: str,
    batch: PlannedBatch,
    series: Series,
    client: BoundedClient,
    *,
    page_size: int,
    max_pages: int,
) -> Path:
    """Return an immutable terminal manifest path, including explicit failed/partial attempts."""
    safe_id(execution_id)
    if batch.series_id != series.series_id or batch.window.end - batch.window.start > DAY:
        raise ValueError("batch must match its roster series and be at most one day")
    if type(max_pages) is not int or not 1 <= max_pages <= MAX_REQUESTS:
        raise ValueError("invalid page budget")
    params = request_parameters(batch, page_size)
    chain = PageChain(params)
    source_path = root / SOURCE_SYSTEM
    run_path = source_path / execution_id
    series_path = run_path / series.series_id
    for path in (root, source_path, run_path, series_path):
        directory(path)
    folder = batch_folder(root, execution_id, batch)
    directory(folder, exclusive=True)
    started = datetime.now(UTC)
    start_monotonic = client.clock()
    before = (client.budget.attempts, client.budget.downloaded_bytes, client.retry_count)
    pages, records, failure = [], [], None
    try:
        for ordinal in range(1, max_pages + 1):
            attempt, response = client.fetch(
                chain.url,
                lambda number, body: record_response(folder, ordinal, number, body),
            )
            features, stamp = chain.read(response.body)
            page = RetrievedPage(
                ordinal,
                sha256(response.body),
                len(response.body),
                len(features),
                response.acquired_at,
                chain.url is not None,
                stamp,
            )
            pages.append(page)
            records.append(_page_record(page, attempt))
            if chain.url is None:
                break
        if chain.url is not None:
            raise AcquisitionError("page_budget_exhausted")
    except AcquisitionError as error:
        failure = str(error)
    except (OSError, ValueError, OverflowError):
        failure = "local_storage_or_contract_failure"
    outcome = (
        AcquisitionOutcome.COMPLETE
        if failure is None
        else AcquisitionOutcome.PARTIAL
        if pages or client.budget.downloaded_bytes > before[1]
        else AcquisitionOutcome.FAILED
    )
    if outcome is AcquisitionOutcome.COMPLETE:
        BatchManifest(
            batch.batch_id, execution_id, batch.window, series.series_id, tuple(pages), outcome
        )
    manifest = {
        "contract": CONTRACT,
        "source": SOURCE_SYSTEM,
        "endpoint": ITEMS_ENDPOINT,
        "batch_id": batch.batch_id,
        "execution_id": execution_id,
        "series": asdict(series),
        "window": [utc_text(batch.window.start), utc_text(batch.window.end)],
        "reason": batch.reason,
        "request_parameters": params,
        "pages": records,
        "started_utc": utc_text(started),
        "completed_utc": utc_text(datetime.now(UTC)),
        "elapsed_seconds": round(client.clock() - start_monotonic, 3),
        "first_request": before[0] + 1,
        "requests": client.budget.attempts - before[0],
        "downloaded_bytes": client.budget.downloaded_bytes - before[1],
        "retries": client.retry_count - before[2],
        "features": sum(page.feature_count for page in pages),
        "status": outcome,
        "failure": failure,
        "pagination_complete": outcome is AcquisitionOutcome.COMPLETE,
    }
    target = folder / ("complete.json" if failure is None else "incomplete.json")
    put(target, encode_json(manifest))
    return target


def _page_record(page: RetrievedPage, attempt: int) -> dict:
    return {
        **asdict(page),
        "acquired_at": utc_text(page.acquired_at),
        "source_response_at": utc_text(page.source_response_at)
        if page.source_response_at
        else None,
        "request": attempt,
        "file": filename(page.ordinal, attempt, page.sha256),
    }


def replay_manifest(path: Path) -> dict:
    """Verify a completed page chain and return deterministic staging and rejection records."""
    body = read_bounded(path, MANIFEST_BYTES)
    manifest = decode_json(body)
    if (
        path.name != "complete.json"
        or manifest["contract"] != CONTRACT
        or manifest["source"] != SOURCE_SYSTEM
        or manifest["endpoint"] != ITEMS_ENDPOINT
        or manifest["status"] != "complete"
        or manifest["pagination_complete"] is not True
        or manifest["failure"] is not None
    ):
        raise ValueError("expected a completed continuous acquisition manifest")
    series = Series(**manifest["series"])
    window = RequestWindow(*map(parse_timestamp, manifest["window"]))
    batch = PlannedBatch(series.series_id, window, manifest["reason"])
    params = request_parameters(batch, manifest["request_parameters"]["limit"])
    if (
        window.end - window.start > DAY
        or batch.batch_id != manifest["batch_id"]
        or params != manifest["request_parameters"]
    ):
        raise ValueError("manifest scope mismatch")
    started, completed = map(parse_timestamp, (manifest["started_utc"], manifest["completed_utc"]))
    if started > completed:
        raise ValueError("manifest clock order")
    chain = PageChain(params)
    verified, inputs, bytes_read = [], [], 0
    first, requests, downloaded, retries, feature_total = (
        manifest[key]
        for key in ("first_request", "requests", "downloaded_bytes", "retries", "features")
    )
    if any(
        type(value) is not int for value in (first, requests, downloaded, retries, feature_total)
    ) or (
        not 1 <= first <= first + requests - 1 <= MAX_REQUESTS
        or not 1 <= len(manifest["pages"]) <= requests
        or requests != len(manifest["pages"]) + retries
        or not 1 <= downloaded <= MAX_DOWNLOAD_BYTES
    ):
        raise ValueError("invalid manifest accounting")
    previous_attempt = first - 1
    for ordinal, entry in enumerate(manifest["pages"], 1):
        attempt = entry["request"]
        if type(attempt) is not int or not previous_attempt < attempt < first + requests:
            raise ValueError("invalid page request order")
        evidence = None
        for number in range(previous_attempt + 1, attempt + 1):
            evidence, raw = _verify_request(path.parent, ordinal, number)
            bytes_read += len(raw)
        previous_attempt = attempt
        digest = entry["sha256"]
        if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("invalid page digest")
        name = filename(ordinal, attempt, digest)
        if (
            entry["file"] != name
            or evidence["file"] != name
            or (
                evidence["http_status"] != 200
                or evidence["error"] is not None
                or evidence["acquired_at"] != entry["acquired_at"]
                or evidence["content_type"] not in MEDIA
            )
        ):
            raise ValueError("invalid page reference")
        if bytes_read > downloaded or sha256(raw) != digest:
            raise ValueError("page checksum or total byte count mismatch")
        features, stamp = chain.read(raw)
        acquired = parse_timestamp(entry["acquired_at"])
        if not started <= acquired <= completed:
            raise ValueError("page timestamp outside acquisition")
        page = RetrievedPage(
            ordinal, digest, len(raw), len(features), acquired, chain.url is not None, stamp
        )
        if _page_record(page, attempt) != entry:
            raise ValueError("page metadata mismatch")
        verified.append(page)
        inputs.extend((page, position, feature) for position, feature in enumerate(features, 1))
    if (
        len(inputs) != feature_total
        or previous_attempt != first + requests - 1
        or bytes_read != downloaded
    ):
        raise ValueError("manifest feature total mismatch")
    BatchManifest(
        batch.batch_id,
        manifest["execution_id"],
        window,
        series.series_id,
        tuple(verified),
        AcquisitionOutcome.COMPLETE,
    )
    return normalize(inputs, batch, series, manifest["execution_id"], sha256(body))


def _verify_request(folder: Path, ordinal: int, number: int) -> tuple[dict, bytes]:
    prefix = f"request-{number:03}"
    start = decode_json(read_bounded(folder / f"{prefix}.started.json", 4096))
    result = decode_json(read_bounded(folder / f"{prefix}.result.json", 4096))
    if any(item["request"] != number or item["page"] != ordinal for item in (start, result)):
        raise ValueError("request journal identity mismatch")
    parse_timestamp(start["started_utc"])
    parse_timestamp(result["acquired_at"])
    digest = result["sha256"]
    if result["file"] is None:
        if result["response_bytes"] != 0 or digest is not None:
            raise ValueError("missing request body")
        return result, b""
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("invalid request body digest")
    name = filename(ordinal, number, digest)
    if result["file"] != name:
        raise ValueError("unsafe request body path")
    raw = read_bounded(folder / name, MAX_PAGE_BYTES)
    if len(raw) != result["response_bytes"] or sha256(raw) != digest:
        raise ValueError("request body integrity mismatch")
    return result, raw


def _observation(feature, page: RetrievedPage, batch: PlannedBatch, series: Series) -> Observation:
    try:
        row = properties(feature)
    except ValueError:
        raise AcquisitionError("invalid_feature") from None
    if not all(
        isinstance(value, str) and value.strip()
        for value in (
            feature.get("id"),
            row.get("monitoring_location_id"),
            row.get("time_series_id"),
        )
    ):
        raise AcquisitionError("missing_identifier")
    try:
        UUID(feature["id"])
    except (ValueError, AttributeError):
        raise AcquisitionError("invalid_identifier") from None
    if (row.get("time_series_id"), row.get("monitoring_location_id")) != (
        series.series_id,
        series.location_id,
    ):
        raise AcquisitionError("out_of_scope_series")
    for field, expected, code in (
        ("parameter_code", series.parameter, "unexpected_parameter"),
        ("statistic_id", series.statistic, "unexpected_statistic"),
        ("unit_of_measure", series.unit, "unexpected_unit"),
    ):
        if row.get(field) != expected:
            raise AcquisitionError(code)
    try:
        stamp = parse_timestamp(row.get("time"))
        if row.get("last_modified") is not None:
            parse_timestamp(row["last_modified"])
    except (ValueError, OverflowError):
        raise AcquisitionError("invalid_timestamp") from None
    if not batch.window.start <= stamp <= batch.window.end:
        raise AcquisitionError("out_of_scope_time")
    try:
        parse_measurement(row.get("value"))
    except ValueError:
        raise AcquisitionError("invalid_measurement") from None
    try:
        result = Observation.from_feature(feature, page.acquired_at)
        result.business_hash
    except (ValueError, OverflowError, UnicodeError):
        raise AcquisitionError("invalid_observation_fields") from None
    return result


def normalize(
    inputs, batch: PlannedBatch, series: Series, execution_id: str, manifest_sha: str
) -> dict:
    groups, uuid_keys = defaultdict(list), defaultdict(set)
    records, rejections, counts = [], [], Counter()
    for page, position, feature in inputs:
        ref = {
            "page": page.ordinal,
            "feature": position,
            "page_sha256": page.sha256,
            "acquired_at_utc": utc_text(page.acquired_at),
        }
        try:
            observation = _observation(feature, page, batch, series)
        except AcquisitionError as error:
            identifier = feature.get("id") if isinstance(feature, dict) else None
            source_uuid = None
            if isinstance(identifier, str) and re.fullmatch(r"[a-fA-F0-9-]{36}", identifier):
                source_uuid = identifier
            rejections.append({**ref, "code": str(error), "source_uuid": source_uuid})
            continue
        uuid = str(observation.source_uuid)
        uuid_keys[uuid].add(observation.key)
        if not batch.window.contains(observation.key.observation_time_utc):
            counts["right_boundary"] += 1
            continue
        provenance = {
            **ref,
            "source_uuid": uuid,
            "value_text": observation.measurement_text,
            "source_time_text": feature["properties"]["time"],
            "source_modified_text": feature["properties"].get("last_modified"),
            "source_modified_at_utc": utc_text(observation.source_modified_at)
            if observation.source_modified_at
            else None,
        }
        groups[observation.key].append((observation, provenance))
    for key, group in sorted(groups.items(), key=lambda item: item[0].observation_time_utc):
        codes = []
        if len({item.business_hash for item, _ in group}) > 1:
            codes.append("conflicting_business_content")
        if any(len(uuid_keys[ref["source_uuid"]]) > 1 for _, ref in group):
            codes.append("source_uuid_reuse")
        if codes:
            for _, ref in group:
                rejections.append({**ref, "code": codes[0], "conflicts": codes})
            continue
        counts["identical_duplicates"] += len(group) - 1
        observation, ref = group[0]
        record = {
            **asdict(observation),
            **asdict(key),
            "source_uuid": ref["source_uuid"],
            "measurement": canonical_decimal(observation.measurement)
            if observation.measurement is not None
            else None,
            "present_business_fields": sorted(observation.present_business_fields),
            "observation_time_utc": utc_text(key.observation_time_utc),
            "acquired_at": ref["acquired_at_utc"],
            "source_modified_at": ref["source_modified_at_utc"],
            "business_hash": observation.business_hash,
            "sources": [item[1] for item in group],
        }
        del record["key"]
        records.append(record)
    identity = {
        "contract": CONTRACT,
        "batch_id": batch.batch_id,
        "execution_id": execution_id,
        "manifest_sha256": manifest_sha,
        "series_id": series.series_id,
        "source": SOURCE_SYSTEM,
        "window": [utc_text(batch.window.start), utc_text(batch.window.end)],
    }
    return {
        **identity,
        "records": records,
        "rejections": [{**identity, **entry} for entry in rejections],
        "processing_id": sha256(encode_json(identity)),
        "warehouse_eligible": not rejections,
        "counts": {
            "observations_accepted": len(records),
            "quarantine": len(rejections),
            "right_boundary": counts["right_boundary"],
            "identical_duplicates": counts["identical_duplicates"],
        },
    }


def replay_artifacts(result: dict) -> dict[str, bytes]:
    files = {
        "observations.ndjson": b"".join(map(encode_json, result["records"])),
        "rejections.ndjson": b"".join(map(encode_json, result["rejections"])),
    }
    summary = {key: value for key, value in result.items() if key not in {"records", "rejections"}}
    summary["artifacts"] = {
        name: {"bytes": len(content), "sha256": sha256(content)} for name, content in files.items()
    }
    files["processing.json"] = encode_json(summary)
    return files


def export_replay(result: dict, folder: Path) -> None:
    directory(folder)
    for name, content in replay_artifacts(result).items():
        put(folder / name, content)
