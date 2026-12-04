"""Execute one persisted workflow stage using existing source and database contracts."""

from contextlib import closing
from datetime import timedelta

from ..acquisition import acquire_batch, batch_folder, export_replay, replay_manifest
from ..analytics.build import build
from ..analytics.contracts import DBT_PROJECT, Scope, project_digest
from ..analytics.release import change_release, current, validate
from ..analytics.snapshot import freeze
from ..contracts import parse_timestamp, utc_text
from ..raw_storage import decode_json, read_bounded, sha256
from ..request_guard import RequestBudget
from ..transport import BoundedClient
from ..warehouse.archived import PILOT_MANIFESTS
from ..warehouse.artifacts import WarehouseError, verified_batch
from ..warehouse.loader import checkpoints, load
from .planning import recurring_group, restore_batch
from .quota import DurableQuota
from .state import child


def confined(root, reference):
    candidate = root / reference
    resolved = candidate.resolve()
    if candidate.is_symlink() or not resolved.is_relative_to(root.resolve()):
        raise WarehouseError("unsafe_manifest_reference")
    return resolved


def archive_plan(root, roster, cutoff):
    index = decode_json(read_bounded(root / "pilot-evidence.json", 64 * 1024))
    if index["roster_sha256"] != roster.digest or len(index["batches"]) != 2:
        raise WarehouseError("archive_roster_mismatch")
    batches = []
    for entry in index["batches"]:
        path = confined(root, entry["manifest"])
        raw = read_bounded(path, 512 * 1024)
        manifest = decode_json(raw)
        if (
            sha256(raw) != entry["manifest_sha256"]
            or entry["manifest_sha256"] != PILOT_MANIFESTS.get(entry["series_id"])
            or manifest["batch_id"] != entry["batch_id"]
        ):
            raise WarehouseError("archive_manifest_mismatch")
        batches.append(
            {
                "batch_id": manifest["batch_id"],
                "series_id": entry["series_id"],
                "required": True,
                "window": manifest["window"],
                "path": entry["manifest"],
                "manifest_sha256": entry["manifest_sha256"],
            }
        )
    window = batches[0]["window"]
    if (
        len({b["series_id"] for b in batches}) != 2
        or any(b["window"] != window or b["series_id"] not in roster.entries for b in batches)
        or cutoff != parse_timestamp(window[1])
    ):
        raise WarehouseError("archive_scope_mismatch")
    return {
        "window": window,
        "series": sorted(b["series_id"] for b in batches),
        "batches": batches,
        "remaining_seconds": 0,
    }


def complete_group(plan, outcomes):
    if any(
        outcomes.get(batch["batch_id"], {}).get("status") not in {"applied", "replayed"}
        for batch in plan["batches"]
        if batch["required"]
    ):
        raise WarehouseError("required_load_group_incomplete")


class Workflow:
    def __init__(self, database, runtime, state, attempt):
        self.database = database
        self.runtime = runtime
        self.state = state
        self.attempt = attempt
        self.settings, self.roster = runtime.inputs()

    @property
    def dbt_project(self):
        return DBT_PROJECT

    def run(self, step):
        previous = self.state.get(step)
        if previous is not None:
            return previous
        if step != "plan":
            plan = self.state.require("plan")
            if not plan["batches"] and not plan.get("recover_publication"):
                return {"status": "no_work"}
        return getattr(self, step)()

    def plan(self):
        if self.runtime.mode == "archive":
            result = archive_plan(self.runtime.archive_root, self.roster, self.state.cutoff)
        else:
            with closing(self.database.connect("water_ingest")) as conn:
                positions = checkpoints(conn, self.roster)
                anchors = dict(
                    conn.execute(
                        "SELECT series_id, anchor FROM water_ops.checkpoint WHERE roster_sha = %s",
                        (self.roster.digest,),
                    ).fetchall()
                )
            result = recurring_group(
                self.settings.acquisition,
                tuple(self.roster.entries),
                self.state.cutoff,
                {series: parse_timestamp(until) for series, until in positions.items()},
                anchors=anchors,
            )
            if not result["batches"]:
                result = self.recoverable_window(result, anchors)
        return {**result, "roster_sha256": self.roster.digest}

    def recoverable_window(self, plan, anchors):
        cutoff = self.state.cutoff
        with closing(self.database.connect("water_reader")) as conn:
            pinned = current(conn)
        start = max(max(anchors.values()), cutoff - timedelta(hours=1))
        if pinned:
            start = max(start, parse_timestamp(pinned["published_through"]))
        if start >= cutoff:
            return plan
        return {
            **plan,
            "recover_publication": True,
            "window": [utc_text(start), utc_text(cutoff)],
        }

    def capture(self, item, budget):
        batch = restore_batch(item, parse_timestamp)
        root = self.runtime.raw
        # Check every prior ID for a durable terminal marker before a new dispatch.
        for attempt in range(1, self.attempt + 1):
            execution = child(self.state.identity, f"{batch.batch_id}:capture:{attempt}").hex
            folder = batch_folder(root, execution, batch)
            for name in ("complete.json", "incomplete.json"):
                path = folder / name
                if path.exists():
                    return self.capture_record(root, path)
        if folder.exists():
            raise WarehouseError("capture_worker_interrupted")
        settings = self.settings.acquisition
        client = BoundedClient(
            self.runtime.transport(settings),
            budget,
            duration=60,
            request_timeout=settings.request_timeout_seconds,
            retries=settings.max_retries,
            quota=DurableQuota(lambda: self.database.connect("water_orchestrate"), execution),
        )
        path = acquire_batch(
            root,
            execution,
            batch,
            self.roster.entries[batch.series_id],
            client,
            page_size=settings.page_size,
            max_pages=4,
        )
        return self.capture_record(root, path)

    @staticmethod
    def capture_record(root, path):
        raw = read_bounded(path, 512 * 1024)
        manifest = decode_json(raw)
        result = {
            key: manifest[key]
            for key in (
                "execution_id",
                "batch_id",
                "status",
                "failure",
                "requests",
                "retries",
                "downloaded_bytes",
                "features",
            )
        }
        return {**result, "path": path.relative_to(root).as_posix(), "manifest_sha256": sha256(raw)}

    def acquire(self):
        batches = self.state.require("plan")["batches"]
        if self.runtime.mode == "archive":
            return {
                item["batch_id"]: {
                    "path": item["path"],
                    "status": "complete",
                    "manifest_sha256": item["manifest_sha256"],
                    "requests": 0,
                }
                for item in batches
            }
        settings = self.settings.acquisition
        budget = RequestBudget(settings.max_requests, settings.max_download_bytes)
        return {item["batch_id"]: self.capture(item, budget) for item in batches}

    def verify(self):
        plan = self.state.require("plan")
        root = self.runtime.archive_root if self.runtime.mode == "archive" else self.runtime.raw
        results = {}
        for item in plan["batches"]:
            key = item["batch_id"]
            artifact = self.state.require("acquire")[key]
            if artifact["status"] != "complete":
                results[key] = {"status": "incomplete", "reason": artifact.get("failure")}
                continue
            path = confined(root, artifact["path"])
            try:
                if sha256(read_bounded(path, 512 * 1024)) != artifact["manifest_sha256"]:
                    raise WarehouseError("manifest_digest_mismatch")
                if self.runtime.mode != "archive":
                    replay = replay_manifest(path)
                    export_replay(replay, path.parent / "staging")
                    if not replay["warehouse_eligible"]:
                        results[key] = {
                            "status": "rejected",
                            "reason": "quarantined_observations",
                            "counts": replay["counts"],
                        }
                        continue
                verified = verified_batch(path, artifact["manifest_sha256"], self.roster)
                if (
                    verified.context["batch_id"] != key
                    or verified.manifest["window"] != item["window"]
                    or verified.manifest["series"]["series_id"] != item["series_id"]
                ):
                    raise WarehouseError("batch_identity_conflict")
            except WarehouseError as error:
                results[key] = {"status": "rejected", "reason": error.code}
            except (ValueError, OSError):
                results[key] = {"status": "rejected", "reason": "invalid_raw_artifact"}
            else:
                results[key] = {"status": "eligible", "path": artifact["path"], **verified.context}
        return results

    def reconcile(self):
        plan = self.state.require("plan")
        verified = self.state.require("verify")
        root = self.runtime.archive_root if self.runtime.mode == "archive" else self.runtime.raw
        outcomes = {}
        for item in plan["batches"]:
            key = item["batch_id"]
            info = verified[key]
            if info["status"] != "eligible":
                outcomes[key] = info
                continue
            load_intent = f"receipt:{key}"
            result = self.state.get(load_intent)
            if result is None:
                result = load(
                    lambda: self.database.connect("water_ingest"),
                    confined(root, info["path"]),
                    info["manifest_sha256"],
                    self.roster,
                )
                if result["status"] in {"applied", "replayed"}:
                    self.state.remember(load_intent, result)
                else:
                    self.state.remember(f"load:{key}:{self.attempt}", result)
                    if item["required"] and result["status"] in {"busy", "commit_unknown"}:
                        reason = (
                            "warehouse_busy" if result["status"] == "busy" else "commit_unknown"
                        )
                        raise WarehouseError(reason)
                    if item["required"] and result["status"] == "rolled_back":
                        raise WarehouseError(result["reason"])
            outcomes[key] = result
        complete_group(plan, outcomes)
        return {"status": "committed", "loads": outcomes}

    def freeze_candidate(self, name):
        plan = self.state.require("plan")
        loads = self.state.require("reconcile")["loads"]
        complete_group(plan, loads)
        if plan["roster_sha256"] != self.roster.digest:
            raise WarehouseError("workflow_roster_changed")
        intent = self.state.get(name)
        if intent is None:
            now = self.state.conn.execute("SELECT clock_timestamp()").fetchone()[0]
            intent = self.state.remember(
                name,
                {
                    "candidate_id": str(child(self.state.identity, name)),
                    "as_of": utc_text(now),
                    "operations_start": utc_text(now - timedelta(days=1)),
                },
            )
        scope = Scope.parse(
            self.roster.digest,
            *plan["window"],
            intent["as_of"],
            intent["operations_start"],
            required_series=plan["series"],
        )
        with closing(self.database.connect("water_freeze")) as conn:
            return freeze(
                conn, intent["candidate_id"], scope, digest=project_digest(self.dbt_project)
            )

    def freeze(self):
        return self.freeze_candidate("freeze_intent")

    def build(self):
        candidate = self.state.require("freeze")["candidate_id"]
        with closing(self.database.connect("water_publish")) as conn:
            state, failure = conn.execute(
                "SELECT state, failure FROM analytics_ops.candidate WHERE candidate_id = %s",
                (candidate,),
            ).fetchone()
            if state in {"built", "validated", "published"}:
                return {"candidate_id": candidate, "state": state, "recovered": True}
            if state == "building":
                # The stopped worker must be confirmed before the operator abandons this UUID.
                raise WarehouseError("previous_builder_unconfirmed")
            if state == "rejected":
                raise WarehouseError(failure)
            result = build(
                conn, self.database, candidate, self.runtime.evidence, project=self.dbt_project
            )
        return {"candidate_id": candidate, "state": result["state"], "dbt": result["dbt"]}

    def seal(self):
        candidate = self.state.require("build")["candidate_id"]
        with closing(self.database.connect("water_publish")) as conn:
            return validate(conn, candidate, self.runtime.evidence)

    def publish(self):
        candidate = self.state.require("seal")["candidate_id"]
        operation = child(self.state.identity, "publish")
        with closing(self.database.connect("water_publish")) as conn:
            return change_release(conn, operation, candidate)

    def report(self):
        receipt = self.state.require("publish")
        with closing(self.database.connect("water_reader")) as conn:
            pointer = current(conn)
        return {
            "status": "published",
            "release_id": receipt["release_id"],
            "epoch": receipt["epoch"],
            "generation": receipt["generation"],
            "published_through": receipt["published_through"],
            "current_release_id": pointer["release_id"],
            "remaining_seconds": self.state.require("plan")["remaining_seconds"],
        }
