#!/usr/bin/env bash
set -euo pipefail

if [[ "${1:-}" == "--help" || "$#" == 0 ]]; then
    printf '%s\n' 'Usage: bash scripts/acquisition.sh test | roster --live [--nooksack-ferndale] [--as-of UTC] | pilot --live --roster runs/RUN/roster-evidence.json | export RUN'
    exit 0
fi

script_path="${BASH_SOURCE[0]}"
[[ "$script_path" == */* ]] || script_path="./$script_path"
repo="$(cd -- "${script_path%/*}/.." && pwd -P)"
# shellcheck source=runtime-images.sh
source "$repo/scripts/runtime-images.sh"
image="$WATER_AIRFLOW_BASE_IMAGE"
state="${XDG_STATE_HOME:-$HOME/.local/state}/water-reliability"

common=(--rm --pull never --platform linux/amd64 --read-only --tmpfs /tmp:rw,nosuid,nodev,size=128m
    --user "$(id -u):$(id -g)" --workdir /repo --env PYTHONPATH=/repo/src --entrypoint /usr/local/bin/python
    --mount "type=bind,src=$repo/src,dst=/repo/src,readonly"
    --mount "type=bind,src=$repo/config,dst=/repo/config,readonly")

case "$1" in
    test)
        if [[ "$#" != 1 ]]; then exit 2; fi
        docker run "${common[@]}" --network none \
            --mount "type=bind,src=$repo/tests,dst=/repo/tests,readonly" \
            --mount "type=bind,src=$repo/scripts,dst=/repo/scripts,readonly" \
            --mount "type=bind,src=$repo/research/source-feasibility,dst=/repo/research/source-feasibility,readonly" \
            "$image" -B scripts/check_offline.py
        docker run "${common[@]}" --network none \
            --mount "type=bind,src=$repo/compatibility/local,dst=/repo/compatibility/local,readonly" \
            "$image" -B -m unittest discover -s compatibility/local -p 'test_*.py'
        ;;
    roster|pilot)
        if [[ "${2:-}" != "--live" ]]; then
            printf '%s\n' 'Live experiments require --live immediately after the command.' >&2
            exit 2
        fi
        command="$1"
        shift
        umask 077
        mkdir -p -- "$state"
        printf 'Linux evidence root %s\n' "$state"
        key=()
        if [[ -f "$state/usgs-api-key" ]]; then key=(--key-file /state/usgs-api-key); fi
        docker run "${common[@]}" --mount "type=bind,src=$state,dst=/state" \
            "$image" -B -m water_reliability.cli "$command" "$@" --raw-root /state "${key[@]}"
        ;;
    export)
        if [[ "$#" != 2 || ! "$2" =~ ^[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}$ || ! -d "$state/runs/$2" ]]; then
            printf '%s\n' 'Provide the exact recorded run identifier.' >&2
            exit 2
        fi
        umask 077
        destination="$repo/artifacts/acquisition"
        mkdir -p -- "$destination"
        paths=("runs/$2")
        if [[ -d "$state/usgs/$2" ]]; then paths+=("usgs/$2"); fi
        set -o noclobber
        tar -C "$state" -czf - "${paths[@]}" > "$destination/$2.tar.gz"
        printf 'Private evidence archive %s/%s.tar.gz\n' "$destination" "$2"
        ;;
    *)
        printf '%s\n' 'Unknown operation. Use --help.' >&2
        exit 2
        ;;
esac
