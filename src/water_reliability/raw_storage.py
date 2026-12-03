"""Private immutable files and canonical JSON for acquisition evidence."""

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,80}")


def sha256(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def encode_json(value) -> bytes:
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode()


def decode_json(body: bytes):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate JSON object key")
        return result

    def invalid(_constant):
        raise ValueError("nonfinite JSON number")

    return json.loads(body.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid)


def safe_id(value: str) -> str:
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError("invalid storage identifier")
    return value


def sync_directory(path: Path) -> None:
    # Windows is used for functional tests. Live execution checks the Linux filesystem.
    if os.name != "nt":
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def directory(path: Path, *, exclusive: bool = False) -> None:
    if path.is_symlink():
        raise ValueError("symlink is not a storage directory")
    if not path.parent.exists():
        directory(path.parent)
    path.mkdir(mode=0o700, exist_ok=not exclusive)
    sync_directory(path.parent)


def put(path: Path, body: bytes) -> None:
    """Fsync bytes, publish via a create-only hard link and fsync the directory."""
    if path.is_symlink():
        raise ValueError("symlink is not an immutable object")
    stream = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".writing-", delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(body)
            stream.flush()
            if os.name != "nt":
                os.fchmod(stream.fileno(), 0o400)
            os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            if path.is_symlink() or path.stat().st_size != len(body) or path.read_bytes() != body:
                raise
    finally:
        temporary.unlink()
    sync_directory(path.parent)


def read_bounded(path: Path, limit: int) -> bytes:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("missing, unsafe or oversized evidence object")
    with path.open("rb") as stream:
        body = stream.read(limit + 1)
    if len(body) > limit:
        raise ValueError("evidence exceeds byte limit")
    return body


def require_linux_storage(path: Path) -> None:
    """Validate the backing mount before any network operation."""
    if os.name != "posix" or not Path("/proc/self/mountinfo").is_file():
        raise ValueError("live acquisition requires Linux-backed storage")
    resolved = path.resolve()
    mounts = []
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        left, right = line.split(" - ", 1)
        mount = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), left.split()[4])
        ancestor = Path(mount)
        if resolved.is_relative_to(ancestor):
            mounts.append((len(ancestor.parts), right.split()[0]))
    filesystem = max(mounts, default=(0, ""))[1]
    if filesystem not in {"ext4", "xfs", "btrfs"}:
        raise ValueError("live raw root must be on ext4, XFS or Btrfs")
    if path.is_symlink() or any(parent.is_symlink() for parent in path.absolute().parents):
        raise ValueError("live raw root must be a private directory")
    if path.exists() and (path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077):
        raise ValueError("live raw root must be owned by the caller with mode 0700")
