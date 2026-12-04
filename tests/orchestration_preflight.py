"""Verify runtime preflight failure reporting without Docker or Airflow."""

import io
import json
import runpy
import sys
import unittest
from contextlib import redirect_stdout
from importlib.metadata import PackageNotFoundError
from unittest.mock import patch

sys.path.insert(0, "tests/unit")
PREPARE = runpy.run_path("orchestration/verification/gate.py")["prepare"]


class PreflightTests(unittest.TestCase):
    def verify_failure(self, lookup, actual):
        output = io.StringIO()
        with (
            patch.dict(PREPARE.__globals__, {"version": lookup}),
            patch("platform.python_version", return_value="3.12.16"),
            redirect_stdout(output),
        ):
            self.assertEqual(PREPARE(), 1)
        records = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(records[2]["operation"], "package:psycopg")
        self.assertEqual(records[2]["actual"], actual)
        self.assertIn("elapsed_seconds", records[-1])

    def test_venv_checks_first_package_without_looking_up_airflow(self):
        def lookup(name):
            if name != "psycopg":
                raise AssertionError(name)
            return "0.0.0"

        self.verify_failure(lookup, "0.0.0")

    def test_missing_venv_distribution_has_structured_diagnostic(self):
        def lookup(name):
            raise PackageNotFoundError(name)

        self.verify_failure(lookup, None)


if __name__ == "__main__":
    unittest.main()
