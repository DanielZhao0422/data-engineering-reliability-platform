"""Commands shared by the scratch runner and the scheduler's task subprocesses."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import psycopg
from psycopg import ClientCursor, sql
from raw_store import RAW, complete, hash_bytes, put, replay

ROOT = Path(__file__).resolve().parent
EVIDENCE = Path("/opt/airflow/gate/evidence")
LOCK = 2026120302
SEED = "12345678901234567890.123456789"
REVISED = "12345678901234567890.123456788"
UUID = "11111111-1111-4111-8111-111111111111"
UTC = "2024-01-01 00:00:00+00"


class ControlledFailure(Exception):
    pass


def check(name, actual, expected):
    status = "pass" if actual == expected else "fail"
    event = "GATE " + json.dumps(
        dict(scenario=name, status=status, actual=actual, expected=expected)
    )
    print(event, flush=True)
    if len(sys.argv) > 3 and sys.argv[1] == "task":
        with (EVIDENCE / "task-checks.log").open("a", encoding="utf-8") as stream:
            stream.write(event + "\n")
    if status == "fail":
        raise AssertionError(name)


def connect(database="warehouse"):
    return psycopg.connect(
        host="postgres",
        dbname=database,
        user="warehouse",
        password=os.environ["GATE_WAREHOUSE_PASSWORD"],
        connect_timeout=5,
        options="-c timezone=UTC -c statement_timeout=20000 -c lock_timeout=5000 -c search_path=gate,public",
    )


def one(db, query, params=None):
    row = db.execute(query, params).fetchone()
    return None if row is None else row[0]


def read(query, params=None):
    with connect() as db:
        return one(db, query, params)


def admit(db):
    if not one(db, "SELECT pg_try_advisory_xact_lock(%s)", (LOCK,)):
        raise ControlledFailure("warehouse admission busy")


def fixture(name, capture):
    source = "seed" if name == "seed" else "revision"
    rows = [
        json.loads(Path(f"/fixtures/synthetic_cloud_{source}.ndjson").read_bytes()),
        {
            "observation_key": "zero",
            "observation_time": "2023-12-31T19:00:00-05:00",
            "value_text": "0",
        },
        {
            "observation_key": "missing",
            "observation_time": "2024-01-01T00:00:00Z",
            "value_text": None,
        },
    ]
    # Offset spelling deliberately differs from the expected UTC clock.
    rows[0]["observation_time"] = "2023-12-31T19:00:00-05:00"
    for index, row in enumerate(rows, 1):
        row["source_uuid"] = UUID if index == 1 else f"11111111-1111-4111-8111-{index:012}"
        row["refreshed_at"] = f"2024-01-0{capture}T01:00:00Z"
    if name == "seed":
        rows.append(rows[0])  # An exact overlapping observation.
    if name == "invalid":
        rows[0]["value_text"] = "invalid-decimal"
    return [
        b"".join(json.dumps(row).encode() + b"\n" for row in part) for part in (rows[:1], rows[1:])
    ]


def prepare(name, capture):
    complete(RAW / name, fixture(name, capture))


def apply(name, capture, *, inject=False):
    digest, pages = replay(RAW / name)
    with connect() as db:
        admit(db)
        receipt = db.execute(
            "SELECT digest, capture FROM receipt WHERE batch = %s", (name,)
        ).fetchone()
        if receipt:
            if receipt != (digest, capture):
                raise ValueError("receipt identity mismatch")
            return "already_committed"
        db.execute("CREATE TEMP TABLE stage (LIKE observation INCLUDING ALL) ON COMMIT DROP")
        decisions = {}
        for page in pages:
            for line in page.splitlines():
                row = json.loads(line)
                key = row["observation_key"], row["observation_time"]
                if key in decisions and decisions[key] != row:
                    raise ValueError("contradictory key in manifest")
                decisions[key] = row
        with db.cursor().copy("COPY stage FROM STDIN") as copy:
            for row in decisions.values():
                copy.write_row(
                    (
                        row["observation_key"],
                        row["observation_time"],
                        row["source_uuid"],
                        row["value_text"],
                        row["value_text"],
                        row["refreshed_at"],
                        capture,
                    )
                )
        mismatch = one(
            db,
            """SELECT EXISTS (SELECT 1 FROM stage s JOIN observation o
            USING (observation_key, event_time) WHERE s.source_uuid <> o.source_uuid)""",
        )
        if mismatch:
            raise ValueError("UUID changed for synthetic observation")
        with ClientCursor(db) as cursor:
            cursor.execute((ROOT / "reconcile.sql").read_text(), {"batch": name})
        db.execute("INSERT INTO receipt VALUES (%s, %s, %s)", (name, digest, capture))
        db.execute(
            """INSERT INTO acquisition VALUES (true, %s)
            ON CONFLICT (singleton) DO UPDATE SET capture = excluded.capture
            WHERE acquisition.capture < excluded.capture""",
            (capture,),
        )
        if inject:
            raise ControlledFailure("rollback after facts, history, receipt and checkpoint")
    return "committed"


def current():
    with connect() as db:
        rows = db.execute("""SELECT observation_key, event_time::text, source_uuid::text,
            value_text, measurement::text, refreshed_at::text, capture
            FROM observation ORDER BY observation_key""").fetchall()
        return [list(row) for row in rows]


def state():
    with connect() as db:
        return dict(
            values=one(
                db,
                """SELECT jsonb_object_agg(observation_key, measurement::text)
                FROM observation""",
            ),
            revisions=one(
                db,
                """SELECT coalesce(jsonb_agg(jsonb_build_array(batch,
                old_value::text, new_value::text) ORDER BY batch), '[]') FROM revision""",
            ),
            receipts=one(db, "SELECT jsonb_agg(batch ORDER BY capture) FROM receipt"),
            acquisition=one(db, "SELECT capture FROM acquisition"),
            published=one(db, "SELECT release_id FROM publication"),
        )


def expected(value, receipts, capture, release, *, revised=False):
    return dict(
        values={"synthetic-observation": value, "zero": "0", "missing": None},
        receipts=receipts,
        acquisition=capture,
        published=release,
        revisions=[["revision", SEED, REVISED]] if revised else [],
    )


def freeze(release):
    with connect() as db:
        admit(db)
        db.execute(
            """INSERT INTO candidate (release_id, generation)
            SELECT %s, capture FROM acquisition ON CONFLICT DO NOTHING""",
            (release,),
        )
        db.execute(
            """INSERT INTO candidate_input SELECT %s, o.*
            FROM observation o WHERE NOT EXISTS
            (SELECT 1 FROM candidate_input WHERE release_id = %s)""",
            (release, release),
        )


def dbt(release, command, maximum=REVISED):
    folder = EVIDENCE / release
    folder.mkdir(exist_ok=True)
    env = dict(
        os.environ,
        GATE_RELEASE=release,
        GATE_EXPECTED_MAX=maximum,
        DBT_TARGET_PATH=str(folder / command),
        DBT_LOG_PATH=str(folder),
        DBT_ENV_SECRET_WAREHOUSE=os.environ["GATE_WAREHOUSE_PASSWORD"],
    )
    args = [
        "/opt/airflow/gate-venv/bin/dbt",
        command,
        "--project-dir",
        str(ROOT / "dbt"),
        "--profiles-dir",
        str(ROOT / "dbt"),
        "--no-use-colors",
    ]
    print("Executing", *args, flush=True)
    subprocess.run(args, env=env, check=True, timeout=120)


def validate_candidate(release, maximum):
    dbt(release, "test", maximum)
    with connect() as db:
        db.execute("UPDATE candidate SET quality_passed = true WHERE release_id = %s", (release,))


def promote(release, *, inject=False):
    with connect() as db:
        admit(db)
        existing = one(db, "SELECT release_id FROM publication")
        eligible = one(
            db,
            """SELECT EXISTS (SELECT 1 FROM candidate c JOIN acquisition a
            ON c.generation = a.capture WHERE c.release_id = %s AND c.quality_passed)""",
            (release,),
        )
        if not eligible:
            raise ControlledFailure("stale or unvalidated candidate")
        if existing == release:
            return
        db.execute("INSERT INTO published (release_id) VALUES (%s)", (release,))
        db.execute(
            "INSERT INTO publication VALUES (true, %s) ON CONFLICT (singleton) "
            "DO UPDATE SET release_id = excluded.release_id",
            (release,),
        )
        if inject:
            # A separate reader is still on the previous committed release.
            check(
                "during uncommitted promotion", read("SELECT release_id FROM publication"), existing
            )
            raise ControlledFailure("publication rollback")


def pinned(release=None):
    with connect() as db:
        if release is None:
            release = one(db, "SELECT release_id FROM publication")
        if not one(db, "SELECT EXISTS (SELECT 1 FROM published WHERE release_id = %s)", (release,)):
            raise ValueError("release was never promoted")
        schema = sql.Identifier(f"candidate_{release}")
        details = db.execute(
            sql.SQL("""SELECT release_id, observation_key, event_time::text, measurement::text
            FROM {}.observed_values ORDER BY observation_key""").format(schema)
        ).fetchall()
        summary = db.execute(
            sql.SQL("""SELECT release_id, observation_count, measured_count,
            zero_count, maximum::text FROM {}.value_counts""").format(schema)
        ).fetchall()
        return {
            "release": release,
            "details": [list(row) for row in details],
            "summary": [list(row) for row in summary],
        }


def expected_pin(release, maximum):
    return {
        "release": release,
        "details": [
            [release, "missing", UTC, None],
            [release, "synthetic-observation", UTC, maximum],
            [release, "zero", UTC, "0"],
        ],
        "summary": [[release, 3, 2, 1, maximum]],
    }


def rejects(action, exception, detail=None):
    try:
        action()
    except exception as error:
        if detail is not None and detail not in str(error):
            raise
        return type(error).__name__
    raise AssertionError("expected failure did not occur")


def raw_probe():
    prepare("seed", 1)
    check("raw page replay", replay(RAW / "seed")[1] == fixture("seed", 1), True)
    prepare("seed", 1)
    check(
        "refuse overwrite",
        rejects(lambda: put(RAW / "seed/page-001.ndjson", b"other"), FileExistsError),
        "FileExistsError",
    )
    check(
        "immutable completion marker",
        rejects(lambda: put(RAW / "seed/complete.json", b"[]"), FileExistsError),
        "FileExistsError",
    )
    put(RAW / "partial/diagnostic", b'{"truncated":')
    check(
        "partial retained without coverage",
        [
            (RAW / "partial/diagnostic").read_text(),
            rejects(lambda: replay(RAW / "partial"), FileNotFoundError),
        ],
        ['{"truncated":', "FileNotFoundError"],
    )
    complete(RAW / "empty", [])
    check("completed empty scope", replay(RAW / "empty"), (hash_bytes(b"[]"), []))
    corrupted = RAW / "corrupted"
    shutil.copytree(RAW / "seed", corrupted)
    path = corrupted / "page-001.ndjson"
    path.chmod(0o644)
    path.write_bytes(b"!" + path.read_bytes()[1:])
    check(
        "corrupt page detected",
        rejects(lambda: replay(corrupted), ValueError, "checksum"),
        "ValueError",
    )
    path.unlink()
    check(
        "missing page detected",
        rejects(lambda: replay(corrupted), FileNotFoundError),
        "FileNotFoundError",
    )


def constraint_probe():
    cases = [
        (
            "primary key",
            "INSERT INTO observation SELECT * FROM observation",
            psycopg.errors.UniqueViolation,
        ),
        (
            "foreign key",
            "INSERT INTO acquisition VALUES (true, 99) ON CONFLICT (singleton) "
            "DO UPDATE SET capture = 99",
            psycopg.errors.ForeignKeyViolation,
        ),
        (
            "required key",
            "UPDATE observation SET observation_key = NULL",
            psycopg.errors.NotNullViolation,
        ),
    ]

    def execute(query):
        with connect() as db:
            db.execute(query)

    for name, query, error in cases:
        check(name, rejects(lambda: execute(query), error), error.__name__)


def lock_probe():
    with connect() as owner, connect() as contender:
        owner_pid = one(owner, "SELECT pg_backend_pid()")
        contender_pid = one(contender, "SELECT pg_backend_pid()")
        check("independent lock sessions", owner_pid != contender_pid, True)
        print(f"admission backend PIDs {owner_pid}, {contender_pid}", flush=True)
        owner.execute("SELECT pg_advisory_lock(%s)", (LOCK,))
        owner.commit()
        check(
            "session ownership survives commit",
            one(contender, "SELECT pg_try_advisory_xact_lock(%s)", (LOCK,)),
            False,
        )
        check(
            "warehouse entry point rejects conflict",
            rejects(lambda: apply("seed", 1), ControlledFailure, "busy"),
            "ControlledFailure",
        )
    with connect() as recovered:
        admit(recovered)
        with connect() as contender:
            check(
                "transaction lock blocks independent session",
                one(contender, "SELECT pg_try_advisory_lock(%s)", (LOCK,)),
                False,
            )
            recovered.rollback()
            check(
                "release after rollback and holder disconnect",
                one(contender, "SELECT pg_try_advisory_lock(%s)", (LOCK,)),
                True,
            )
            check(
                "explicit session unlock",
                one(contender, "SELECT pg_advisory_unlock(%s)", (LOCK,)),
                True,
            )


def bootstrap():
    with connect() as db:
        check("PostgreSQL version", one(db, "SHOW server_version_num"), "170012")
        check(
            "warehouse connect permissions",
            db.execute("""SELECT
            has_database_privilege(current_user, 'warehouse', 'CONNECT'),
            has_database_privilege(current_user, 'airflow', 'CONNECT'),
            rolsuper, rolcreatedb FROM pg_roles WHERE rolname=current_user""").fetchone(),
            (True, False, False, False),
        )
        db.execute((ROOT / "schema.sql").read_text())
    raw_probe()
    lock_probe()
    check("initial commit", apply("seed", 1), "committed")
    check(
        "initial typed rows",
        current(),
        [
            [
                "missing",
                UTC,
                "11111111-1111-4111-8111-000000000003",
                None,
                None,
                "2024-01-01 01:00:00+00",
                1,
            ],
            ["synthetic-observation", UTC, UUID, SEED, SEED, "2024-01-01 01:00:00+00", 1],
            [
                "zero",
                UTC,
                "11111111-1111-4111-8111-000000000002",
                "0",
                "0",
                "2024-01-01 01:00:00+00",
                1,
            ],
        ],
    )
    constraint_probe()
    check("unchanged replay", apply("seed", 1), "already_committed")
    check("seed receipt and checkpoint", state(), expected(SEED, ["seed"], 1, None))
    freeze("r1")
    dbt("r1", "debug", SEED)
    dbt("r1", "build", SEED)
    validate_candidate("r1", SEED)
    freeze("stale")
    dbt("stale", "build", SEED)
    validate_candidate("stale", SEED)
    promote("r1")
    check("initial publication", pinned(), expected_pin("r1", SEED))
    prepare("revision", 3)
    check(
        "controlled apply failure",
        rejects(lambda: apply("revision", 3, inject=True), ControlledFailure, "rollback"),
        "ControlledFailure",
    )
    check("rolled-back effects", state(), expected(SEED, ["seed"], 1, "r1"))
    check(
        "failed apply raw body remains replayable",
        replay(RAW / "revision")[1] == fixture("revision", 3),
        True,
    )
    check(
        "incomplete attempt refused",
        rejects(lambda: apply("partial", 2), FileNotFoundError),
        "FileNotFoundError",
    )
    prepare("invalid", 2)
    check(
        "invalid typed stage refused",
        rejects(lambda: apply("invalid", 2), psycopg.errors.InvalidTextRepresentation),
        "InvalidTextRepresentation",
    )
    check(
        "invalid and partial attempts preserved state", state(), expected(SEED, ["seed"], 1, "r1")
    )

    def lose_acknowledgment():
        apply("revision", 3)
        raise ControlledFailure("simulated lost commit response")

    check(
        "simulated ambiguous completion",
        rejects(lose_acknowledgment, ControlledFailure, "lost"),
        "ControlledFailure",
    )
    check("retry determines committed receipt", apply("revision", 3), "already_committed")
    check(
        "one business revision",
        state(),
        expected(REVISED, ["seed", "revision"], 3, "r1", revised=True),
    )
    prepare("refresh", 4)
    apply("refresh", 4)
    check(
        "operational refresh",
        current()[1],
        ["synthetic-observation", UTC, UUID, REVISED, REVISED, "2024-01-04 01:00:00+00", 4],
    )
    put_stale = [body.replace(REVISED.encode(), SEED.encode()) for body in fixture("revision", 2)]
    complete(RAW / "older", put_stale)
    apply("older", 2)
    check(
        "stale backfill leaves live checkpoint and facts",
        state(),
        expected(REVISED, ["seed", "older", "revision", "refresh"], 4, "r1", revised=True),
    )
    check(
        "stale candidate refused",
        rejects(lambda: promote("stale"), ControlledFailure, "stale"),
        "ControlledFailure",
    )


def bad_candidate():
    check("failed dbt candidate protected R1", pinned(), expected_pin("r1", SEED))
    check(
        "failed candidate built but remained ineligible",
        read("""SELECT NOT quality_passed AND to_regclass('candidate_bad.value_counts') IS NOT NULL
            FROM candidate WHERE release_id = 'bad'"""),
        True,
    )
    check(
        "failed candidate cannot publish",
        rejects(lambda: promote("bad"), ControlledFailure),
        "ControlledFailure",
    )
    results = json.loads((EVIDENCE / "bad/test/run_results.json").read_bytes())["results"]
    check(
        "injected dbt test was the sole quality failure",
        sorted(row["unique_id"] for row in results if row["status"] != "pass"),
        ["test.synthetic_gate.fixture_quality"],
    )


def final_state():
    check("latest release", pinned(), expected_pin("r2", REVISED))
    check("previous pinned release", pinned("r1"), expected_pin("r1", SEED))
    check(
        "persistent warehouse state",
        state(),
        expected(REVISED, ["seed", "older", "revision", "refresh"], 4, "r2", revised=True),
    )
    check(
        "persistent raw manifests",
        [
            replay(RAW / name)[1] == fixture(name, capture)
            for name, capture in (("seed", 1), ("revision", 3), ("refresh", 4))
        ],
        [True, True, True],
    )


def db_snapshot(database):
    with connect(database) as db:
        tables = db.execute("""SELECT schemaname, tablename FROM pg_tables
            WHERE schemaname = 'gate' OR schemaname LIKE 'candidate_%' ORDER BY 1, 2""").fetchall()
        result = {}
        for schema, table in tables:
            # Serialize in PostgreSQL to preserve JSON numeric scale and precision.
            count, exact = db.execute(
                sql.SQL("""SELECT count(*),
                coalesce(jsonb_agg(row ORDER BY row::text), '[]')::text
                FROM (SELECT to_jsonb(t) AS row FROM {}.{} t) data""").format(
                    sql.Identifier(schema), sql.Identifier(table)
                )
            ).fetchone()
            result[f"{schema}.{table}"] = {"count": count, "rows": exact}
        return result


def restore_probe():
    original, restored = db_snapshot("warehouse"), db_snapshot("warehouse_restore")
    check(
        "backup core table counts",
        {key: value["count"] for key, value in restored.items() if key.startswith("gate.")},
        {
            "gate.acquisition": 1,
            "gate.candidate": 4,
            "gate.candidate_input": 12,
            "gate.observation": 3,
            "gate.publication": 1,
            "gate.published": 2,
            "gate.receipt": 4,
            "gate.revision": 1,
        },
    )
    check("logical restore matches source table contents", restored, original)
    raw_restore = EVIDENCE / "restored_raw"
    shutil.unpack_archive(str(EVIDENCE / "raw.tar"), raw_restore, filter="data")
    for name in ("seed", "empty", "revision", "refresh", "older"):
        restored_manifest, restored_pages = replay(raw_restore / name)
        original_manifest, original_pages = replay(RAW / name)
        check(
            f"restored raw {name}",
            [restored_manifest, list(map(hash_bytes, restored_pages))],
            [original_manifest, list(map(hash_bytes, original_pages))],
        )


def task_step(step, release):
    if release not in {"bad", "r2"}:
        raise ValueError("unsupported synthetic release")
    if step == "prepare":
        prepare("revision", 3)
    elif step == "validate_raw":
        check(
            "Airflow manifest replay", replay(RAW / "revision")[1] == fixture("revision", 3), True
        )
    elif step == "reconcile":
        try:
            result = apply("revision", 3)
        except ControlledFailure as error:
            check("Airflow warehouse admission failure", str(error), "warehouse admission busy")
            raise
        check("Airflow applied receipt", result, "already_committed")
    elif step == "build_candidate":
        freeze(release)
        dbt(release, "run")
        check("during candidate construction", pinned(), expected_pin("r1", SEED))
    elif step == "quality":
        validate_candidate(release, maximum=SEED if release == "bad" else REVISED)
    elif step == "publish":
        check(
            "controlled publication rollback",
            rejects(lambda: promote(release, inject=True), ControlledFailure, "rollback"),
            "ControlledFailure",
        )
        check("after publication rollback", pinned(), expected_pin("r1", SEED))
        promote(release)
    elif step == "report":
        final_state()


if __name__ == "__main__":
    command, *arguments = sys.argv[1:]
    commands = {
        "bootstrap": bootstrap,
        "bad_candidate": bad_candidate,
        "final_state": final_state,
        "restore_probe": restore_probe,
        "task": task_step,
    }
    commands[command](*arguments)
