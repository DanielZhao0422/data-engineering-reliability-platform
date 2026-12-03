"""Explicitly bounded Phase 3 roster and acquisition acceptance experiments."""

from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median
from urllib.parse import urlencode

from .acquisition import (
    Series,
    acquire_batch,
    envelope,
    export_replay,
    record_response,
    replay_manifest,
)
from .config import SOURCE_ENDPOINT, Settings
from .contracts import (
    MonitoringLocation,
    RequestWindow,
    TimeSeries,
    parse_timestamp,
    properties,
    utc_text,
)
from .planning import PlannedBatch
from .raw_storage import decode_json, directory, encode_json, put, read_bounded, safe_id, sha256
from .request_guard import RequestBudget
from .transport import AcquisitionError, BoundedClient, HttpsTransport

CONTROL = "USGS-12113000"
STATIONS = (
    CONTROL,
    "USGS-12010000",
    "USGS-12027500",
    "USGS-12035000",
    "USGS-12061500",
    "USGS-12101500",
    "USGS-12119000",
    "USGS-12167000",
    "USGS-12200500",
    "USGS-12210500",
)
STATIONS_WITH_FERNDALE = (*STATIONS[:-1], "USGS-12213100")
ROSTER_CONTRACT = "western-wa-discharge-roster-v1"
PILOT_START = parse_timestamp("2026-11-15T00:00:00Z")
PILOT_END = parse_timestamp("2026-11-15T01:00:00Z")
ROSTER_ATTEMPTS = 24
ROSTER_BYTES = 4 * 1024 * 1024
PILOT_ATTEMPTS = 12
PILOT_BYTES = 1024 * 1024


def make_client(mode: str, settings: Settings, key: str | None) -> BoundedClient:
    config = settings.acquisition
    roster = mode == "roster"
    return BoundedClient(
        HttpsTransport(config.connect_timeout_seconds, config.read_timeout_seconds, key),
        RequestBudget(
            min(config.max_requests, ROSTER_ATTEMPTS if roster else PILOT_ATTEMPTS),
            min(config.max_download_bytes, ROSTER_BYTES if roster else PILOT_BYTES),
        ),
        duration=180 if roster else 120,
        request_timeout=config.request_timeout_seconds,
        page_bytes=256 * 1024 if roster else 128 * 1024,
        retries=config.max_retries,
        spacing=1,
    )


def report_totals(client: BoundedClient) -> dict:
    return {
        "requests": client.budget.attempts,
        "retries": client.retry_count,
        "downloaded_bytes": client.budget.downloaded_bytes,
        "elapsed_seconds": round(client.clock() - client.started, 3),
        "limits": {
            "attempts": client.budget.max_requests,
            "bytes": client.budget.max_bytes,
            "page_bytes": client.page_bytes,
            "dispatch_seconds": client.deadline - client.started,
        },
    }


def metadata(
    folder: Path, client: BoundedClient, collection: str, filter_json: dict, audit: list
) -> list:
    if collection not in {"monitoring-locations", "time-series-metadata"}:
        raise ValueError("invalid metadata collection")
    path = folder / collection
    directory(path, exclusive=True)
    params = {"f": "json", "limit": 100}
    endpoint = f"{SOURCE_ENDPOINT}/collections/{collection}/items"
    put(
        path / "query.json",
        encode_json(
            {"endpoint": endpoint, "parameters": params, "method": "POST", "filter": filter_json}
        ),
    )
    attempt, response = client.fetch(
        endpoint + "?" + urlencode(params),
        lambda number, reply: record_response(path, 1, number, reply),
        query=encode_json(filter_json),
    )
    features, next_link, matched, stamp = envelope(response.body, params["limit"])
    terminal = not (
        next_link
        or (matched is not None and matched != len(features))
        or (matched is None and len(features) == params["limit"])
    )
    provenance = {
        "collection": collection,
        "request": attempt,
        "sha256": sha256(response.body),
        "features": len(features),
        "matched": matched,
        "has_next": next_link is not None,
        "pagination_complete": terminal,
        "source_response_at": utc_text(stamp) if stamp else None,
    }
    audit.append(provenance)
    put(path / "metadata.json", encode_json(provenance))
    if not terminal:
        raise AcquisitionError("metadata_page_not_terminal")
    return features


def in_filter(field: str, values: tuple[str, ...]) -> dict:
    return {"op": "in", "args": [{"property": field}, list(values)]}


def exact_filter(field: str, value: str) -> dict:
    return {"op": "=", "args": [{"property": field}, value]}


def choose_series(
    station_id: str,
    locations: list,
    series_features: list,
    recent: RequestWindow,
    historical: RequestWindow,
    candidate: dict,
) -> Series:
    matching = [feature for feature in locations if feature.get("id") == station_id]
    counts = candidate["metadata_counts"]
    counts["location_records"] = len(matching)
    if len(matching) != 1:
        raise AcquisitionError("missing_or_duplicate_location")
    location = MonitoringLocation.from_feature(matching[0])
    info = properties(matching[0])
    geometry = matching[0].get("geometry")
    coordinates = geometry.get("coordinates") if isinstance(geometry, dict) else None
    if (
        location.name is None
        or info.get("state_code") != "53"
        or info.get("site_type_code") != "ST"
        or not isinstance(coordinates, list)
        or len(coordinates) < 2
        or geometry.get("type") != "Point"
        or not all(type(value) in (int, float) for value in coordinates[:2])
        or not (-125 <= coordinates[0] <= -120.7 and 45.5 <= coordinates[1] <= 49.1)
    ):
        raise AcquisitionError("unexpected_location_metadata")
    huc = info.get("hydrologic_unit_code")
    candidate.update(location=asdict(location), coordinates=coordinates[:2], hydrologic_unit=huc)
    candidate["passed"].append("western_wa_stream")
    candidates = []
    counts.update(joined=0, parameter_and_statistic=0, expected_unit=0, primary_instantaneous=0)
    for feature in series_features:
        row = properties(feature)
        if row.get("monitoring_location_id") != station_id:
            continue
        counts["joined"] += 1
        item = TimeSeries.from_feature(feature)
        if (item.parameter_code, item.statistic_id) != ("00060", "00011"):
            continue
        counts["parameter_and_statistic"] += 1
        if item.unit_of_measure != "ft^3/s":
            continue
        counts["expected_unit"] += 1
        if (
            item.primary,
            item.computation_identifier,
            row.get("computation_period_identifier"),
        ) == ("Primary", "Instantaneous", "Points"):
            candidates.append(item)
    counts["primary_instantaneous"] = len(candidates)
    if not counts["joined"]:
        raise AcquisitionError("missing_joined_series_metadata")
    if not counts["parameter_and_statistic"]:
        raise AcquisitionError("missing_discharge_statistic")
    if not counts["expected_unit"]:
        raise AcquisitionError("missing_expected_discharge_unit")
    if not candidates:
        raise AcquisitionError("missing_primary_instantaneous_series")
    candidate["matching_series_ids"] = sorted(safe_id(item.time_series_id) for item in candidates)
    if len(candidates) > 1:
        raise AcquisitionError("ambiguous_primary_instantaneous_series")
    item = candidates[0]
    candidate["passed"].append("unique_primary_instantaneous")
    if item.begin_text is None or item.end_text is None:
        candidate["missing_coverage_fields"] = [
            name
            for name, value in (("begin", item.begin_text), ("end", item.end_text))
            if value is None
        ]
        raise AcquisitionError("missing_metadata_coverage_bounds")
    try:
        begin, end = parse_timestamp(item.begin_text), parse_timestamp(item.end_text)
    except (ValueError, OverflowError):
        raise AcquisitionError("invalid_metadata_coverage_bounds") from None
    candidate["coverage"] = {
        "begin_utc": utc_text(begin),
        "end_utc": utc_text(end),
        "end_before_recent_start": end < recent.start,
        "seconds_before_recent_start": max(0, int((recent.start - end).total_seconds())),
    }
    if begin > end:
        raise AcquisitionError("invalid_metadata_coverage_bounds")
    if begin > historical.start:
        raise AcquisitionError("metadata_begins_after_bootstrap_start")
    if end < historical.start:
        raise AcquisitionError("metadata_ends_before_historical_sample")
    candidate["passed"].append("historical_metadata_eligible")
    candidate["series_metadata"] = asdict(item)
    return Series(item.time_series_id, station_id)


def acquire_and_replay(
    root: Path,
    run_id: str,
    series: Series,
    window: RequestWindow,
    reason: str,
    client: BoundedClient,
    page_size: int,
    max_pages: int,
) -> dict:
    path = acquire_batch(
        root,
        run_id,
        PlannedBatch(series.series_id, window, reason),
        series,
        client,
        page_size=page_size,
        max_pages=max_pages,
    )
    manifest = decode_json(read_bounded(path, 128 * 1024))
    summary = {
        "batch_id": manifest["batch_id"],
        "series_id": series.series_id,
        "manifest": path.relative_to(root).as_posix(),
        "acquisition": manifest["status"],
        "reason": reason,
        "window": manifest["window"],
        "failure": manifest["failure"],
        "requests": manifest["requests"],
        "downloaded_bytes": manifest["downloaded_bytes"],
        "retries": manifest["retries"],
        "pages": len(manifest["pages"]),
        "features": manifest["features"],
        "elapsed_seconds": manifest["elapsed_seconds"],
    }
    if manifest["status"] == "complete":
        replay = replay_manifest(path)
        export_replay(replay, path.parent / "staging")
        observations = [
            parse_timestamp(row["observation_time_utc"])
            for row in replay["records"]
            if row["measurement"] is not None
        ]
        gaps = [(end - start).total_seconds() for start, end in zip(observations, observations[1:])]
        summary.update(
            {
                **replay["counts"],
                "manifest_sha256": replay["manifest_sha256"],
                "warehouse_eligible": replay["warehouse_eligible"],
                "non_null_observations": len(observations),
                "observed_median_gap_seconds": median(gaps) if gaps else None,
                "first_observation_utc": utc_text(observations[0]) if observations else None,
                "last_observation_utc": utc_text(observations[-1]) if observations else None,
            }
        )
    return summary


def validate_roster(
    root: Path,
    run_id: str,
    folder: Path,
    cutoff: datetime,
    client: BoundedClient,
    bootstrap_days: int,
    *,
    use_ferndale: bool = False,
) -> dict:
    stations = STATIONS_WITH_FERNDALE if use_ferndale else STATIONS
    recent = RequestWindow(cutoff - timedelta(hours=2), cutoff)
    oldest = cutoff - timedelta(days=bootstrap_days)
    historical = RequestWindow(oldest, oldest + timedelta(hours=2))
    report = {
        "contract": ROSTER_CONTRACT,
        "execution_id": run_id,
        "cutoff_utc": utc_text(cutoff),
        "shortlist": "nooksack-ferndale" if use_ferndale else "original",
        "requested_stations": list(stations),
        "recent_window": recent.source_interval,
        "historical_window": historical.source_interval,
        "metadata": [],
        "candidates": [],
        "status": "incomplete",
    }
    try:
        locations = metadata(
            folder, client, "monitoring-locations", in_filter("id", stations), report["metadata"]
        )
        features = metadata(
            folder,
            client,
            "time-series-metadata",
            {
                "op": "and",
                "args": [
                    in_filter("monitoring_location_id", stations),
                    exact_filter("parameter_code", "00060"),
                    exact_filter("statistic_id", "00011"),
                ],
            },
            report["metadata"],
        )
        if any(
            properties(item).get("monitoring_location_id") not in stations for item in features
        ) or any(
            properties(item).get("id") not in stations or item.get("id") not in stations
            for item in locations
        ):
            raise AcquisitionError("metadata_outside_requested_scope")
        eligible = []
        for station in stations:
            candidate = {
                "station": station,
                "samples": [],
                "status": "rejected",
                "metadata_counts": {},
                "passed": [],
            }
            report["candidates"].append(candidate)
            try:
                series = choose_series(station, locations, features, recent, historical, candidate)
            except (ValueError, TypeError, OverflowError) as error:
                candidate["reason"] = (
                    str(error) if isinstance(error, AcquisitionError) else "invalid_metadata"
                )
                continue
            candidate["status"] = "metadata_eligible"
            eligible.append((series, candidate))
        put(
            folder / "metadata-selection.json",
            encode_json(
                {
                    "candidates": report["candidates"],
                    **selection_summary(report),
                }
            ),
        )
        if len(eligible) != 10:
            raise AcquisitionError("fewer_than_ten_metadata_eligible_stations")
        if len({item.series_id for item, _ in eligible}) != 10:
            raise AcquisitionError("duplicate_series_across_stations")
        if len(huc8s(candidate for _, candidate in eligible)) < 6:
            raise AcquisitionError("insufficient_geographic_distribution")
        if client.budget.max_requests - client.budget.attempts < 2 * len(eligible):
            raise AcquisitionError("insufficient_request_budget_for_observation_probes")
        chosen = []
        for series, candidate in eligible:
            candidate["status"] = "rejected"
            for window, reason in ((recent, "roster-recent"), (historical, "roster-historical")):
                sample = acquire_and_replay(root, run_id, series, window, reason, client, 100, 1)
                candidate["samples"].append(sample)
                if sample["acquisition"] != "complete":
                    candidate["reason"] = sample["failure"]
                    raise AcquisitionError(candidate["reason"])
                if not sample["warehouse_eligible"] or sample["non_null_observations"] < 3:
                    candidate["reason"] = f"{reason}_quality_or_availability_insufficient"
                    break
                candidate["passed"].append(reason)
            else:
                candidate["status"] = "observed"
                chosen.append(asdict(series))
            put(folder / f"{series.location_id}.json", encode_json(candidate))
        if len(chosen) != 10:
            raise AcquisitionError("fewer_than_ten_stations_passed_observation_probes")
        report.update(
            status="ready_for_review",
            series=chosen,
            distinct_huc8=len(huc8s(c for c in report["candidates"] if c["status"] == "observed")),
        )
    except (OSError, ValueError, TypeError, OverflowError) as error:
        report["failure"] = (
            str(error) if isinstance(error, AcquisitionError) else "metadata_or_storage_failure"
        )
    report.update(selection_summary(report), **report_totals(client))
    put(folder / "roster-evidence.json", encode_json(report))
    return report


def huc8s(candidates) -> set[str]:
    return {
        huc[:8]
        for row in candidates
        if isinstance(huc := row.get("hydrologic_unit"), str)
        and len(huc) >= 8
        and huc.isascii()
        and huc.isdecimal()
    }


def selection_summary(report: dict) -> dict:
    candidates = report["candidates"]
    passed = Counter(stage for row in candidates for stage in row["passed"])
    counts = Counter()
    for row in candidates:
        counts.update(row["metadata_counts"])
    stages = {
        "requested_stations": len(report["requested_stations"]),
        **{entry["collection"]: entry["features"] for entry in report["metadata"]},
        **{
            stage: passed[stage]
            for stage in (
                "western_wa_stream",
                "unique_primary_instantaneous",
                "historical_metadata_eligible",
                "roster-recent",
                "roster-historical",
            )
        },
    }
    return {
        "selection_funnel": stages,
        "series_record_counts": {
            key: counts[key]
            for key in (
                "joined",
                "parameter_and_statistic",
                "expected_unit",
                "primary_instantaneous",
            )
        },
        "rejections_by_reason": dict(
            Counter(row["reason"] for row in candidates if "reason" in row)
        ),
        "geography": {
            "required_huc8": 6,
            "valid_location_huc8": sorted(huc8s(candidates)),
            "metadata_eligible_huc8": sorted(
                huc8s(row for row in candidates if "historical_metadata_eligible" in row["passed"])
            ),
            "observation_verified_huc8": sorted(
                huc8s(row for row in candidates if row["status"] == "observed")
            ),
        },
    }


def run_pilot(
    root: Path, run_id: str, folder: Path, roster_path: Path, client: BoundedClient
) -> dict:
    report = {"execution_id": run_id, "status": "incomplete", "batches": []}
    try:
        content = read_bounded(roster_path, 512 * 1024)
        report["roster_sha256"] = sha256(content)
        roster = decode_json(content)
        if not isinstance(roster, dict) or (
            roster.get("contract") != ROSTER_CONTRACT or roster.get("status") != "ready_for_review"
        ):
            raise AcquisitionError("pilot_requires_completed_roster")
        series = [Series(**item) for item in roster["series"]]
        approved_shortlists = {"original": STATIONS, "nooksack-ferndale": STATIONS_WITH_FERNDALE}
        requested = approved_shortlists.get(roster.get("shortlist", "original"), ())
        if (
            len(series) != 10
            or len({item.series_id for item in series}) != 10
            or {item.location_id for item in series} != set(requested)
        ):
            raise AcquisitionError("invalid_reviewed_roster")
        selected = sorted(series, key=lambda item: (item.location_id != CONTROL, item.location_id))[
            :2
        ]
        window = RequestWindow(PILOT_START, PILOT_END)
        if window.end > datetime.now(UTC):
            raise AcquisitionError("pilot_interval_in_future")
        _verify_selected_samples(root, roster, selected)
        for item in selected:
            result = acquire_and_replay(root, run_id, item, window, "pilot", client, 2, 6)
            report["batches"].append(result)
            if result["acquisition"] != "complete":
                raise AcquisitionError(result["failure"])
            if not result["warehouse_eligible"] or not result["non_null_observations"]:
                raise AcquisitionError("pilot_quality_or_availability_insufficient")
        report.update(
            status="ready_for_review",
            pagination_observed=any(batch["pages"] > 1 for batch in report["batches"]),
        )
    except (OSError, ValueError, TypeError, OverflowError, KeyError, AttributeError) as error:
        report["failure"] = (
            str(error)
            if isinstance(error, AcquisitionError)
            else "pilot_storage_or_contract_failure"
        )
    report.update(report_totals(client))
    put(folder / "pilot-evidence.json", encode_json(report))
    return report


def _verify_selected_samples(root: Path, roster: dict, selected: list[Series]) -> None:
    execution = safe_id(roster["execution_id"])
    for series in selected:
        (candidate,) = [row for row in roster["candidates"] if row["station"] == series.location_id]
        if candidate["status"] != "observed" or [
            sample["reason"] for sample in candidate["samples"]
        ] != [
            "roster-recent",
            "roster-historical",
        ]:
            raise AcquisitionError("reviewed_roster_samples_required")
        base = (root / "usgs" / execution / series.series_id).resolve()
        for sample in candidate["samples"]:
            path = root / sample["manifest"]
            if not path.resolve().is_relative_to(base):
                raise AcquisitionError("roster_sample_path_mismatch")
            result = replay_manifest(path)
            if (
                result["manifest_sha256"] != sample["manifest_sha256"]
                or result["execution_id"] != execution
                or result["series_id"] != series.series_id
                or not result["warehouse_eligible"]
                or sum(row["measurement"] is not None for row in result["records"]) < 3
            ):
                raise AcquisitionError("roster_sample_integrity_failure")
