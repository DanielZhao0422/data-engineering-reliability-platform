"""Standalone Phase 3 acquisition and replay commands."""

import argparse
import sys
from pathlib import Path

from .acquisition import MANIFEST_BYTES, export_replay, replay_manifest
from .config import load_settings
from .contracts import RequestWindow, parse_timestamp, utc_text
from .planning import plan_batches
from .raw_storage import decode_json, encode_json, read_bounded


def commands() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("config/pilot.toml"))
    operations = parser.add_subparsers(dest="command", required=True)
    operations.add_parser("validate-config", help="validate the non-secret local settings")
    plan = operations.add_parser("plan", help="produce a UTC plan without network access")
    plan.add_argument("mode", choices=("bootstrap", "recurring", "recent", "older", "manual"))
    plan.add_argument("--as-of", required=True)
    plan.add_argument(
        "--roster", type=Path, help="reviewed roster report (defaults to configured IDs)"
    )
    plan.add_argument(
        "--checkpoints", type=Path, help="JSON object mapping series IDs to UTC coverage ends"
    )
    plan.add_argument("--start")
    plan.add_argument("--end")
    for name in ("inspect", "replay"):
        operation = operations.add_parser(name, help=f"{name} an existing manifest offline")
        operation.add_argument("manifest", type=Path)
        if name == "replay":
            operation.add_argument("--output", type=Path, required=True)
    for name in ("roster", "pilot"):
        retired = operations.add_parser(name, help="retired Phase 3 live command")
        retired.add_argument("--live", action="store_true", help=argparse.SUPPRESS)
        retired.add_argument("--raw-root", help=argparse.SUPPRESS)
        retired.add_argument("--key-file", help=argparse.SUPPRESS)
        retired.add_argument("--as-of", help=argparse.SUPPRESS)
        retired.add_argument("--nooksack-ferndale", action="store_true", help=argparse.SUPPRESS)
        retired.add_argument("--roster", help=argparse.SUPPRESS)
    return parser


def print_json(value):
    print(encode_json(value).decode().strip())


def execute(args) -> int:
    if args.command == "inspect":
        manifest = decode_json(read_bounded(args.manifest, MANIFEST_BYTES))
        print_json(manifest)
        return 0
    if args.command == "replay":
        result = replay_manifest(args.manifest)
        export_replay(result, args.output)
        print_json(
            {key: value for key, value in result.items() if key not in {"records", "rejections"}}
        )
        return 0 if result["warehouse_eligible"] else 1
    settings = load_settings(args.config)
    if args.command == "validate-config":
        print_json({"status": "valid", "configured_series": len(settings.source.series_ids)})
        return 0
    if args.command == "plan":
        return offline_plan(args, settings)
    print("Legacy live dispatch is retired. See docs/historical-acquisition.md.", file=sys.stderr)
    return 2


def offline_plan(args, settings) -> int:
    series = settings.source.series_ids
    if args.roster:
        roster = decode_json(read_bounded(args.roster, 512 * 1024))
        if roster["status"] != "ready_for_review":
            raise ValueError("roster report has incomplete evidence")
        series = tuple(item["series_id"] for item in roster["series"])
    checkpoints = None
    if args.checkpoints:
        checkpoints = {
            key: parse_timestamp(value)
            for key, value in decode_json(read_bounded(args.checkpoints, 16384)).items()
        }
    if (args.start is None) != (args.end is None):
        raise ValueError("manual windows require both --start and --end")
    window = (
        RequestWindow(parse_timestamp(args.start), parse_timestamp(args.end))
        if args.start
        else None
    )
    for batch in plan_batches(
        settings.acquisition,
        series,
        parse_timestamp(args.as_of),
        args.mode,
        checkpoints=checkpoints,
        manual_window=window,
    ):
        print_json(
            {
                "batch_id": batch.batch_id,
                "series_id": batch.series_id,
                "start_utc": utc_text(batch.window.start),
                "end_utc": utc_text(batch.window.end),
                "reason": batch.reason,
            }
        )
    return 0


def main(argv=None) -> int:
    parser = commands()
    args = parser.parse_args(argv)
    try:
        return execute(args)
    except (
        OSError,
        UnicodeError,
        ValueError,
        OverflowError,
        KeyError,
        TypeError,
        AttributeError,
        RecursionError,
    ) as error:
        # Avoid echoing exception values from arbitrary evidence or credential files.
        if args.command == "validate-config" and type(error) is ValueError:
            print(str(error), file=sys.stderr)
        else:
            print(
                f"{args.command} could not complete ({type(error).__name__}). Check local inputs and the evidence directory.",
                file=sys.stderr,
            )
        return 1


if __name__ == "__main__":
    sys.exit(main())
