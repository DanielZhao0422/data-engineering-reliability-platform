"""Verify immutable acquisition and approved roster inputs before opening a load transaction."""

import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from ..acquisition import MANIFEST_BYTES, Series, replay_artifacts, replay_manifest
from ..config import load_settings
from ..contracts import parse_timestamp
from ..live_validation import ROSTER_CONTRACT
from ..raw_storage import decode_json, read_bounded, safe_id, sha256

ROSTER_DIGEST = "ca0f7f96c7cc742b92c918c547c71e601f086db77e3fbd210e9dabbae625acce"
LANES = frozenset(
    {
        "pilot",
        "roster-recent",
        "roster-historical",
        "bootstrap",
        "recurring",
        "recent",
        "older",
        "manual",
    }
)
HASH = re.compile(r"[a-f0-9]{64}")


class WarehouseError(ValueError):
    """A sanitized disposition with optional verified context for diagnostics."""

    def __init__(self, code, *, context=None, rejections=(), conflicts=0):
        super().__init__(code)
        self.code = code
        self.context = context or {}
        self.rejections = rejections
        self.conflicts = conflicts


@dataclass(frozen=True)
class ApprovedRoster:
    digest: str
    execution_id: str
    entries: dict[str, Series]
    locations: dict
    metadata: dict
    location_body_sha: str
    metadata_body_sha: str


@dataclass(frozen=True)
class VerifiedBatch:
    manifest: dict
    manifest_path: str
    processing: dict
    processing_sha: str
    rows: tuple
    sources: tuple

    @property
    def context(self):
        return {
            key: self.processing[key]
            for key in ("execution_id", "batch_id", "manifest_sha256", "processing_id")
        }


def approved_roster(path: Path, config: Path) -> ApprovedRoster:
    try:
        return _approved_roster(path, config)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        raise WarehouseError("invalid_approved_roster") from None


def _approved_roster(path, config):
    raw = read_bounded(path, 512 * 1024)
    report = decode_json(raw)
    if (
        sha256(raw) != ROSTER_DIGEST
        or report["contract"] != ROSTER_CONTRACT
        or report["status"] != "ready_for_review"
        or path.parent.name != report["execution_id"]
    ):
        raise ValueError("roster identity")
    entries = {row["series_id"]: Series(**row) for row in report["series"]}
    configured = load_settings(config).source.series_ids
    if len(entries) != len(report["series"]) or set(entries) != set(configured):
        raise ValueError("roster configuration")
    locations, lsha = _metadata(path.parent, report, "monitoring-locations")
    metadata, msha = _metadata(path.parent, report, "time-series-metadata")
    if set(metadata) != set(entries) or set(locations) != {e.location_id for e in entries.values()}:
        raise ValueError("roster metadata membership")
    for series in entries.values():
        row = metadata[series.series_id]["properties"]
        location = locations[series.location_id]["properties"]
        if (
            row["monitoring_location_id"],
            row["parameter_code"],
            row["statistic_id"],
            row["unit_of_measure"],
            row["primary"],
            row["computation_identifier"],
            row["computation_period_identifier"],
        ) != (
            series.location_id,
            series.parameter,
            series.statistic,
            series.unit,
            "Primary",
            "Instantaneous",
            "Points",
        ) or (location["state_code"], location["site_type_code"]) != ("53", "ST"):
            raise ValueError("roster metadata mismatch")
    return ApprovedRoster(
        ROSTER_DIGEST, safe_id(report["execution_id"]), entries, locations, metadata, lsha, msha
    )


def _metadata(folder, report, collection):
    (ref,) = (row for row in report["metadata"] if row["collection"] == collection)
    page = folder / collection
    digest = ref["sha256"]
    request = ref["request"]
    if page.is_symlink() or not HASH.fullmatch(digest) or type(request) is not int:
        raise ValueError("metadata reference")
    name = f"page-001-request-{request:03}-{digest}.body"
    journal = decode_json(read_bounded(page / f"request-{request:03}.result.json", 4096))
    body = read_bounded(page / name, 256 * 1024)
    payload = decode_json(body)
    features = {f["id"]: f for f in payload["features"]}
    if (
        journal["file"] != name
        or journal["sha256"] != digest
        or sha256(body) != digest
        or journal["http_status"] != 200
        or journal["response_bytes"] != len(body)
        or not ref["pagination_complete"]
        or any(link["rel"] == "next" for link in payload["links"])
        or len(features) != len(payload["features"])
        or len(features) != ref["features"]
    ):
        raise ValueError("metadata integrity")
    return features, digest


def numeric(text):
    if text is None:
        return None
    value = Decimal(text)
    if not value.is_finite() or value.adjusted() >= 131072 or value.as_tuple().exponent < -16383:
        raise WarehouseError("numeric_out_of_range")
    return value


def verified_batch(path: Path, expected_sha: str, roster: ApprovedRoster) -> VerifiedBatch:
    try:
        return _verified_batch(path, expected_sha, roster)
    except WarehouseError:
        raise
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        OverflowError,
        ArithmeticError,
    ):
        raise WarehouseError("invalid_acquisition_artifact") from None


def _verified_batch(path, expected_sha, roster):
    if not HASH.fullmatch(expected_sha) or any(p.is_symlink() for p in (path, *path.parents)):
        raise WarehouseError("invalid_manifest_reference")
    raw = read_bounded(path, MANIFEST_BYTES)
    if sha256(raw) != expected_sha:
        raise WarehouseError("manifest_digest_mismatch")
    m = decode_json(raw)
    if path.name != "complete.json" or (path.parent / "incomplete.json").exists():
        raise WarehouseError("incomplete_acquisition")
    series = Series(**m["series"])
    run = safe_id(m["execution_id"])
    folder = m["request_parameters"]["datetime"].replace(":", "").replace("/", "_")
    folder += "_" + m["batch_id"][:12]
    expected_path = ("usgs", run, series.series_id, folder, "complete.json")
    if path.parts[-5:] != expected_path or m["reason"] not in LANES:
        raise WarehouseError("invalid_manifest_reference")
    if roster.entries.get(series.series_id) != series:
        raise WarehouseError("unapproved_series")
    result = replay_manifest(path)
    context = {
        key: result[key] for key in ("execution_id", "batch_id", "manifest_sha256", "processing_id")
    }
    if parse_timestamp(result["window"][1]) > parse_timestamp(m["started_utc"]):
        raise WarehouseError("capture_precedes_window_end", context=context)
    if result["manifest_sha256"] != expected_sha:
        raise WarehouseError("manifest_digest_mismatch")
    staging = path.parent / "staging"
    if staging.is_symlink():
        raise WarehouseError("invalid_staging_reference", context=context)
    files = replay_artifacts(result)
    for name, data in files.items():
        if read_bounded(staging / name, len(data)) != data:
            raise WarehouseError("staging_mismatch", context=context)
    if not result["warehouse_eligible"]:
        raise WarehouseError(
            "acquisition_quarantined", context=context, rejections=result["rejections"]
        )
    processing = decode_json(files["processing.json"])
    rows, sources = [], []
    for row in result["records"]:
        event = parse_timestamp(row["observation_time_utc"])
        try:
            measurement = numeric(row["measurement"])
        except WarehouseError as error:
            raise WarehouseError(error.code, context=context) from None
        rows.append(
            (
                event,
                UUID(row["source_uuid"]),
                row["measurement_text"],
                measurement,
                "value" in row["present_business_fields"],
                row["approval_status"],
                row["qualifier"],
                row["method_category"],
                row["present_business_fields"],
                row["business_hash"],
                parse_timestamp(row["source_modified_at"]) if row["source_modified_at"] else None,
                parse_timestamp(row["acquired_at"]),
            )
        )
        for position, ref in enumerate(row["sources"]):
            sources.append(
                (event, ref["page"], ref["feature"], UUID(ref["source_uuid"]), position == 0, ref)
            )
    return VerifiedBatch(
        m,
        "/".join(expected_path),
        processing,
        sha256(files["processing.json"]),
        tuple(rows),
        tuple(sources),
    )
