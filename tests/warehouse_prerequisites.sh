#!/usr/bin/env bash
# Exercise the real preflight with Docker calls stubbed out.
set -euo pipefail

repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
test_root="$(mktemp -d /tmp/test-water-warehouse.XXXXXXXX)"
trap 'if [[ "$test_root" == /tmp/test-water-warehouse.* && -d "$test_root" && ! -L "$test_root" && -O "$test_root" ]]; then rm -rf -- "$test_root"; fi' EXIT

postgres_reference="docker.io/library/postgres@sha256:1eff563f6c868b9b433566e9f3cf6e5c79fbd3b95bf70ec7277d376cdbfc50d7"
python_reference="sha256:ce6f3087b11e8062d39a6a5d52dc225729de97a0866787f79f4043826b704f95"

uname() { if [[ "$1" == -s ]]; then printf 'Linux\n'; else printf 'x86_64\n'; fi; }
findmnt() { printf 'ext4\n'; }
timeout() {
    if [[ "$1" == --kill-after=* ]]; then shift; fi
    shift
    "$@"
}
docker() {
    printf '%s\n' "$*" >> "$case_dir/docker-calls"
    if [[ "$1 $2" == 'image inspect' ]]; then
        [[ "$4" == '{{.Id}} {{.Os}}/{{.Architecture}}' ]] || return 1
        [[ "$5" == "$postgres_reference" || "$5" == "$python_reference" ]] || return 1
        if [[ "$5" == "$missing_image" ]]; then return 1; fi
        printf '%s linux/amd64\n' "${5##*@}"
    elif [[ "$1" == compose && " $* " == *' up '* ]]; then
        [[ "$(printenv WATER_POSTGRES_IMAGE)" == "$postgres_reference" ]] || return 1
        grep -Fxq '    image: "${WATER_POSTGRES_IMAGE:?validated PostgreSQL image reference required}"' "$7"
    elif [[ "$1" == compose && " $* " == *' ps -q postgres '* ]]; then
        printf 'stub-postgres\n'
    fi
}

prepare_case() {
    case_dir="$test_root/$1"
    missing_image=""
    mkdir -p -- "$case_dir/scripts" "$case_dir/warehouse/local" "$case_dir/artifacts/acquisition"
    cp -- "$repo/scripts/warehouse.sh" "$case_dir/scripts/"
    cp -- "$repo/warehouse/local/compose.yaml" "$case_dir/warehouse/local/"
    touch -- "$case_dir/artifacts/acquisition/20261203T104331Z-4b57f589f8f6.tar.gz"
    touch -- "$case_dir/artifacts/acquisition/20261203T105152Z-98ffcaaa6c25.tar.gz"
}

run_gate() {
    local status=0
    # Capture the runner's status without suppressing its errexit inside the subshell.
    set +e
    (source "$case_dir/scripts/warehouse.sh" verify) > "$case_dir/output" 2>&1
    status=$?
    set -e
    reports=("$case_dir"/artifacts/warehouse/*)
    [[ "$status" == "$1" && "${#reports[@]}" == 1 ]] || { cat "$case_dir/output"; return 1; }
    evidence="${reports[0]}"
}

reject_reference() {
    local name="$1" variable="$2" invalid="$3" diagnostic="$4"
    prepare_case "$name"
    sed -i "s|^\(export \)\?$variable=.*|\1$variable=\"$invalid\"|" "$case_dir/scripts/warehouse.sh"
    run_gate 1
    [[ ! -e "$case_dir/docker-calls" ]]
    grep -Fxq "Prerequisite failed: validate $diagnostic (invalid reference redacted)" "$evidence/prerequisite-error.txt"
    grep -Fxq '{"status":"failed","last_stage":"prerequisites","cleanup":"not_created"}' "$evidence/report.json"
}

reject_reference short WATER_POSTGRES_IMAGE "${postgres_reference/70ec/70c}" 'PostgreSQL repository digest'
reject_reference long WATER_POSTGRES_IMAGE "${postgres_reference/70ec/70e6c}" 'PostgreSQL repository digest'
reject_reference prefix app_image "${python_reference/sha256/sha512}" 'Python local image ID'
reject_reference nonhex app_image "${python_reference%?}z" 'Python local image ID'
reject_reference tag WATER_POSTGRES_IMAGE 'docker.io/library/postgres:17.12-bookworm' 'PostgreSQL repository digest'
reject_reference repository_id app_image "water-compat@${python_reference}" 'Python local image ID'

for image in postgres python; do
    prepare_case "missing-$image"
    if [[ "$image" == postgres ]]; then missing_image="$postgres_reference"; else missing_image="$python_reference"; fi
    run_gate 1
    grep -Fxq "Prerequisite failed: docker image inspect $missing_image" "$evidence/prerequisite-error.txt"
    grep -Fxq '{"status":"failed","last_stage":"prerequisites","cleanup":"not_created"}' "$evidence/report.json"
done

prepare_case valid
# An inherited value must not override the reviewed pin.
export WATER_POSTGRES_IMAGE=postgres:latest
# Stop after the first Compose input check by returning two identical container IDs.
run_gate 1
grep -Fxq '{"status":"failed","last_stage":"database_recreate","cleanup":"passed"}' "$evidence/report.json"
grep -Fxq "$postgres_reference ${postgres_reference##*@} linux/amd64" "$evidence/images.txt"
grep -Fxq "$python_reference $python_reference linux/amd64" "$evidence/images.txt"
grep -Fq -- "--network none $python_reference -B scripts/warehouse_gate.py preflight" "$case_dir/docker-calls"
printf '9 warehouse prerequisite cases passed (Docker stub).\n'
