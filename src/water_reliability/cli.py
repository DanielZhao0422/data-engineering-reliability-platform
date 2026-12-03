"""Standalone Phase 3 acquisition and replay commands."""

import argparse
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from .acquisition import MANIFEST_BYTES, export_replay, replay_manifest
from .config import load_settings
from .contracts import RequestWindow, parse_timestamp, utc_text
from .live_validation import make_client, run_pilot, validate_roster
from .planning import plan_batches
from .raw_storage import decode_json, directory, encode_json, read_bounded, require_linux_storage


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
        operation = operations.add_parser(name, help=f"run only the bounded live {name} experiment")
        operation.add_argument(
            "--live", action="store_true", help="explicitly permit the bounded network requests"
        )
        operation.add_argument("--raw-root", type=Path, required=True)
        operation.add_argument(
            "--key-file", type=Path, help="optional owner-only file for a free USGS key"
        )
        if name == "roster":
            operation.add_argument(
                "--as-of", help="recent cutoff (default one hour behind the UTC hour)"
            )
            operation.add_argument(
                "--nooksack-ferndale",
                action="store_true",
                help="select Ferndale in place of Deming after scope approval",
            )
        else:
            operation.add_argument(
                "--roster", type=Path, required=True, help="reviewed roster-evidence.json"
            )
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
    if not args.live:
        raise ValueError("live experiments require the --live flag and separate approval")
    if sys.version_info[:2] != (3, 12):
        raise ValueError("live experiments require Python 3.12")
    require_linux_storage(args.raw_root)
    if args.key_file and (args.key_file.is_symlink() or args.key_file.stat().st_mode & 0o077):
        raise ValueError("key file must be private with mode 0600 or 0400")
    key = (
        read_bounded(args.key_file, 256).decode().strip()
        if args.key_file
        else os.getenv("USGS_API_KEY")
    )
    now = datetime.now(UTC)
    run_id = f"{now.strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:12]}"
    cutoff = None
    if args.command == "roster":
        cutoff = (
            parse_timestamp(args.as_of)
            if args.as_of
            else (now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1))
        )
        if not now - timedelta(hours=48) <= cutoff <= now:
            raise ValueError("roster cutoff must be within the last 48 hours")
    client = make_client(args.command, settings, key)
    directory(args.raw_root)
    runs = args.raw_root / "runs"
    directory(runs)
    folder = runs / run_id
    directory(folder, exclusive=True)
    print(f"Evidence directory {folder}", flush=True)
    if args.command == "roster":
        report = validate_roster(
            args.raw_root,
            run_id,
            folder,
            cutoff,
            client,
            settings.acquisition.bootstrap_days,
            use_ferndale=args.nooksack_ferndale,
        )
    else:
        roster = args.roster if args.roster.is_absolute() else args.raw_root / args.roster
        report = run_pilot(args.raw_root, run_id, folder, roster, client)
    print_json(
        {
            key: report[key]
            for key in (
                "execution_id",
                "status",
                "requests",
                "downloaded_bytes",
                "retries",
                "failure",
                "pagination_observed",
                "selection_funnel",
                "rejections_by_reason",
            )
            if key in report
        }
    )
    return 0 if report["status"] == "ready_for_review" else 1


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
