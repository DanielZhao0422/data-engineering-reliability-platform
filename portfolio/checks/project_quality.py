"""Join the accepted public roster to allowlisted counts from a retained audit."""

import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROSTER = Path(__file__).resolve().parents[2] / "docs" / "source-acquisition.md"
WINDOW_START = datetime(2026, 9, 4, tzinfo=timezone.utc)
WINDOW_END = datetime(2026, 12, 3, tzinfo=timezone.utc)


def roster_names():
    section = ROSTER.read_text(encoding="utf-8").split("## Accepted ten-series roster", 1)[1]
    section = section.split("\n## ", 1)[0]
    rows = re.findall(r"^\| USGS-([0-9]{8}) \| ([^|\n]+?) \|", section, flags=re.MULTILINE)
    names = dict(rows)
    if len(rows) != 10 or len(names) != 10:
        raise ValueError("Unexpected public roster")
    return names


def project(lines, names):
    stations = {}
    gaps = {}
    for line in lines:
        label, sep, payload = line.partition("|")
        if not sep or label not in {"station", "gap"}:
            continue
        station, first, second, third = json.loads(payload)
        if not isinstance(station, str) or not re.fullmatch(r"(?:USGS-)?[0-9]{8}", station):
            raise ValueError("Unexpected station key")
        station = station.removeprefix("USGS-")
        if label == "station":
            if (
                station in stations
                or any(type(count) is not int for count in (first, second, third))
                or first != 8640
                or second != third
                or not 0 <= third <= first
            ):
                raise ValueError("Unexpected station totals")
            stations[station] = (first, third)
        else:
            start = datetime.fromisoformat(first)
            end = datetime.fromisoformat(second)
            if (
                type(third) is not int
                or third < 1
                or any(
                    bound.utcoffset() != timedelta(0)
                    or bound.minute % 15
                    or bound.second
                    or bound.microsecond
                    for bound in (start, end)
                )
                or end - start != timedelta(minutes=15 * third)
            ):
                raise ValueError("Invalid missing interval")
            if not WINDOW_START <= start < end <= WINDOW_END:
                raise ValueError("Interval outside the audited grid")
            if start < WINDOW_START + timedelta(hours=1):
                raise ValueError("Outgoing hour does not contain all 40 numeric readings")
            gaps.setdefault(station, []).append((start, end, third))

    if stations.keys() != names.keys() or gaps.keys() - stations.keys():
        raise ValueError("Unexpected audit roster")
    series = []
    ordered = sorted(stations.items(), key=lambda item: (item[1][1], item[0]))
    for station, (expected, numeric) in ordered:
        intervals = sorted(gaps.get(station, []))
        if any(a[1] >= b[0] for a, b in zip(intervals, intervals[1:])):
            raise ValueError("Overlapping or adjacent intervals")
        if sum(gap[2] for gap in intervals) != expected - numeric:
            raise ValueError("Missing slots do not reconcile")
        example = None
        if intervals:
            start, end, slots = min(intervals, key=lambda gap: (-gap[2], gap[0]))
            example = {
                "start": start.strftime("%Y-%m-%dT%H:%MZ"),
                "end": end.strftime("%Y-%m-%dT%H:%MZ"),
                "slots": slots,
            }
        series.append(
            {
                "stationId": station,
                "label": names[station],
                "expected": expected,
                "numeric": numeric,
                "intervals": len(intervals),
                "example": example,
            }
        )
    if sum(row["numeric"] for row in series) != 86327:
        raise ValueError("Unexpected numeric total")
    if sum(row["intervals"] for row in series) != 29:
        raise ValueError("Unexpected interval total")
    return {"schema": 2, "evidence": "recorded-historical-grid", "series": series}


if __name__ == "__main__":
    print(json.dumps(project(sys.stdin, roster_names()), indent=2))
