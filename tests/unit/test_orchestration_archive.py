"""Offline checks for archive-only release verification."""

import json
import runpy
import unittest
from collections import Counter
from pathlib import Path

GATE = runpy.run_path(
    str(Path(__file__).resolve().parents[2] / "orchestration" / "verification" / "gate.py")
)
GREEN = "45679625c808404186ccc40c5272725b"
NASELLE = "cb4b2f6c17dd434c8f88b0cf7e998e77"


class ArchiveReleaseTests(unittest.TestCase):
    def check_release(self, *, green_mean=650, foreign_release=False):
        def row(model, **data):
            return {"type": "row", "release_id": "archive-release", "model": model, "data": data}

        def daily(series, low, mean, high):
            return row(
                "discharge_daily",
                series_id=series,
                min_discharge=low,
                mean_discharge=mean,
                max_discharge=high,
                valid_count=4,
                provisional_count=4,
                expected_slots=4,
                queried_slots=4,
                missing_queried_slots=0,
                queried_seconds=3600,
            )

        rows = [
            row("series_catalog"),
            row("series_freshness", recurring_covered_until=None),
            row("load_reliability"),
            daily(GREEN, 650, green_mean, 650),
            daily(NASELLE, 298, 299.5, 301),
            *[row("revision_events", transition="initial") for _ in range(8)],
        ]
        if foreign_release:
            rows[-1]["release_id"] = "another-release"
        counts = Counter(item["model"] for item in rows)
        header = {
            "type": "release",
            "release": {
                "release_id": "archive-release",
                "output_inventory": {name: {"rows": count} for name, count in counts.items()},
            },
        }
        payload = "\n".join(json.dumps(item) for item in [header, *rows]).encode()
        return GATE["check_archive_export"](payload, "archive-release")

    def test_checks_station_statistics_and_inventory(self):
        self.assertEqual(self.check_release()["rows"]["revision_events"], 8)

    def test_rejects_wrong_station_mean(self):
        with self.assertRaises(AssertionError):
            self.check_release(green_mean=299.5)

    def test_rejects_rows_from_another_release(self):
        with self.assertRaises(AssertionError):
            self.check_release(foreign_release=True)
