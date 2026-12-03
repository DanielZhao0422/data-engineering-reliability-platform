"""Typed source records and local acquisition evidence. No persistence or I/O."""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from uuid import UUID

from .config import MAX_PAGE_BYTES, MAX_PAGE_SIZE, SOURCE_SYSTEM

TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)
DECIMAL_TEXT = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
BUSINESS_FIELDS = (
    "monitoring_location_id",
    "parameter_code",
    "statistic_id",
    "value",
    "unit_of_measure",
    "approval_status",
    "qualifier",
    "method_category",
)


def utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("timestamp requires an explicit offset")
    return value.astimezone(UTC)


def parse_timestamp(value: object) -> datetime:
    if not isinstance(value, str) or not TIMESTAMP.fullmatch(value) or value.endswith("-00:00"):
        raise ValueError("expected a known timestamp offset and at most six fractional digits")
    return utc(datetime.fromisoformat(value))


def utc_text(value: datetime) -> str:
    return utc(value).isoformat().replace("+00:00", "Z")


def parse_measurement(value: object) -> Decimal | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 256 or not DECIMAL_TEXT.fullmatch(value):
        raise ValueError("expected finite numeric source text or null")
    try:
        result = Decimal(value)
    except InvalidOperation as error:
        raise ValueError("measurement is outside supported decimal representation") from error
    if not result.is_finite():
        raise ValueError("measurement is outside supported decimal representation")
    return result


def canonical_decimal(value: Decimal) -> str:
    """Canonicalize exactly, independent of decimal context and bounded for large exponents."""
    if not value.is_finite():
        raise ValueError("non-finite measurement")
    if value.is_zero():
        return "0"
    sign, digits, exponent = value.as_tuple()
    coefficient = "".join(map(str, digits))
    stripped = coefficient.rstrip("0")
    scale = exponent + len(coefficient) - len(stripped)
    return ("-" if sign else "") + stripped + f"e{scale}"


@dataclass(frozen=True)
class RequestWindow:
    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "start", utc(self.start))
        object.__setattr__(self, "end", utc(self.end))
        if self.start >= self.end:
            raise ValueError("event window requires start before end")

    @property
    def source_interval(self) -> str:
        return f"{utc_text(self.start)}/{utc_text(self.end)}"

    def contains(self, timestamp: datetime) -> bool:
        return self.start <= utc(timestamp) < self.end


def required_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"expected non-empty source text in {field}")
    return value


def properties(feature: dict) -> dict:
    if (
        not isinstance(feature, dict)
        or feature.get("type") != "Feature"
        or not isinstance(feature.get("properties"), dict)
    ):
        raise ValueError("expected a GeoJSON Feature with properties")
    return feature["properties"]


def optional_text(value: object, field: str) -> str | None:
    if value is not None and not isinstance(value, str):
        raise ValueError(f"expected source text or null in {field}")
    return value


@dataclass(frozen=True)
class ObservationKey:
    source_system: str
    time_series_id: str
    observation_time_utc: datetime

    def __post_init__(self) -> None:
        if self.source_system != SOURCE_SYSTEM:
            raise ValueError("unknown source system")
        required_text(self.time_series_id, "time_series_id")
        object.__setattr__(self, "observation_time_utc", utc(self.observation_time_utc))


@dataclass(frozen=True)
class Observation:
    key: ObservationKey
    source_uuid: UUID
    monitoring_location_id: str
    parameter_code: str
    statistic_id: str
    measurement_text: str | None
    measurement: Decimal | None
    unit_of_measure: str
    approval_status: str | None
    qualifier: str | None
    method_category: str | None
    source_modified_at: datetime | None
    acquired_at: datetime
    present_business_fields: frozenset[str]

    @classmethod
    def from_feature(cls, feature: dict, acquired_at: datetime) -> "Observation":
        row = properties(feature)
        modified = row.get("last_modified")
        return cls(
            key=ObservationKey(
                SOURCE_SYSTEM,
                required_text(row.get("time_series_id"), "time_series_id"),
                parse_timestamp(row.get("time")),
            ),
            source_uuid=UUID(required_text(feature.get("id"), "feature ID")),
            monitoring_location_id=required_text(row.get("monitoring_location_id"), "location"),
            parameter_code=required_text(row.get("parameter_code"), "parameter"),
            statistic_id=required_text(row.get("statistic_id"), "statistic"),
            measurement_text=optional_text(row.get("value"), "value"),
            measurement=parse_measurement(row.get("value")),
            unit_of_measure=required_text(row.get("unit_of_measure"), "unit"),
            approval_status=optional_text(row.get("approval_status"), "approval_status"),
            qualifier=optional_text(row.get("qualifier"), "qualifier"),
            method_category=optional_text(row.get("method_category"), "method_category"),
            source_modified_at=parse_timestamp(modified) if modified is not None else None,
            acquired_at=utc(acquired_at),
            present_business_fields=frozenset(row.keys() & set(BUSINESS_FIELDS)),
        )

    @property
    def business_hash(self) -> str:
        values = {}
        for field in BUSINESS_FIELDS:
            if field not in self.present_business_fields:
                continue
            if field == "value":
                values[field] = (
                    None if self.measurement is None else canonical_decimal(self.measurement)
                )
            else:
                values[field] = getattr(self, field)
        payload = json.dumps(
            ["usgs-continuous-v1", values],
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class MonitoringLocation:
    monitoring_location_id: str
    name: str | None

    @classmethod
    def from_feature(cls, feature: dict) -> "MonitoringLocation":
        row = properties(feature)
        return cls(
            metadata_id(feature, row),
            optional_text(row.get("monitoring_location_name"), "location name"),
        )


@dataclass(frozen=True)
class TimeSeries:
    time_series_id: str
    monitoring_location_id: str
    parameter_code: str
    statistic_id: str | None
    unit_of_measure: str | None
    computation_identifier: str | None
    primary: str | None
    begin_text: str | None
    end_text: str | None
    gap_interval_text: str | None
    modified_text: str | None

    @classmethod
    def from_feature(cls, feature: dict) -> "TimeSeries":
        row = properties(feature)
        return cls(
            metadata_id(feature, row),
            required_text(row.get("monitoring_location_id"), "location"),
            required_text(row.get("parameter_code"), "parameter"),
            optional_text(row.get("statistic_id"), "statistic"),
            optional_text(row.get("unit_of_measure"), "unit"),
            optional_text(row.get("computation_identifier"), "computation identifier"),
            optional_text(row.get("primary"), "primary"),
            optional_text(row.get("begin"), "begin"),
            optional_text(row.get("end"), "end"),
            optional_text(row.get("data_gap_interval"), "gap interval"),
            optional_text(row.get("last_modified"), "last_modified"),
        )


def metadata_id(feature: dict, row: dict) -> str:
    identifier = required_text(feature.get("id"), "metadata feature ID")
    if row.get("id") != identifier:
        raise ValueError("metadata feature and property IDs disagree")
    return identifier


class AcquisitionOutcome(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    FAILED = "failed"


@dataclass(frozen=True)
class RetrievedPage:
    ordinal: int
    sha256: str
    response_bytes: int
    feature_count: int
    acquired_at: datetime
    has_next: bool
    source_response_at: datetime | None = None

    def __post_init__(self) -> None:
        if type(self.ordinal) is not int or self.ordinal < 1:
            raise ValueError("expected a positive page ordinal")
        if not isinstance(self.sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", self.sha256):
            raise ValueError("invalid response SHA-256")
        if type(self.response_bytes) is not int or not 1 <= self.response_bytes <= MAX_PAGE_BYTES:
            raise ValueError("invalid page size in bytes")
        if type(self.feature_count) is not int or not 0 <= self.feature_count <= MAX_PAGE_SIZE:
            raise ValueError("invalid page feature count")
        if type(self.has_next) is not bool:
            raise ValueError("page must declare whether continuation exists")
        object.__setattr__(self, "acquired_at", utc(self.acquired_at))
        if self.source_response_at is not None:
            object.__setattr__(self, "source_response_at", utc(self.source_response_at))


@dataclass(frozen=True)
class BatchManifest:
    batch_id: str
    execution_id: str
    window: RequestWindow
    time_series_id: str
    pages: tuple[RetrievedPage, ...]
    outcome: AcquisitionOutcome
    schema_version: int = 1

    def __post_init__(self) -> None:
        for field in ("batch_id", "execution_id", "time_series_id"):
            if not re.fullmatch(r"[A-Za-z0-9_-]+", required_text(getattr(self, field), field)):
                raise ValueError(f"invalid manifest identifier {field}")
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ValueError("unsupported manifest schema")
        if not isinstance(self.window, RequestWindow) or not isinstance(
            self.outcome, AcquisitionOutcome
        ):
            raise ValueError("invalid manifest window or outcome")
        if not isinstance(self.pages, tuple) or any(
            not isinstance(page, RetrievedPage) for page in self.pages
        ):
            raise ValueError("manifest requires an immutable tuple of pages")
        if tuple(page.ordinal for page in self.pages) != tuple(range(1, len(self.pages) + 1)):
            raise ValueError("pages must be contiguous")
        if any(not page.has_next for page in self.pages[:-1]):
            raise ValueError("pages follow a terminal page")
        if self.outcome is AcquisitionOutcome.COMPLETE and (
            not self.pages or self.pages[-1].has_next
        ):
            raise ValueError("complete batch requires a terminal page")
        if self.outcome is AcquisitionOutcome.PARTIAL and not self.pages:
            raise ValueError("partial batch requires retained pages")
        if self.outcome is AcquisitionOutcome.FAILED and self.pages:
            raise ValueError("failed acquisition with retained pages must be marked partial")
