"""Verify receipt-linked acquisitions and dbt attestations on read-only mounts."""

import csv
import json
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path

from water_reliability.analytics.build import artifact_evidence, evidence_inventory
from water_reliability.analytics.contracts import schemas
from water_reliability.contracts import parse_timestamp
from water_reliability.orchestration.configuration import Runtime
from water_reliability.warehouse.artifacts import verified_batch

RELEASE = "a83eef79-a36f-5471-9acc-69ec56f1c5ff"


def main():
    runtime = Runtime.from_env()
    _, roster = runtime.inputs()
    counts = Counter()
    for row in csv.reader(sys.stdin):
        path, manifest, processing, records, execution, batch, series, start, end, key_sha = row
        relative = Path(path)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("invalid_receipt_path")
        proof = verified_batch(runtime.raw / "historical" / relative, manifest, roster)
        retained_keys = ",".join(
            f"{stamp.timestamp():.6f}" for stamp in sorted(r[0] for r in proof.rows)
        )
        if (
            proof.processing_sha != processing
            or len(proof.rows) != int(records)
            or proof.context["execution_id"] != execution
            or proof.context["batch_id"] != batch
            or proof.manifest["series"]["series_id"] != series
            or [parse_timestamp(stamp).timestamp() for stamp in proof.manifest["window"]]
            != [int(start), int(end)]
            or sha256(retained_keys.encode()).hexdigest() != key_sha
        ):
            raise ValueError("receipt_artifact_mismatch")
        counts["manifests"] += 1
        counts["records"] += len(proof.rows)
        counts["sources"] += len(proof.sources)
        counts["requests"] += proof.manifest["requests"]
        counts["retries"] += proof.manifest["retries"]
        counts["payload_bytes"] += proof.manifest["downloaded_bytes"]
    if counts["manifests"] != 900:
        raise ValueError("historical_manifest_count")
    directory = runtime.evidence / RELEASE.replace("-", "")
    print(json.dumps({"captures": counts, "dbt_artifacts": evidence_inventory(directory)}))
    for phase in ("run", "test"):
        manifest = json.loads((directory / phase / "manifest.json").read_bytes())
        results = json.loads((directory / phase / "run_results.json").read_bytes())
        evidence = artifact_evidence(manifest, results, phase, schemas(RELEASE)[1])
        evidence["results"] = dict(Counter(evidence["results"].values()))
        print(json.dumps({phase: evidence}))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as error:
        sys.exit(f"Audit failed ({getattr(error, 'code', type(error).__name__)}).")
