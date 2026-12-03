"""Analytical identities, bounds, and the release output contract."""

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

from ..contracts import parse_timestamp
from ..warehouse.artifacts import WarehouseError

CONTRACT = "water-analytics-v1"
DBT_PROJECT = Path("analytics/dbt")
MODELS = {
    "series_catalog": ("source_system", "series_id"),
    "discharge_daily": ("source_system", "series_id", "day_utc"),
    "series_freshness": ("source_system", "series_id"),
    "revision_events": ("source_system", "series_id", "event_time", "version"),
    "load_reliability": ("day_utc",),
}
MANDATORY_TESTS = {
    "candidate_generation",
    "coverage_invariants",
    "discharge_reconciliation",
    "freshness_invariants",
    "output_keys",
    "reliability_reconciliation",
    "revision_consistency",
}


def identity(value):
    try:
        result = UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        raise WarehouseError("invalid_analytical_identity") from None
    if result.int == 0:
        raise WarehouseError("invalid_analytical_identity")
    return result


def schemas(candidate):
    suffix = identity(candidate).hex
    return "input_" + suffix, "candidate_" + suffix


@dataclass(frozen=True)
class Scope:
    roster: str
    start: datetime
    end: datetime
    as_of: datetime
    operations_start: datetime
    required_series: tuple[str, ...] = ()
    required_start: datetime | None = None
    required_end: datetime | None = None

    def coverage_policy(self):
        return {
            "series": list(self.required_series),
            "start": (self.required_start or self.start).isoformat(),
            "end": (self.required_end or self.end).isoformat(),
        }

    @classmethod
    def parse(
        cls,
        roster,
        start,
        end,
        as_of,
        operations_start,
        *,
        required_series=(),
        required_window=None,
    ):
        try:
            times = tuple(parse_timestamp(value) for value in (start, end, as_of, operations_start))
            required = tuple(parse_timestamp(value) for value in (required_window or (start, end)))
            scope = cls(roster, *times, tuple(sorted(set(required_series))), *required)
        except (ValueError, TypeError, AttributeError):
            raise WarehouseError("invalid_analytical_scope") from None
        if (
            not isinstance(roster, str)
            or not re.fullmatch(r"[0-9a-f]{64}", roster)
            or not scope.start < scope.end <= scope.as_of
            or not scope.operations_start < scope.as_of
            or scope.end - scope.start > timedelta(days=90)
            or scope.as_of - scope.operations_start > timedelta(days=90)
            or not scope.start <= scope.required_start < scope.required_end <= scope.end
            or any(
                not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", series)
                for series in scope.required_series
            )
        ):
            raise WarehouseError("invalid_analytical_scope")
        return scope


def project_digest(project=DBT_PROJECT):
    digest = hashlib.sha256()
    paths = [project / name for name in ("dbt_project.yml", "profiles.yml")]
    for directory in ("models", "macros", "tests"):
        paths.extend(
            p
            for p in (project / directory).rglob("*")
            if p.is_file() and p.suffix in {".sql", ".yml", ".yaml"}
        )
    for path in sorted(paths):
        contents = path.read_bytes().replace(b"\r\n", b"\n")
        digest.update(path.relative_to(project).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(contents).digest())
    return digest.hexdigest()
