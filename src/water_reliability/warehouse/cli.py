"""Migrate, load verified captures and report contiguous PostgreSQL coverage."""

import argparse
from contextlib import closing
from pathlib import Path

from ..contracts import parse_timestamp
from ..raw_storage import encode_json
from .artifacts import WarehouseError, approved_roster
from .database import Database, migrate
from .loader import checkpoints, initialize_checkpoints, load


def parser():
    arg = argparse.ArgumentParser(description=__doc__)
    commands = arg.add_subparsers(dest="operation", required=True)
    migration = commands.add_parser("migrate")
    migration.add_argument("--migrations", type=Path, default=Path("warehouse/migrations"))
    for command in ("load", "init-checkpoints", "checkpoints"):
        sub = commands.add_parser(command)
        sub.add_argument("--roster", type=Path, required=True)
        sub.add_argument("--config", type=Path, default=Path("config/pilot.toml"))
        if command == "load":
            sub.add_argument("manifest", type=Path)
            sub.add_argument("--manifest-sha256", required=True)
        if command == "init-checkpoints":
            sub.add_argument("--anchor", type=parse_timestamp, required=True)
    return arg


def execute(args):
    database = Database.from_env()
    if args.operation == "migrate":
        with closing(database.connect("water_owner")) as conn:
            return {"status": "ok", "migrations_applied": migrate(conn, args.migrations)}, 0

    roster = approved_roster(args.roster, args.config)
    if args.operation == "load":
        result = load(
            lambda: database.connect("water_ingest"), args.manifest, args.manifest_sha256, roster
        )
        return result, 0 if result["status"] in ("applied", "replayed") else 1
    with closing(database.connect("water_ingest")) as conn:
        if args.operation == "init-checkpoints":
            return initialize_checkpoints(conn, roster, args.anchor), 0
        return checkpoints(conn, roster), 0


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result, status = execute(args)
    except WarehouseError as error:
        result, status = {"status": "failed", "reason": error.code}, 1
    except (OSError, ValueError):
        result, status = {"status": "failed", "reason": "invalid_local_input"}, 1
    except Exception as error:
        # Driver errors can include connection details, source values and SQL.
        if type(error).__module__.split(".")[0] != "psycopg":
            raise
        result, status = {"status": "failed", "reason": "database_error"}, 1
    print(encode_json(result).decode().strip())
    return status


if __name__ == "__main__":
    raise SystemExit(main())
