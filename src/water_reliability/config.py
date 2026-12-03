"""Explicit, non-secret settings. Loading a file performs no network access."""

import re
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path

SOURCE_ENDPOINT = "https://api.waterdata.usgs.gov/ogcapi/v1"
SOURCE_SYSTEM = "usgs"
MAX_PAGE_SIZE = 1000
MAX_DOWNLOAD_BYTES = 64 * 1024 * 1024
MAX_PAGE_BYTES = 1024 * 1024
MAX_REQUESTS = 40


@dataclass(frozen=True)
class SourceSettings:
    system: str
    endpoint: str
    geography: str
    parameter_code: str
    statistic_id: str
    series_ids: tuple[str, ...]


@dataclass(frozen=True)
class AcquisitionSettings:
    bootstrap_days: int
    poll_interval_minutes: int
    overlap_hours: int
    recent_reconciliation_days: int
    older_reconciliation_days_per_run: int
    page_size: int
    max_requests: int
    max_download_bytes: int
    connect_timeout_seconds: int
    read_timeout_seconds: int
    request_timeout_seconds: int
    max_retries: int


@dataclass(frozen=True)
class RuntimeSettings:
    environment: str
    log_level: str


@dataclass(frozen=True)
class CloudSettings:
    region: str
    project_id: str | None = None
    raw_bucket: str | None = None
    warehouse_dataset: str | None = None


@dataclass(frozen=True)
class Settings:
    source: SourceSettings
    acquisition: AcquisitionSettings
    runtime: RuntimeSettings
    cloud: CloudSettings


def load_settings(path: Path) -> Settings:
    with path.open("rb") as handle:
        config = tomllib.load(handle)
    if config.keys() != {"source", "acquisition", "runtime", "cloud"}:
        raise ValueError("expected source, acquisition, runtime and cloud settings")
    try:
        source = SourceSettings(**config["source"])
        acquisition = AcquisitionSettings(**config["acquisition"])
        runtime = RuntimeSettings(**config["runtime"])
        cloud = CloudSettings(**config["cloud"])
    except TypeError as error:
        raise ValueError("missing, unexpected or invalid configuration keys") from error

    if (source.system, source.endpoint) != (SOURCE_SYSTEM, SOURCE_ENDPOINT):
        raise ValueError("expected the official USGS endpoint and identifier")
    if not isinstance(source.geography, str) or not source.geography.strip():
        raise ValueError("geography is required")
    for identifier in (source.parameter_code, source.statistic_id):
        if not isinstance(identifier, str) or not re.fullmatch(r"[0-9]{5}", identifier):
            raise ValueError("parameter and statistic codes require five digits")
    ids = source.series_ids
    if not isinstance(ids, list) or any(
        not isinstance(item, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", item) for item in ids
    ):
        raise ValueError("invalid source series roster")
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate series in source roster")

    for name, value in vars(acquisition).items():
        minimum = 0 if name == "max_retries" else 1
        if type(value) is not int or value < minimum:
            raise ValueError(f"invalid acquisition setting {name}")
    if acquisition.page_size > MAX_PAGE_SIZE or acquisition.max_download_bytes > MAX_DOWNLOAD_BYTES:
        raise ValueError("page or download budget exceeds foundation limit")
    if (
        acquisition.max_requests > MAX_REQUESTS
        or acquisition.max_retries > 1
        or acquisition.max_retries >= acquisition.max_requests
        or acquisition.request_timeout_seconds > 60
        or max(acquisition.connect_timeout_seconds, acquisition.read_timeout_seconds)
        > acquisition.request_timeout_seconds
    ):
        raise ValueError("request, retry or timeout setting exceeds foundation limit")

    if runtime.environment not in ("offline", "cloud") or runtime.log_level not in (
        "DEBUG",
        "INFO",
        "WARNING",
        "ERROR",
    ):
        raise ValueError("invalid runtime environment or logging level")
    if cloud.region != "us-central1":
        raise ValueError("expected us-central1")
    for name in ("project_id", "raw_bucket", "warehouse_dataset"):
        value = getattr(cloud, name)
        if value is None and runtime.environment == "offline":
            continue
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", value):
            raise ValueError(f"invalid or missing cloud setting {name}")
    if runtime.environment == "cloud" and not ids:
        raise ValueError("cloud settings require an explicit series roster")

    return Settings(
        replace(source, series_ids=tuple(ids)),
        acquisition,
        runtime,
        cloud,
    )
