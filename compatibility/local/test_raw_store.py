"""Offline manifest parser tests using disposable fixture bytes."""

import json
import tempfile
import unittest
from pathlib import Path

from raw_store import LIMIT, hash_bytes, replay


class ReplayTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)

    def manifest(self, entries):
        marker = json.dumps(entries).encode()
        (self.path / "complete.json").write_bytes(marker)
        return hash_bytes(marker)

    def page(self, ordinal, body):
        name = f"page-{ordinal:03}.ndjson"
        (self.path / name).write_bytes(body)
        return {"file": name, "bytes": len(body), "sha256": hash_bytes(body)}

    def test_replays_exact_pages_in_order(self):
        bodies = [b"one\n", b"two\r\n"]
        digest = self.manifest([self.page(index, body) for index, body in enumerate(bodies, 1)])
        self.assertEqual(replay(self.path), (digest, bodies))

    def test_completed_empty_attempt(self):
        digest = self.manifest([])
        self.assertEqual(replay(self.path), (digest, []))

    def test_partial_attempt_without_final_marker(self):
        self.page(1, b"partial")
        with self.assertRaises(FileNotFoundError):
            replay(self.path)

    def test_manifest_rejects_invalid_order_and_references(self):
        entries = [self.page(1, b"one"), self.page(2, b"two")]
        self.manifest(entries[::-1])
        with self.assertRaisesRegex(ValueError, "unordered"):
            replay(self.path)
        entries[0]["file"] = "../page-001.ndjson"
        self.manifest(entries)
        with self.assertRaisesRegex(ValueError, "unordered"):
            replay(self.path)

    def test_rejects_missing_or_corrupted_pages(self):
        entry = self.page(1, b"good")
        self.manifest([entry])
        path = self.path / entry["file"]
        path.write_bytes(b"evil")
        with self.assertRaisesRegex(ValueError, "checksum"):
            replay(self.path)
        path.unlink()
        with self.assertRaises(FileNotFoundError):
            replay(self.path)

    def test_rejects_oversize_attempt(self):
        self.manifest([self.page(1, b"A" * LIMIT), self.page(2, b"B")])
        with self.assertRaisesRegex(ValueError, "invalid size"):
            replay(self.path)
