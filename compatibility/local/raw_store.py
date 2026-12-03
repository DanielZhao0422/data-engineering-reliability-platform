"""Small synthetic attempt store. Final names are create-only on a Linux volume."""

import hashlib
import json
import os
import tempfile
from pathlib import Path

RAW = Path("/opt/airflow/gate/raw")
LIMIT = 1024 * 1024


def hash_bytes(body):
    return hashlib.sha256(body).hexdigest()


def sync_directory(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def put(path, body):
    path.parent.mkdir(exist_ok=True)
    sync_directory(path.parent.parent)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(body)
            stream.flush()
            os.fchmod(stream.fileno(), 0o444)
            os.fsync(stream.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                if path.read_bytes() != body:
                    raise
        finally:
            temporary.unlink()
    sync_directory(path.parent)


def complete(directory, pages):
    if sum(map(len, pages)) > LIMIT:
        raise ValueError("fixture exceeds the acquisition budget")
    entries = []
    for ordinal, body in enumerate(pages, 1):
        name = f"page-{ordinal:03}.ndjson"
        put(directory / name, body)
        entries.append({"file": name, "bytes": len(body), "sha256": hash_bytes(body)})
    put(directory / "complete.json", json.dumps(entries, sort_keys=True).encode())


def replay(directory):
    marker = (directory / "complete.json").read_bytes()
    pages = []
    total = 0
    for ordinal, entry in enumerate(json.loads(marker), 1):
        expected_name = f"page-{ordinal:03}.ndjson"
        if entry["file"] != expected_name:
            raise ValueError("unordered manifest")
        path = directory / expected_name
        size = path.stat().st_size
        total += size
        if size != entry["bytes"] or total > LIMIT:
            raise ValueError(f"invalid size for {expected_name}")
        body = path.read_bytes()
        if hash_bytes(body) != entry["sha256"]:
            raise ValueError(f"invalid checksum for {expected_name}")
        pages.append(body)
    return hash_bytes(marker), pages
