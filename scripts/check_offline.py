"""Run application and research tests without any source or cloud requests."""

import argparse
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import TestSuite

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = ROOT / "research" / "source-feasibility"
LOCAL_EVIDENCE_TEST = "test_inspect_usgs.InspectionTests.test_recorded_evidence_integrity"


def iter_tests(suite):
    for item in suite:
        if isinstance(item, TestSuite):
            yield from iter_tests(item)
        else:
            yield item


def check_index():
    # -i -c detects tracked files that match the shared ignore rules.
    result = subprocess.run(
        ["git", "ls-files", "-i", "-c", "--exclude-from=.gitignore", "-z"],
        cwd=ROOT,
        check=True,
        stdout=subprocess.PIPE,
    )
    if result.stdout:
        raise SystemExit("Git index contains paths excluded by the repository's evidence policy.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ci",
        action="store_true",
        help="check the index and omit the locally retained evidence test",
    )
    args = parser.parse_args()
    if args.ci:
        check_index()
    sys.path.insert(0, str(ROOT / "src"))
    app = unittest.TestLoader().discover(str(ROOT / "tests" / "unit"))
    research = unittest.TestLoader().discover(str(RESEARCH))
    if args.ci:
        research = TestSuite(t for t in iter_tests(research) if t.id() != LOCAL_EVIDENCE_TEST)
    print(
        f"Application tests: {app.countTestCases()} | Research tests: {research.countTestCases()}",
        flush=True,
    )
    result = unittest.TextTestRunner(verbosity=2).run(TestSuite([app, research]))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
