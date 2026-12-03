"""Operate the standalone analytical release lifecycle."""

import argparse
import json
import sys
from contextlib import closing
from pathlib import Path

from ..warehouse.artifacts import WarehouseError
from ..warehouse.database import Database, migrate
from .build import build
from .contracts import Scope, identity
from .release import abandon, change_release, current, export, validate
from .snapshot import freeze

MIGRATIONS = Path("analytics/migrations")


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="operation", required=True)
    commands.add_parser("migrate")
    commands.add_parser("current")
    capture = commands.add_parser("freeze")
    capture.add_argument("candidate")
    for name in ("roster", "start", "end", "as-of", "operations-start"):
        capture.add_argument("--" + name, required=True)
    capture.add_argument("--require-series", action="append", default=[])
    capture.add_argument("--require-window", nargs=2, metavar=("START", "END"))
    for name in ("build", "validate"):
        step = commands.add_parser(name)
        step.add_argument("candidate")
        step.add_argument("--evidence-dir", type=Path, required=True)
    for name in ("inspect", "abandon"):
        commands.add_parser(name).add_argument("candidate")
    for name in ("publish", "rollback"):
        step = commands.add_parser(name)
        step.add_argument("release")
        step.add_argument("--operation-id", required=True)
        if name == "rollback":
            step.add_argument("--expected-epoch", type=int, required=True)
    commands.add_parser("export").add_argument("release")
    return cli


def execute(database, args):
    if args.operation == "migrate":
        with closing(database.connect("water_owner")) as conn:
            return {"applied": migrate(conn, MIGRATIONS, schema="analytics_ops")}
    if args.operation == "freeze":
        scope = Scope.parse(
            args.roster,
            args.start,
            args.end,
            args.as_of,
            args.operations_start,
            required_series=args.require_series,
            required_window=args.require_window,
        )
        with closing(database.connect("water_freeze")) as conn:
            return freeze(conn, args.candidate, scope)
    if args.operation in {"current", "export"}:
        with closing(database.connect("water_reader")) as conn:
            return export(conn, args.release) if args.operation == "export" else current(conn)
    with closing(database.connect("water_publish")) as conn:
        if args.operation == "build":
            return build(conn, database, args.candidate, args.evidence_dir)
        if args.operation == "validate":
            return validate(conn, args.candidate, args.evidence_dir)
        if args.operation == "abandon":
            return abandon(conn, args.candidate)
        if args.operation == "inspect":
            row = conn.execute(
                """
                SELECT to_jsonb(c) FROM analytics_ops.candidate c WHERE candidate_id = %s
            """,
                (identity(args.candidate),),
            ).fetchone()
            if not row:
                raise WarehouseError("unknown_candidate")
            return row[0]
        return change_release(
            conn,
            args.operation_id,
            args.release,
            rollback_epoch=getattr(args, "expected_epoch", None),
        )


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result = execute(Database.from_env(), args)
    except WarehouseError as error:
        print(json.dumps({"status": "failed", "reason": error.code}))
        return 1
    except (OSError, ValueError):
        print(json.dumps({"status": "failed", "reason": "invalid_local_input"}))
        return 1
    except Exception as error:
        if type(error).__module__.split(".")[0] != "psycopg":
            raise
        reason = (
            "database_outcome_uncertain"
            if args.operation in {"publish", "rollback"}
            else "database_error"
        )
        print(json.dumps({"status": "failed", "reason": reason}))
        return 1
    if isinstance(result, bytes):
        sys.stdout.buffer.write(result)
    else:
        print(json.dumps(result, allow_nan=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
