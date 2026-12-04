"""Import the pinned genuine pilot once into the Linux-backed raw volume."""

from pathlib import Path
from tempfile import TemporaryDirectory

from water_reliability.warehouse.archived import PILOT_RUN, archived_artifacts


def prepare_archive(raw, directory):
    target = raw / "inputs"
    if target.exists():
        # The runtime re-verifies the roster, manifests, and staged bytes before use.
        archived_artifacts(directory, raw, extract=False)
        return
    with TemporaryDirectory(prefix=".archive-", dir=raw) as scratch:
        work = Path(scratch) / "inputs"
        archived_artifacts(directory, work)
        report = work / "runs" / PILOT_RUN / "pilot-evidence.json"
        (work / "pilot-evidence.json").write_bytes(report.read_bytes())
        work.rename(target)


if __name__ == "__main__":
    prepare_archive(Path("/opt/airflow/gate/raw"), Path("/archives"))
