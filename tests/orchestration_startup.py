"""Offline regressions for credential bootstrap and Airflow startup wiring."""

import json
import os
import runpy
import stat
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

API_PATH = Path("orchestration/local/api_start.py")
API = runpy.run_path(str(API_PATH))


class CredentialSeedTests(unittest.TestCase):
    def test_read_only_seed_stays_unchanged_and_runtime_accepts_write_modes(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            seed = root / "seed.json"
            content = {"water-admin": "a" * 48}
            seed.write_text(json.dumps(content), encoding="utf-8")
            seed.chmod(stat.S_IREAD)
            original = seed.read_bytes()
            try:
                runtime = API["prepare_password_file"](seed, root)
                with runtime.open("a+", encoding="utf-8") as stream:
                    stream.seek(0)
                    self.assertEqual(json.load(stream), content)
                with runtime.open("r+", encoding="utf-8") as stream:
                    self.assertEqual(json.load(stream), content)
                self.assertEqual(seed.read_bytes(), original)
                self.assertNotEqual(runtime, seed)
                if os.name == "posix":
                    self.assertEqual(stat.S_IMODE(runtime.stat().st_mode), 0o600)
                    self.assertEqual(stat.S_IMODE(runtime.parent.stat().st_mode), 0o700)
            finally:
                seed.chmod(stat.S_IREAD | stat.S_IWRITE)

    def test_invalid_credentials_are_refused_before_creating_runtime_file(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            seed = root / "seed.json"
            for value in ({}, {"water-admin": ""}, {"water-admin": "x" * 48}, ["water-admin"]):
                with self.subTest(value_type=type(value)):
                    seed.write_text(json.dumps(value), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "invalid local UI credential seed"):
                        API["prepare_password_file"](seed, root)
            self.assertEqual(list(root.iterdir()), [seed])

    def test_bootstrap_execs_api_with_private_runtime_path(self):
        with (
            patch.dict(
                API["main"].__globals__,
                {"prepare_password_file": lambda _: Path("/private/runtime.json")},
            ),
            patch.dict(os.environ),
            patch("os.execvp") as execute,
        ):
            API["main"]()
            self.assertEqual(
                Path(os.environ["AIRFLOW__CORE__SIMPLE_AUTH_MANAGER_PASSWORDS_FILE"]),
                Path("/private/runtime.json"),
            )
        execute.assert_called_once_with("airflow", ["airflow", "api-server", "--workers", "1"])


class StartupWiringTests(unittest.TestCase):
    def test_airflow_safe_mode_can_find_both_dag_files(self):
        for name in (
            "orchestration/dags/water_pipeline.py",
            "orchestration/verification/gate_dag.py",
        ):
            with self.subTest(name=name):
                source = Path(name).read_bytes().lower()
                self.assertIn(b"airflow", source)
                self.assertIn(b"dag", source)
        production = Path("orchestration/dags/water_pipeline.py").read_bytes()
        self.assertIn(b"auto_register=False", production)

    def test_compose_keeps_auth_and_read_only_seed_with_api_launcher(self):
        compose = Path("orchestration/local/compose.yaml").read_text(encoding="utf-8")
        self.assertIn('SIMPLE_AUTH_MANAGER_ALL_ADMINS: "false"', compose)
        self.assertIn("/run/water/ui-passwords.json:ro", compose)
        self.assertIn('command: ["python", "/repo/api_start.py"]', compose)
        self.assertNotIn("ports:", compose)


if __name__ == "__main__":
    unittest.main()
