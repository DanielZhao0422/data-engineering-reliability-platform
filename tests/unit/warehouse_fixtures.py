"""Controlled warehouse inputs with the real acquisition serialization and replay."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from water_reliability.acquisition import Series, acquire_batch, export_replay, replay_manifest
from water_reliability.contracts import RequestWindow, utc_text
from water_reliability.planning import PlannedBatch
from water_reliability.raw_storage import encode_json, sha256
from water_reliability.request_guard import RequestBudget
from water_reliability.transport import BoundedClient, Response
from water_reliability.warehouse.artifacts import ApprovedRoster

START = datetime(2024, 2, 29, tzinfo=UTC)
HOUR = timedelta(hours=1)
SERIES = Series("synthetic-discharge-one", "USGS-00000001")
SECOND = Series("synthetic-discharge-two", "USGS-00000002")
MISSING = object()


def roster():
    entries = {s.series_id: s for s in (SERIES, SECOND)}
    return ApprovedRoster(
        "a" * 64,
        "synthetic-roster",
        entries,
        {
            s.location_id: {"id": s.location_id, "properties": {"station_name": "Synthetic"}}
            for s in entries.values()
        },
        {
            s.series_id: {"id": s.series_id, "properties": {"synthetic": True}}
            for s in entries.values()
        },
        "b" * 64,
        "c" * 64,
    )


def observation(value="12.30", *, event=START, identifier=1, series=SERIES, modified=None):
    result = {
        "id": f"00000000-0000-4000-8000-{identifier:012}",
        "type": "Feature",
        "properties": {
            "time_series_id": series.series_id,
            "monitoring_location_id": series.location_id,
            "time": utc_text(event),
            "unit_of_measure": series.unit,
            "statistic_id": series.statistic,
            "parameter_code": series.parameter,
            "approval_status": "Provisional",
            "qualifier": None,
            "last_modified": modified,
            "method_category": None,
        },
    }
    if value is not MISSING:
        result["properties"]["value"] = value
    return result


def capture(
    root,
    run,
    features=(),
    *,
    start=START,
    end=START + HOUR,
    offset=2,
    reason="manual",
    series=SERIES,
    incomplete=False,
):
    capture_start = START + offset * HOUR
    body = (
        b"invalid JSON"
        if incomplete
        else encode_json(
            {
                "type": "FeatureCollection",
                "features": list(features),
                "links": [],
                "numberReturned": len(features),
            }
        )
    )

    def transport(_url, budget, _cap, _deadline, **_):
        budget.account_chunk(len(body))
        return Response(200, body, capture_start, "application/json")

    client = BoundedClient(
        transport,
        RequestBudget(1, 256 * 1024),
        duration=5,
        request_timeout=4,
        page_bytes=128 * 1024,
    )
    batch = PlannedBatch(series.series_id, RequestWindow(start, end), reason)
    with patch("water_reliability.acquisition.datetime") as clock:
        clock.now.return_value = capture_start
        manifest = acquire_batch(root, run, batch, series, client, page_size=100, max_pages=1)
    if not incomplete:
        export_replay(replay_manifest(manifest), manifest.parent / "staging")
    return manifest, sha256(manifest.read_bytes())
