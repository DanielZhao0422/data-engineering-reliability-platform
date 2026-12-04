"""Select a bounded common forward coverage slice from durable checkpoints."""

from datetime import timedelta

from ..contracts import RequestWindow, utc_text
from ..planning import PlannedBatch, plan_batches
from ..warehouse.artifacts import WarehouseError

HOUR = timedelta(hours=1)


def recurring_group(settings, series, cutoff, checkpoints, *, anchors=None):
    if set(checkpoints) != set(series):
        raise WarehouseError("recurring_checkpoints_required")
    start = min(checkpoints.values())
    if any(position > cutoff for position in checkpoints.values()):
        raise WarehouseError("cutoff_precedes_checkpoint")
    if start == cutoff:
        return {"batches": [], "series": sorted(series), "remaining_seconds": 0}
    day_end = start.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    end = min(cutoff, day_end, start + HOUR)
    pending = {name: at for name, at in checkpoints.items() if at < end}
    planned = plan_batches(settings, tuple(pending), end, "recurring", checkpoints=pending)
    if anchors is not None:
        planned = [
            PlannedBatch(
                batch.series_id,
                RequestWindow(max(batch.window.start, anchors[batch.series_id]), batch.window.end),
                batch.reason,
            )
            for batch in planned
            if batch.window.end > anchors[batch.series_id]
        ]
    # Choose the forward part when the configured overlap crosses a UTC date boundary.
    required = [batch for batch in planned if batch.window.end == end]
    if len(required) != len(pending):
        raise WarehouseError("incomplete_required_plan")

    optional = [batch for batch in planned if batch.window.end < end]
    if end == cutoff and cutoff.hour in (2, 3) and cutoff.minute == cutoff.second == 0:
        optional.extend(
            plan_batches(settings, tuple(series), cutoff, "recent" if cutoff.hour == 2 else "older")
        )
    return {
        "window": [utc_text(start), utc_text(end)],
        "series": sorted(series),
        "batches": [
            {**batch_record(batch), "required": required_batch}
            for batches, required_batch in ((required, True), (optional, False))
            for batch in batches
        ],
        "remaining_seconds": int((cutoff - end).total_seconds()),
    }


def batch_record(batch):
    return {
        "batch_id": batch.batch_id,
        "series_id": batch.series_id,
        "reason": batch.reason,
        "window": [utc_text(batch.window.start), utc_text(batch.window.end)],
    }


def restore_batch(record, parse):
    batch = PlannedBatch(
        record["series_id"], RequestWindow(*map(parse, record["window"])), record["reason"]
    )
    if batch.batch_id != record["batch_id"]:
        raise WarehouseError("batch_identity_conflict")
    return batch
