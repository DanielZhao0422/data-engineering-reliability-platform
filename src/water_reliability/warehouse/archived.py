"""Check and extract the two accepted, bounded archive inputs."""

import shutil
import tarfile
from pathlib import PurePosixPath

from ..raw_storage import read_bounded, sha256
from .artifacts import WarehouseError

ROSTER_RUN = "20261203T104331Z-4b57f589f8f6"
PILOT_RUN = "20261203T105152Z-98ffcaaa6c25"
ARCHIVES = {
    ROSTER_RUN: "62958f79a93241016803338cbe52c98457fe0da9a5dbab8e0234d1b44d32c8dd",
    PILOT_RUN: "d07722677d40a5cadca7901d0bc0de1fa66d50a74f4a10799352908984865829",
}
PILOT_MANIFESTS = {
    "45679625c808404186ccc40c5272725b": "6fb6b9ebdcfa1e68656840e6253c273b6abc8a7e7aab4e1a1eda8cbdd09dc4a9",
    "cb4b2f6c17dd434c8f88b0cf7e998e77": "a34db35fa777fdddf0b37374fd7ae9c074640e96ec6750ab8c0fb47bd0cc9737",
}


def archived_artifacts(directory, target, *, extract=True):
    for run, expected in ARCHIVES.items():
        archive = directory / f"{run}.tar.gz"
        if sha256(read_bounded(archive, 1024 * 1024)) != expected:
            raise WarehouseError("validation_archive_digest_mismatch")
        with tarfile.open(archive) as stream:
            names = set()
            for member in stream:
                path = PurePosixPath(member.name)
                if (
                    path.parts[:2] not in {("runs", run), ("usgs", run)}
                    or ".." in path.parts
                    or path in names
                    or not (member.isdir() or member.isfile())
                    or member.size > 256 * 1024
                ):
                    raise WarehouseError("validation_archive_path_invalid")
                names.add(path)
                if extract and member.isfile() and (run == PILOT_RUN or path.parts[0] == "runs"):
                    out = target.joinpath(*path.parts)
                    out.parent.mkdir(parents=True, exist_ok=True)
                    with stream.extractfile(member) as content, out.open("xb") as destination:
                        shutil.copyfileobj(content, destination)
    return target / "runs" / ROSTER_RUN / "roster-evidence.json"
