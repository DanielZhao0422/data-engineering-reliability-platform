"""Initialize Airflow's writable password file from a read-only private seed."""

import json
import os
import re
import sys
from pathlib import Path
from tempfile import mkdtemp


def prepare_password_file(seed, directory=None):
    # SimpleAuthManager opens this file in a+ at startup and r+ at login.
    passwords = json.loads(seed.read_bytes())
    if (
        not isinstance(passwords, dict)
        or set(passwords) != {"water-admin"}
        or not isinstance(passwords["water-admin"], str)
        or not re.fullmatch(r"[0-9a-f]{48}", passwords["water-admin"])
    ):
        raise ValueError("invalid local UI credential seed")
    runtime_dir = Path(mkdtemp(prefix="water-airflow-auth-", dir=directory))
    runtime_file = runtime_dir / "ui-passwords.json"
    descriptor = os.open(runtime_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(passwords, stream)
    return runtime_file


def main():
    try:
        password_file = prepare_password_file(Path("/run/water/ui-passwords.json"))
    except (OSError, ValueError):
        print("Airflow API credential setup failed. Check the private seed mount.", file=sys.stderr)
        return 1
    os.environ["AIRFLOW__CORE__SIMPLE_AUTH_MANAGER_PASSWORDS_FILE"] = str(password_file)
    os.execvp("airflow", ["airflow", "api-server", "--workers", "1"])


if __name__ == "__main__":
    raise SystemExit(main())
