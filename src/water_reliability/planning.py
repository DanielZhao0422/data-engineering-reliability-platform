"""Pure bounded planning with explicit UTC coverage inputs."""

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Mapping

from .config import SOURCE_SYSTEM, AcquisitionSettings
from .contracts import RequestWindow, utc
from .raw_storage import safe_id

DAY = timedelta(days=1)
MAX_CATCHUP = timedelta(days=7)


@dataclass(frozen=True)
class PlannedBatch:
    series_id: str
    window: RequestWindow
    reason: str

    def __post_init__(self):
        safe_id(self.series_id)
        safe_id(self.reason)

    @property
    def batch_id(self) -> str:
        identity = f"{SOURCE_SYSTEM}/continuous/{self.series_id}/{self.window.source_interval}"
        return hashlib.sha256(identity.encode()).hexdigest()


def plan_batches(
    settings: AcquisitionSettings,
    series_ids: tuple[str, ...],
    as_of: datetime,
    mode: str,
    *,
    checkpoints: Mapping[str, datetime] | None = None,
    manual_window: RequestWindow | None = None,
) -> tuple[PlannedBatch, ...]:
    """Plan one-day-or-smaller windows. A checkpoint is contiguous committed coverage."""
    cutoff = utc(as_of)
    if not 1 <= len(series_ids) <= 10 or len(set(series_ids)) != len(series_ids):
        raise ValueError("planning requires one to ten distinct roster series")
    midnight = cutoff.replace(hour=0, minute=0, second=0, microsecond=0)
    history = timedelta(days=settings.bootstrap_days)
    recent_days = settings.recent_reconciliation_days
    if mode not in {"bootstrap", "recurring", "recent", "older", "manual"}:
        raise ValueError("unknown acquisition planning mode")
    if mode == "recurring" and (checkpoints is None or set(checkpoints) != set(series_ids)):
        raise ValueError("recurring planning requires an explicit checkpoint per roster series")
    if mode == "manual" and (
        manual_window is None
        or manual_window.end > cutoff
        or manual_window.end - manual_window.start > history
    ):
        raise ValueError("manual backfill must be historical and at most the bootstrap horizon")

    batches = []
    for index, series in enumerate(sorted(series_ids)):
        end = cutoff
        if mode == "bootstrap":
            start = cutoff - history
        elif mode == "recurring":
            checkpoint = utc(checkpoints[series])
            if checkpoint > cutoff:
                raise ValueError("checkpoint cannot be after the cutoff")
            if checkpoint == cutoff:
                continue
            start = checkpoint - timedelta(hours=settings.overlap_hours)
            end = min(cutoff, checkpoint + MAX_CATCHUP)
        elif mode == "recent":
            start, end = midnight - recent_days * DAY, midnight
        elif mode == "older":
            span = settings.bootstrap_days - recent_days
            offset = (midnight.date().toordinal() + index) % span
            start = midnight - history + offset * DAY
            end = start + DAY
        else:
            start, end = manual_window.start, manual_window.end
        while start < end:
            boundary = start.replace(hour=0, minute=0, second=0, microsecond=0) + DAY
            window = RequestWindow(start, min(boundary, end))
            batches.append(PlannedBatch(series, window, mode))
            start = window.end
    return tuple(batches)
