import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

from warehouse_fixtures import MISSING, START, capture, observation, roster

from water_reliability.warehouse.artifacts import WarehouseError, numeric, verified_batch
from water_reliability.warehouse.database import Database, admit, migrations, pending_migrations
from water_reliability.warehouse.loader import _existing, _receipt_identity


class DatabaseConfigurationTests(unittest.TestCase):
    def test_default_and_overridden_coordinates(self):
        self.assertEqual(Database.from_env({}), Database("localhost", 5432, "water_warehouse"))
        self.assertEqual(
            Database.from_env(
                {
                    "WATER_DB_HOST": "postgres",
                    "WATER_DB_PORT": "15432",
                    "WATER_DB_NAME": "water_synthetic",
                }
            ),
            Database("postgres", 15432, "water_synthetic"),
        )

    def test_rejects_invalid_and_connection_string_coordinates(self):
        for override in (
            {"WATER_DB_HOST": "localhost password=wrong"},
            {"WATER_DB_HOST": "/external/socket"},
            {"WATER_DB_NAME": "user db"},
            {"WATER_DB_PORT": "65536"},
            {"WATER_DB_PORT": "0"},
        ):
            with (
                self.subTest(override=override),
                self.assertRaisesRegex(WarehouseError, "invalid_database_settings"),
            ):
                Database.from_env(override)

    def test_admission_busy_is_structured(self):
        connection = Mock()
        connection.execute.return_value.fetchone.return_value = (False,)
        with self.assertRaisesRegex(WarehouseError, "warehouse_busy"):
            admit(connection)


class MigrationTests(unittest.TestCase):
    def test_history_is_ordered_and_checksums_detect_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            first = folder / "0001_initial.sql"
            (folder / "0002_constraints.sql").write_text("SELECT 2;", encoding="utf-8")
            with self.assertRaisesRegex(WarehouseError, "invalid_migration_order"):
                migrations(folder)
            first.write_text("SELECT 1;", encoding="utf-8")
            found = migrations(folder)
            history = [(found[0].number, found[0].name, found[0].digest)]
            self.assertEqual(pending_migrations(found, history), found[1:])
            self.assertEqual(pending_migrations(found[:1], history), [])
            first.write_text("SELECT 3;", encoding="utf-8")
            with self.assertRaisesRegex(WarehouseError, "migration_history_mismatch"):
                pending_migrations(migrations(folder), history)
            with self.assertRaisesRegex(WarehouseError, "migration_history_mismatch"):
                pending_migrations([], history)


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="water")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.roster = roster()

    def test_typed_rows_preserve_zero_null_missing_and_exact_decimal(self):
        from datetime import timedelta

        values = ("12345678901234567890.123456789", "0", None, MISSING)
        features = [
            observation(v, event=START + timedelta(minutes=i), identifier=i + 1)
            for i, v in enumerate(values)
        ]
        batch = verified_batch(*capture(self.root, "test-typed", features), self.roster)
        self.assertEqual(
            [row[3:5] for row in batch.rows],
            [
                (Decimal(values[0]), True),
                (Decimal(0), True),
                (None, True),
                (None, False),
            ],
        )
        self.assertEqual(len({row[9] for row in batch.rows}), 4)
        self.assertEqual(batch.rows[0][0], START)
        self.assertEqual([row[2] for row in batch.sources], [1, 2, 3, 4])

    def test_numeric_postgresql_limits(self):
        self.assertEqual(numeric("1e131071"), Decimal("1e131071"))
        self.assertEqual(numeric("1e-16383"), Decimal("1e-16383"))
        for text in ("1e131072", "1e-16384", "NaN", "-Infinity"):
            with (
                self.subTest(text=text),
                self.assertRaisesRegex(WarehouseError, "numeric_out_of_range"),
            ):
                numeric(text)

    def test_missing_and_corrupt_artifacts_fail_admission(self):
        path, digest = capture(self.root, "test-invalid", [observation()])
        with self.assertRaisesRegex(WarehouseError, "manifest_digest_mismatch"):
            verified_batch(path, "0" * 64, self.roster)
        body = next(path.parent.glob("*.body"))
        data = body.read_bytes()
        body.chmod(0o600)
        body.write_bytes(data[:-1])
        with self.assertRaisesRegex(WarehouseError, "invalid_acquisition_artifact"):
            verified_batch(path, digest, self.roster)
        body.write_bytes(data)
        stage = path.parent / "staging" / "observations.ndjson"
        data = stage.read_bytes()
        stage.chmod(0o600)
        stage.write_bytes(data.replace(b"12.30", b"13.30"))
        with self.assertRaisesRegex(WarehouseError, "staging_mismatch"):
            verified_batch(path, digest, self.roster)
        stage.unlink()
        with self.assertRaisesRegex(WarehouseError, "invalid_acquisition_artifact"):
            verified_batch(path, digest, self.roster)

    def test_incomplete_and_unapproved_are_rejected(self):
        with self.assertRaisesRegex(WarehouseError, "incomplete_acquisition"):
            verified_batch(*capture(self.root, "test-incomplete", incomplete=True), self.roster)
        with self.assertRaisesRegex(WarehouseError, "unapproved_series"):
            verified_batch(
                *capture(self.root, "test-unapproved", [observation()]),
                replace(self.roster, entries={}),
            )

    def test_quarantine_requires_verified_rejection_artifact(self):
        path, digest = capture(self.root, "test-quarantine", [observation("invalid")])
        with self.assertRaisesRegex(WarehouseError, "acquisition_quarantined") as error:
            verified_batch(path, digest, self.roster)
        self.assertEqual(error.exception.rejections[0]["code"], "invalid_measurement")
        rejections = path.parent / "staging" / "rejections.ndjson"
        rejections.chmod(0o600)
        rejections.write_bytes(b"")
        with self.assertRaises(WarehouseError) as error:
            verified_batch(path, digest, self.roster)
        self.assertNotEqual(error.exception.code, "acquisition_quarantined")

    def test_receipt_matches_exact_identity_and_artifact_digests(self):
        first = verified_batch(*capture(self.root, "test-identity", [observation()]), self.roster)
        second = verified_batch(
            *capture(self.root, "test-identity-new", [observation()]), self.roster
        )
        identity = _receipt_identity(first, self.roster)
        newer = _receipt_identity(second, self.roster)
        self.assertEqual(identity[1], newer[1])
        self.assertNotEqual(identity[2:6], newer[2:6])
        conn = Mock()
        fetch = conn.execute.return_value.fetchall
        fetch.return_value = [(*identity, 12, {"initial": 1}, None, None)]
        self.assertEqual(_existing(conn, identity), (12, {"initial": 1}, None, None))
        with self.assertRaisesRegex(WarehouseError, "receipt_identity_conflict"):
            _existing(conn, (*identity[:4], "c" * 64, *identity[5:]))
        fetch.return_value = []
        self.assertIsNone(_existing(conn, newer))
