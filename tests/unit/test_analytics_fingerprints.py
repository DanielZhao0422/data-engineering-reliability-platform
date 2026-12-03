"""Offline routing checks for the analytical gate's persistence inventory."""

import importlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch
from uuid import UUID

from water_reliability.analytics.contracts import MODELS, schemas
from water_reliability.analytics.snapshot import INPUTS
from water_reliability.warehouse.artifacts import WarehouseError


class FingerprintRoutingTests(unittest.TestCase):
    def setUp(self):
        scripts = Path(__file__).resolve().parents[2] / "scripts"
        with patch.object(sys, "path", [str(scripts), *sys.path]):
            self.module = importlib.import_module("analytics_gate")
        self.gate = self.module.AnalyticalGate(Path("."), Path("."))
        self.candidates = [
            (UUID("10000000-0000-4000-8000-000000000001"), "published"),
            (UUID("10000000-0000-4000-8000-000000000002"), "validated"),
            (UUID("10000000-0000-4000-8000-000000000003"), "rejected"),
        ]
        self.connections = {}
        for attr in ("genuine", "synthetic"):
            database = Mock()
            database.name = attr
            self.connections[database] = {"water_owner": Mock(), "water_publish": Mock()}
            database.connect.side_effect = self.connections[database].__getitem__
            self.connections[database]["water_owner"].execute.return_value.fetchall.return_value = (
                self.candidates if attr == "genuine" else []
            )
            setattr(self.gate, attr, database)
        self.pg = SimpleNamespace(
            sql=SimpleNamespace(Identifier=lambda *parts: parts), Error=FakeError
        )

    def test_private_relations_use_publisher_in_both_fingerprint_passes(self):
        def fingerprint(conn, relation):
            database = self.gate.genuine
            role = "water_owner" if relation[0] == "analytics_ops" else "water_publish"
            self.assertTrue(
                conn is self.connections[database][role]
                or conn is self.connections[self.gate.synthetic][role]
            )
            return {"rows": 1, "sha256": ".".join(relation)}

        with (
            patch.dict(sys.modules, {"psycopg": self.pg}),
            patch.object(self.module, "fingerprint", side_effect=fingerprint),
        ):
            before = self.gate.fingerprints()
            self.assertEqual(before, self.gate.fingerprints())
        fixed = {
            f"analytics_ops.{name}"
            for name in (
                "schema_migration",
                "candidate",
                "release",
                "release_row",
                "validated_row",
                "publication",
                "publication_receipt",
            )
        }
        expected = fixed.copy()
        for candidate, state in self.candidates:
            frozen, output = schemas(candidate)
            expected.update(f"{frozen}.{name}" for name in ("context", *INPUTS))
            if state != "rejected":
                expected.update(f"{output}.{name}" for name in MODELS)
        self.assertEqual(set(before["genuine"]), expected)
        self.assertEqual(set(before["synthetic"]), fixed)
        for database in self.connections:
            self.assertEqual(
                database.connect.call_args_list,
                [call("water_owner"), call("water_publish")] * 2,
            )

    def test_read_failure_names_role_relation_and_sqlstate(self):
        frozen, _ = schemas(self.candidates[0][0])

        def fingerprint(conn, relation):
            if relation == (frozen, "context"):
                raise FakeError("unfiltered message must not appear")
            return {}

        with (
            patch.dict(sys.modules, {"psycopg": self.pg}),
            patch.object(self.module, "fingerprint", side_effect=fingerprint),
            self.assertRaises(WarehouseError) as failure,
        ):
            self.gate.fingerprints()
        self.assertEqual(
            failure.exception.code, f"fingerprint_read_failed:water_publish:{frozen}.context:42501"
        )


class FakeError(Exception):
    sqlstate = "42501"
