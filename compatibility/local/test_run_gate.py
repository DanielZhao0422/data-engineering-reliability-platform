"""Exercise command failure reporting without a Docker engine."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import run_gate


class CommandFailureTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        with patch.object(run_gate, "ARTIFACTS", Path(directory.name)):
            self.gate = run_gate.Gate()

    def test_build_failure_preserves_the_root_error_and_redacts_credentials(self):
        secret = self.gate.env["GATE_WAREHOUSE_PASSWORD"]
        output = (
            f"#7 3.984 \x1b[31mERROR: No matching distribution found for parser ({secret})\x1b[0m\n"
            'ERROR: failed to build: failed to solve: process "/bin/bash" exited\n'
        )
        args = [sys.executable, "-c", f"import sys; sys.stdout.write({output!r}); sys.exit(1)"]
        with self.assertRaisesRegex(
            RuntimeError,
            r"Build scratch image failed \(exit 1\)\. ERROR: No matching distribution found for parser "
            r"\(\[redacted\]\) \[command-001.txt\]",
        ):
            self.gate.call(args, operation="Build scratch image")
        record = json.loads((self.gate.path / "report.json").read_bytes())["commands"][0]
        self.assertEqual(record["exit_code"], 1)
        self.assertNotIn(secret, json.dumps(record))
        self.assertNotIn(secret, (self.gate.path / record["output"]).read_text())

    def test_timeout_keeps_partial_output_and_identifies_the_operation(self):
        args = ["docker", "compose", "config", "--quiet"]
        with patch.object(
            run_gate.subprocess,
            "run",
            side_effect=subprocess.TimeoutExpired(args, 1, output=b"Checking configuration"),
        ):
            with self.assertRaisesRegex(
                RuntimeError, r"docker compose config --quiet failed \(TimeoutExpired\)"
            ):
                self.gate.call(args, timeout=1)
        self.assertIn("Checking configuration", (self.gate.path / "command-001.txt").read_text())

    def test_optional_failure_is_recorded_without_raising(self):
        args = [sys.executable, "-c", "raise SystemExit(2)"]
        self.assertEqual(self.gate.call(args, optional=True), "")
        record = self.gate.report["commands"][0]
        self.assertEqual(record["failure_detail"], "No diagnostic output")
        self.assertEqual(record["exit_code"], 2)
