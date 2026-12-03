"""Owner entry point. Run under Ubuntu WSL with its Docker CLI."""

import argparse
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic, sleep

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ARTIFACTS = ROOT / "artifacts" / "local-compatibility"
PREFIX = "water-compat-"
PROJECT_PATTERN = re.compile(r"water-compat-\d{8}t\d{6}z-[a-f0-9]{8}\Z")
POSTGRES = "docker.io/library/postgres:17.12-bookworm"
AIRFLOW = "docker.io/apache/airflow:3.4.0-python3.12"
DAG = "synthetic_compatibility"
TASKS = ("prepare", "validate_raw", "reconcile", "build_candidate", "quality", "publish", "report")
SCENARIOS = {
    "runtime": "Linux amd64 engine, Compose, official pinned images and Linux package resolution",
    "database": "healthy PostgreSQL and separate low-privilege warehouse and Airflow identities",
    "regression_linux": "CI-mode application and research regressions in Linux Python 3.12",
    "bootstrap": "raw invariants, exact SQL results, rollback, receipts, advisory locks, dbt R1",
    "scheduler_busy": "scheduler attempts warehouse admission and blocks publication when busy",
    "scheduler_quality": "dbt candidate materializes, injected quality failure preserves R1",
    "scheduler_recovery": "new scheduler run promotes a validated R2 with rollback and pinned reads",
    "restart": "new containers on existing volumes retain warehouse, raw and Airflow run state",
    "backup_restore": "database restore in a distinct database and checksum-verified raw restore",
}


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def failure_detail(output):
    lines = [
        re.sub(r"^(?:#\d+\s+(?:\d+(?:\.\d+)?\s+)?|\d+\.\d+\s+)", "", line).strip()
        for line in re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", output).splitlines()
        if line.strip()
    ]
    for line in lines:
        if line.startswith(("ERROR:", "FATAL:")) and not line.startswith("ERROR: failed to build:"):
            return line[:320]
    return lines[-1][:320] if lines else "No diagnostic output"


class Gate:
    def __init__(self):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dt%H%M%Sz")
        self.project = PREFIX + stamp + "-" + secrets.token_hex(4)
        self.path = ARTIFACTS / self.project
        self.path.mkdir(parents=True)
        self.env = dict(os.environ)
        self.env.update(
            {
                key: secrets.token_hex(24)
                for key in (
                    "GATE_JWT",
                    "GATE_POSTGRES_PASSWORD",
                    "GATE_AIRFLOW_PASSWORD",
                    "GATE_WAREHOUSE_PASSWORD",
                )
            }
        )
        self.secret_values = [
            self.env[key]
            for key in (
                "GATE_JWT",
                "GATE_POSTGRES_PASSWORD",
                "GATE_AIRFLOW_PASSWORD",
                "GATE_WAREHOUSE_PASSWORD",
            )
        ]
        self.env["GATE_IMAGE"] = self.project + ":gate"
        self.compose = [
            "docker",
            "compose",
            "--project-name",
            self.project,
            "-f",
            str(HERE / "compose.yaml"),
        ]
        self.deadline = None
        self.started_services = False
        self.stage = "runtime"
        self.report = dict(
            run_id=self.project,
            started_utc=utc(),
            completed_utc=None,
            status="unexecuted",
            scenarios={
                name: dict(expected=expected, status="unexecuted")
                for name, expected in SCENARIOS.items()
            },
            checks=[],
            commands=[],
            images={},
            cleanup={"status": "unexecuted"},
        )
        self.save()

    def save(self):
        temp = self.path / "report.tmp"
        temp.write_text(json.dumps(self.report, indent=2) + "\n", encoding="utf-8")
        temp.replace(self.path / "report.json")

    def redact(self, output):
        for secret in self.secret_values:
            output = output.replace(secret, "[redacted]")
        return re.sub(
            r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", "[redacted JWT]", output
        )

    def call(self, args, *, timeout=60, optional=False, capture=True, operation=None):
        if self.deadline is not None:
            timeout = min(timeout, max(1, self.deadline - monotonic()))
        index = len(self.report["commands"]) + 1
        record = {"args": self.redact(json.dumps(args)), "started_utc": utc(), "status": "running"}
        record["args"] = json.loads(record["args"])
        self.report["commands"].append(record)
        self.save()
        try:
            result = subprocess.run(
                args,
                cwd=ROOT,
                env=self.env,
                timeout=timeout,
                stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                stderr=subprocess.STDOUT,
            )
            output = self.redact((result.stdout or b"").decode("utf-8", "replace"))
            record.update(
                exit_code=result.returncode, status="pass" if result.returncode == 0 else "fail"
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            partial = getattr(error, "stdout", None) or b""
            output = self.redact(partial.decode("utf-8", "replace") + "\n" + str(error))
            record.update(status="fail", error=type(error).__name__)
        if record["status"] == "fail":
            record["failure_detail"] = failure_detail(output)
        record["completed_utc"] = utc()
        if output:
            filename = f"command-{index:03}.txt"
            (self.path / filename).write_text(output, encoding="utf-8")
            record["output"] = filename
            for line in output.splitlines():
                if line.startswith("GATE "):
                    self.report["checks"].append(json.loads(line[5:]))
        self.save()
        if record["status"] == "fail" and not optional:
            label = operation or shlex.join(record["args"])[:180]
            outcome = f"exit {record['exit_code']}" if "exit_code" in record else record["error"]
            raise RuntimeError(
                f"{label} failed ({outcome}). {record['failure_detail']} "
                f"[{record.get('output', 'report.json')}]"
            )
        return output.strip()

    def dc(self, *args, **kwargs):
        return self.call([*self.compose, *args], **kwargs)

    def worker(self, *args, **kwargs):
        return self.dc("exec", "-T", "scheduler", *args, **kwargs)

    def gate(self, command):
        self.worker("/opt/airflow/gate-venv/bin/python", "/opt/gate/gate.py", command, timeout=600)

    def complete(self, actual):
        self.report["scenarios"][self.stage].update(
            status="pass", actual=actual, completed_utc=utc()
        )
        self.save()
        print(f"PASS {self.stage}", flush=True)

    def check(self, name, actual, expected):
        self.report["checks"].append(
            dict(
                scenario=name,
                status="pass" if actual == expected else "fail",
                actual=actual,
                expected=expected,
            )
        )
        self.save()
        if actual != expected:
            raise AssertionError(name)

    def prepare_runtime(self):
        if sys.platform != "linux":
            raise RuntimeError("Use Ubuntu through WSL or a Linux shell with Docker")
        if not Path("/dev/null").exists() or not shutil.which("docker"):
            raise RuntimeError("Docker CLI unavailable")
        engine = self.call(["docker", "info", "--format", "{{.OSType}}/{{.Architecture}}"])
        self.check("engine platform", "linux/x86_64" in engine.splitlines(), True)
        self.call(["docker", "version"])
        self.call(["docker", "compose", "version"])
        self.call(["docker", "system", "df"], timeout=30, optional=True)
        free = shutil.disk_usage(ROOT).free
        self.report["host_project_disk_free_bytes_at_start"] = free
        if free < 15 * 1024**3:
            raise RuntimeError("Less than 15 GiB available on the project filesystem")
        for label, tag in (("postgres", POSTGRES), ("airflow", AIRFLOW)):
            self.call(["docker", "pull", "--platform", "linux/amd64", tag], timeout=600)
            info = self.image(tag)
            if not info["repo_digests"]:
                raise RuntimeError(f"Missing registry digest for {tag}")
            self.report["images"][label] = {"tag": tag, **info}
            self.save()
        self.env["GATE_POSTGRES"] = self.report["images"]["postgres"]["repo_digests"][0]
        base = self.report["images"]["airflow"]["repo_digests"][0]
        self.dc("config", "--quiet")
        self.dc("config", "--services")
        self.call(
            [
                "docker",
                "build",
                "--platform",
                "linux/amd64",
                "--build-arg",
                f"AIRFLOW_BASE={base}",
                "-t",
                self.env["GATE_IMAGE"],
                str(HERE),
            ],
            timeout=900,
            operation="Build the scratch Airflow/dbt image",
        )
        self.report["images"]["gate"] = {
            "tag": self.env["GATE_IMAGE"],
            **self.image(self.env["GATE_IMAGE"]),
        }
        self.deadline = monotonic() + 45 * 60

    def image(self, tag):
        output = self.call(
            [
                "docker",
                "image",
                "inspect",
                "--format",
                "{{json .Id}} {{json .RepoDigests}} {{json .Architecture}} {{json .Size}}",
                tag,
            ]
        )
        decoder = json.JSONDecoder()
        data = []
        for _ in range(4):
            field, end = decoder.raw_decode(output)
            data.append(field)
            output = output[end:].lstrip()
        return dict(zip(("id", "repo_digests", "architecture", "size_bytes"), data, strict=True))

    def start(self):
        self.started_services = True
        self.dc(
            "up",
            "-d",
            "--no-build",
            "--pull",
            "never",
            "--wait",
            "--wait-timeout",
            "130",
            "postgres",
            timeout=150,
        )
        self.dc("run", "--rm", "--no-deps", "scheduler", "db", "migrate", timeout=180)
        self.start_airflow()

    def start_airflow(self):
        self.dc(
            "up",
            "-d",
            "--no-build",
            "--pull",
            "never",
            "--wait",
            "--wait-timeout",
            "200",
            "api",
            "processor",
            "scheduler",
            timeout=220,
        )
        self.service_status()

    def service_status(self):
        self.dc("ps", "--all", "--format", "json")
        self.call(
            [
                "docker",
                "stats",
                "--no-stream",
                "--format",
                "{{json .}}",
                *self.dc("ps", "--quiet").splitlines(),
            ],
            timeout=20,
            optional=True,
        )
        for service in ("postgres", "api", "processor", "scheduler"):
            self.dc(
                "exec",
                "-T",
                service,
                "cat",
                "/sys/fs/cgroup/memory.peak",
                timeout=10,
                optional=True,
            )

    def versions(self):
        self.worker("python", "--version")
        self.worker("airflow", "version")
        executor = self.worker("airflow", "config", "get-value", "core", "executor")
        self.check("configured executor", executor.splitlines()[-1], "LocalExecutor")
        self.worker("python", "-m", "pip", "check")
        self.worker("python", "-m", "pip", "freeze")
        self.worker("/opt/airflow/gate-venv/bin/python", "-m", "pip", "check")
        self.worker("/opt/airflow/gate-venv/bin/python", "-m", "pip", "freeze")
        self.worker("/opt/airflow/gate-venv/bin/dbt", "--version")
        self.dc(
            "cp",
            "scheduler:/opt/airflow/gate-resolution.json",
            str(self.path / "package-resolution.json"),
        )
        self.dc("exec", "-T", "postgres", "postgres", "--version")

    def metadata(self, query):
        return self.dc(
            "exec",
            "-T",
            "postgres",
            "bash",
            "-ec",
            'PGPASSWORD="$GATE_AIRFLOW_PASSWORD" psql -XAt -v ON_ERROR_STOP=1 '
            '-h 127.0.0.1 -U airflow -d airflow -c "$1"',
            "metadata",
            query,
        )

    def wait_for(self, probe, expected, timeout):
        end = monotonic() + timeout
        while monotonic() < end:
            value = probe()
            if value == expected:
                return
            sleep(5)
        self.check("bounded wait", value, expected)

    def dag_ready(self):
        self.wait_for(
            lambda: self.metadata(
                "SELECT dag_id FROM dag WHERE dag_id = 'synthetic_compatibility'"
            ),
            DAG,
            90,
        )
        self.worker("airflow", "dags", "list-import-errors", "-o", "json")
        self.check("Airflow import errors", self.metadata("SELECT count(*) FROM import_error"), "0")
        self.worker("airflow", "dags", "unpause", DAG)
        self.check(
            "Airflow role separation",
            self.metadata(
                "SELECT has_database_privilege(current_user, 'warehouse', 'CONNECT'), rolsuper, rolcreatedb "
                "FROM pg_roles WHERE rolname=current_user"
            ),
            "f|f|f",
        )

    def run_dag(self, run, release, expected):
        self.worker(
            "airflow",
            "dags",
            "trigger",
            DAG,
            "--run-id",
            run,
            "--conf",
            json.dumps({"release": release}),
        )
        self.wait_for(
            lambda: self.metadata(
                f"SELECT state FROM dag_run WHERE dag_id = '{DAG}' AND run_id = '{run}'"
            ),
            expected,
            420,
        )
        states = self.task_states(run)
        if run == "busy":
            wanted = (
                "success",
                "success",
                "failed",
                "upstream_failed",
                "upstream_failed",
                "upstream_failed",
                "upstream_failed",
            )
        elif run == "bad":
            wanted = (
                "success",
                "success",
                "success",
                "success",
                "failed",
                "upstream_failed",
                "upstream_failed",
            )
        else:
            wanted = ("success",) * len(TASKS)
        self.check(f"{run} task states", states, dict(zip(TASKS, wanted, strict=True)))
        if run == "recovered":
            checks = [
                "SELECT (SELECT end_date FROM task_instance WHERE dag_id = ti.dag_id "
                f"AND run_id = ti.run_id AND task_id = '{before}') <= ti.start_date "
                f"FROM task_instance ti WHERE ti.dag_id = '{DAG}' AND run_id = '{run}' AND task_id = '{after}'"
                for before, after in zip(TASKS, TASKS[1:])
            ]
            # PostgreSQL returns one boolean per dependency edge.
            self.check(
                "scheduler dependency timestamps",
                self.metadata(" UNION ALL ".join(checks)).splitlines(),
                ["t"] * (len(TASKS) - 1),
            )

    def task_states(self, run):
        return json.loads(
            self.metadata(
                f"SELECT json_object_agg(task_id, state) FROM task_instance "
                f"WHERE dag_id = '{DAG}' AND run_id = '{run}'"
            )
        )

    def busy_run(self):
        args = [
            *self.compose,
            "exec",
            "-T",
            "postgres",
            "bash",
            "-ec",
            'export PGPASSWORD="$GATE_WAREHOUSE_PASSWORD" PGAPPNAME=compat_gate_holder; '
            "psql -XAt -v ON_ERROR_STOP=1 -h 127.0.0.1 -U warehouse -d warehouse "
            '-c "SELECT pg_advisory_lock(2026120302); SELECT pg_sleep(450)"',
        ]
        entry = dict(args=args, started_utc=utc(), status="running")
        self.report["commands"].append(entry)
        self.save()
        holder = subprocess.Popen(
            args, cwd=ROOT, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        try:
            self.wait_for(
                lambda: self.admin(
                    "SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a USING (pid) "
                    "WHERE a.application_name = 'compat_gate_holder' AND locktype = 'advisory' "
                    "AND granted"
                ),
                "1",
                30,
            )
            self.run_dag("busy", "bad", "failed")
            self.check(
                "busy DAG left R1 published",
                self.admin("SELECT release_id FROM gate.publication", "warehouse"),
                "r1",
            )
            self.check(
                "busy DAG attempted no candidate construction",
                self.admin(
                    "SELECT count(*) FROM gate.candidate WHERE release_id = 'bad'", "warehouse"
                ),
                "0",
            )
        finally:
            try:
                self.admin(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE application_name = 'compat_gate_holder' AND datname = 'warehouse'"
                )
            finally:
                if holder.poll() is None:
                    holder.terminate()
                holder.wait(timeout=10)
                entry.update(status="terminated", exit_code=holder.returncode, completed_utc=utc())
                self.save()

    def admin(self, query, database="postgres"):
        return self.dc(
            "exec",
            "-T",
            "postgres",
            "psql",
            "-XAt",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "postgres",
            "-d",
            database,
            "-c",
            query,
        )

    def backup(self):
        self.dc(
            "exec",
            "-T",
            "postgres",
            "pg_dump",
            "-U",
            "postgres",
            "-d",
            "warehouse",
            "-Fc",
            "-f",
            "/tmp/gate.dump",
            timeout=90,
        )
        self.dc("cp", "postgres:/tmp/gate.dump", str(self.path / "warehouse.dump"))
        self.dc(
            "exec",
            "-T",
            "postgres",
            "pg_restore",
            "-U",
            "postgres",
            "-d",
            "warehouse_restore",
            "--single-transaction",
            "--exit-on-error",
            "/tmp/gate.dump",
            timeout=90,
        )
        self.worker(
            "tar",
            "-C",
            "/opt/airflow/gate/raw",
            "-cf",
            "/opt/airflow/gate/evidence/raw.tar",
            "seed",
            "empty",
            "revision",
            "refresh",
            "older",
        )
        self.gate("restore_probe")

    def execute(self):
        self.prepare_runtime()
        self.complete(
            "Linux engine and Compose verified. Scratch image built with both dependency checks."
        )
        self.stage = "database"
        self.start()
        self.versions()
        self.dag_ready()
        self.complete(
            "Healthy database and Airflow services, role probe passed and synthetic DAG registered."
        )
        self.stage = "regression_linux"
        checkout = "/tmp/gate-offline"
        self.worker("mkdir", "-p", checkout)
        for folder in ("src", "tests", "scripts", "config", "research/source-feasibility"):
            self.worker("mkdir", "-p", f"{checkout}/{folder}")
            if folder == "research/source-feasibility":
                for source in sorted((ROOT / folder).glob("*.py")):
                    self.dc("cp", str(source), f"scheduler:{checkout}/{folder}/")
            else:
                self.dc("cp", str(ROOT / folder) + "/.", f"scheduler:{checkout}/{folder}")
        self.dc("cp", str(ROOT / ".gitignore"), f"scheduler:{checkout}/.gitignore")
        self.worker(
            "bash",
            "-ec",
            f"cd {checkout} && git init -q && "
            "git -c core.autocrlf=false add . && python -B scripts/check_offline.py --ci",
        )
        self.worker(
            "python", "-B", "-m", "unittest", "discover", "-s", "/opt/gate", "-p", "test_*.py"
        )
        self.complete("Linux CI-mode application and research checks passed.")
        self.stage = "bootstrap"
        self.gate("bootstrap")
        self.complete("Scenario assertions and SQL expected versus actual rows recorded.")
        self.stage = "scheduler_busy"
        self.busy_run()
        self.worker("cat", "/opt/airflow/gate/evidence/task-checks.log")
        self.check(
            "scheduler confirmed warehouse lock conflict",
            any(
                item["scenario"] == "Airflow warehouse admission failure"
                and item["status"] == "pass"
                for item in self.report["checks"]
            ),
            True,
        )
        self.complete(
            "The warehouse rejected the scheduler's conflicting operation and R1 remained current."
        )
        self.stage = "scheduler_quality"
        self.run_dag("bad", "bad", "failed")
        self.gate("bad_candidate")
        self.complete(
            "The materialized candidate failed its designated dbt quality test. R1 stayed published."
        )
        self.stage = "scheduler_recovery"
        self.run_dag("recovered", "r2", "success")
        self.gate("final_state")
        self.capture_task_checks()
        self.service_status()
        self.complete(
            "A new scheduled run validated R2 and promoted it. Both R1 and R2 pins were verified."
        )
        self.stage = "restart"
        saved_tasks = {run: self.task_states(run) for run in ("busy", "bad", "recovered")}
        self.dc("stop", "--timeout", "15", timeout=55)
        self.dc(
            "up",
            "-d",
            "--force-recreate",
            "--no-build",
            "--pull",
            "never",
            "--wait",
            "--wait-timeout",
            "200",
            timeout=220,
        )
        self.service_status()
        self.gate("final_state")
        self.check(
            "recreated containers retain task metadata",
            {run: self.task_states(run) for run in saved_tasks},
            saved_tasks,
        )
        self.check(
            "recreated containers retain run metadata",
            self.metadata(
                f"SELECT run_id || ':' || state FROM dag_run WHERE dag_id = '{DAG}' ORDER BY run_id"
            ).splitlines(),
            ["bad:failed", "busy:failed", "recovered:success"],
        )
        self.complete(
            "Warehouse, raw manifests, published releases and Airflow metadata survived recreation."
        )
        self.stage = "backup_restore"
        self.backup()
        self.complete(
            "PostgreSQL table contents and completed raw acquisitions reproduced in scratch restores."
        )

    def capture_task_checks(self):
        self.worker("cat", "/opt/airflow/gate/evidence/task-checks.log")
        # Use assertions from the scheduler subprocess logs, in addition to its metadata states.
        names = {item["scenario"] for item in self.report["checks"] if item["status"] == "pass"}
        self.check(
            "scheduler recorded rollback and visibility probes",
            {
                "during candidate construction",
                "during uncommitted promotion",
                "after publication rollback",
            }.issubset(names),
            True,
        )

    def cleanup(self):
        self.deadline = None
        removed = False
        if self.started_services:
            try:
                self.dc("logs", "--no-color", "--tail", "50", timeout=25, optional=True)
                self.export_evidence()
            except (Exception, KeyboardInterrupt) as error:
                self.report["status"] = "fail"
                self.report["container_evidence_export"] = {
                    "status": "fail",
                    "details": self.redact(str(error)),
                }
            finally:
                self.dc("stop", "--timeout", "15", timeout=55, optional=True)
                self.dc("down", "--volumes", "--timeout", "15", timeout=65, optional=True)
            residue = self.inventory()
            removed = not any(residue.values())
        else:
            residue = {}
        self.report["cleanup"] = {
            "status": "pass" if removed or not self.started_services else "fail",
            "scratch_resources_remaining": residue,
            "images_retained": list(self.report["images"].keys()),
        }
        if self.started_services:
            self.call(["docker", "system", "df"], timeout=30, optional=True)
        self.save()

    def export_evidence(self):
        scheduler = self.dc("ps", "--status", "running", "--quiet", "scheduler", optional=True)
        if not scheduler:
            if self.report["status"] == "pass":
                raise RuntimeError("Scheduler stopped before evidence export")
            return
        exports = self.path / "container-evidence"
        exports.mkdir(exist_ok=True)
        archive = "/tmp/gate-evidence.tar"
        self.worker("tar", "-C", "/opt/airflow/gate/evidence", "-cf", archive, ".", timeout=30)
        with tempfile.TemporaryDirectory(dir=self.path) as directory:
            local_archive = Path(directory) / "evidence.tar"
            self.dc("cp", f"scheduler:{archive}", str(local_archive), timeout=45)
            with tarfile.open(local_archive) as bundle:
                bundle.extractall(exports, filter="data")
        for path in exports.rglob("*"):
            if path.is_file() and path.suffix in {".json", ".sql", ".log", ".txt"}:
                contents = path.read_text(encoding="utf-8", errors="replace")
                safe = self.redact(contents)
                if safe != contents:
                    path.write_text(safe, encoding="utf-8")
        self.report["container_evidence_export"] = {"status": "pass"}

    def inventory(self):
        residue = {}
        kinds = (("container", ["ls", "-aq"]), ("volume", ["ls", "-q"]), ("network", ["ls", "-q"]))
        for kind, flags in kinds:
            output = self.call(
                [
                    "docker",
                    kind,
                    *flags,
                    "--filter",
                    f"label=com.docker.compose.project={self.project}",
                ]
            )
            residue[kind] = output.splitlines()
        return residue


def clean_project(project):
    if (
        not PROJECT_PATTERN.fullmatch(project)
        or not (ARTIFACTS / project / "report.json").is_file()
    ):
        raise SystemExit("Specify a run ID recorded by this checkout")
    # Compose needs interpolation values even when it only removes resources by label.
    env = dict(os.environ, GATE_IMAGE=project + ":gate", GATE_POSTGRES=POSTGRES)
    for key in (
        "GATE_JWT",
        "GATE_POSTGRES_PASSWORD",
        "GATE_AIRFLOW_PASSWORD",
        "GATE_WAREHOUSE_PASSWORD",
    ):
        env[key] = "cleanup-placeholder"
    return subprocess.call(
        [
            "docker",
            "compose",
            "-f",
            str(HERE / "compose.yaml"),
            "--project-name",
            project,
            "down",
            "--volumes",
            "--timeout",
            "15",
        ],
        env=env,
        timeout=65,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cleanup", metavar="RUN_ID")
    args = parser.parse_args()
    if args.cleanup:
        return clean_project(args.cleanup)
    gate = Gate()
    print(f"Evidence directory {gate.path}", flush=True)

    def interrupt(_signal, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupt)
    try:
        gate.execute()
        gate.report["status"] = "pass"
    except (Exception, KeyboardInterrupt) as error:
        message = gate.redact(f"{type(error).__name__}: {error}")
        gate.report["status"] = "fail"
        gate.report["scenarios"][gate.stage].update(status="fail", actual=message)
        print(message, file=sys.stderr)
    finally:
        try:
            gate.cleanup()
        except (Exception, KeyboardInterrupt) as error:
            gate.report["cleanup"] = {"status": "fail", "details": gate.redact(str(error))}
        if gate.report["cleanup"]["status"] != "pass":
            gate.report["status"] = "fail"
        gate.report["completed_utc"] = utc()
        gate.save()
        summary = [
            f"# Compatibility run {gate.project}",
            "",
            f"Result **{gate.report['status']}**",
            "",
        ]
        summary.extend(
            f"- {name} — {result['status']}"
            + (f". {result['actual']}" if result["status"] == "fail" else "")
            for name, result in gate.report["scenarios"].items()
        )
        summary.append(f"- Cleanup — {gate.report['cleanup']['status']}")
        (gate.path / "summary.md").write_text("\n".join(summary) + "\n", encoding="utf-8")
        print("\n".join(summary[2:]), flush=True)
    return 0 if gate.report["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
