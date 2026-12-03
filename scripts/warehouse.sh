#!/usr/bin/env bash
set -euo pipefail

if [[ "$#" != 1 || "$1" != verify ]]; then
    printf '%s\n' 'Usage: bash scripts/warehouse.sh verify' >&2
    exit 2
fi
umask 077
script_path="${BASH_SOURCE[0]}"
[[ "$script_path" == */* ]] || script_path="./$script_path"
repo="$(cd -- "${script_path%/*}/.." && pwd -P)"
run="$(date -u +%Y%m%dt%H%M%Sz)-$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"
project="water-warehouse-$run"
report="$repo/artifacts/warehouse/$project"
mkdir -p -- "$repo/artifacts/warehouse"
mkdir -- "$report"
printf 'Private evidence directory artifacts/warehouse/%s\n' "$project"
phase=prerequisites
scratch=""
registered=0
# Retained Phase 2C local image ID and PostgreSQL repository digest.
app_image="sha256:ce6f3087b11e8062d39a6a5d52dc225729de97a0866787f79f4043826b704f95"
export WATER_POSTGRES_IMAGE="docker.io/library/postgres@sha256:1eff563f6c868b9b433566e9f3cf6e5c79fbd3b95bf70ec7277d376cdbfc50d7"

prerequisite_failure() {
    printf 'Prerequisite failed: %s\n' "$*" > "$report/prerequisite-error.txt"
    printf 'Prerequisite failed: %s\n' "$*" >&2
    exit 1
}

inspect_image() {
    local reference="$1" identity
    identity="$(timeout 15s docker image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}}' "$reference")" \
        || prerequisite_failure "docker image inspect $reference"
    printf '%s %s\n' "$reference" "$identity" >> "$report/images.txt"
}

cleanup() {
    local result=$?
    local cleanup_status=not_created
    trap - EXIT
    set +e
    if [[ "$registered" == 1 ]]; then
        cleanup_status=passed
        local owner postgres_container
        postgres_container="$(timeout 10s "${compose[@]}" ps -a -q postgres 2>/dev/null)"
        if [[ -n "$postgres_container" ]]; then
            timeout 10s docker inspect --format \
                '{{.State.Status}} exit={{.State.ExitCode}}{{with .State.Health}} health={{.Status}}{{end}}' \
                "$postgres_container" > "$report/postgres-state.txt" 2>/dev/null
        fi
        owner="$(timeout 10s docker inspect --format '{{index .Config.Labels "water.validation.project"}}' "$project-check" 2>/dev/null)"
        if [[ "$owner" == "$project" ]]; then
            timeout 20s docker rm -f "$project-check" >> "$report/cleanup.txt" 2>&1 || cleanup_status=failed
        fi
        timeout --kill-after=5s 45s "${compose[@]}" down --volumes >> "$report/cleanup.txt" 2>&1 || cleanup_status=failed
        local containers volumes networks
        containers="$(timeout 10s docker ps -aq --filter "label=com.docker.compose.project=$project")" || cleanup_status=failed
        volumes="$(timeout 10s docker volume ls -q --filter "label=com.docker.compose.project=$project")" || cleanup_status=failed
        networks="$(timeout 10s docker network ls -q --filter "label=com.docker.compose.project=$project")" || cleanup_status=failed
        if [[ -n "$containers$volumes$networks" ]]; then cleanup_status=failed; fi
    fi
    if [[ "$scratch" == /tmp/water-warehouse.* && -d "$scratch" && ! -L "$scratch" && -O "$scratch" ]]; then
        rm -rf -- "$scratch" || cleanup_status=failed
    fi
    local status=passed
    if [[ "$result" != 0 || "$cleanup_status" == failed ]]; then
        status=failed
        result=1
    fi
    printf '{"status":"%s","last_stage":"%s","cleanup":"%s"}\n' "$status" "$phase" "$cleanup_status" > "$report/report.json"
    printf 'Warehouse gate %s at %s. Cleanup %s.\n' "$status" "$phase" "$cleanup_status"
    exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

[[ "$WATER_POSTGRES_IMAGE" =~ ^docker\.io/library/postgres@sha256:[0123456789abcdef]{64}$ ]] \
    || prerequisite_failure 'validate PostgreSQL repository digest (invalid reference redacted)'
[[ "$app_image" =~ ^sha256:[0123456789abcdef]{64}$ ]] \
    || prerequisite_failure 'validate Python local image ID (invalid reference redacted)'

[[ "$(uname -s)" == Linux && "$(uname -m)" == x86_64 ]]
for command in docker findmnt timeout od tr; do command -v "$command" >/dev/null; done
[[ "$(findmnt -n -o FSTYPE -T /tmp)" =~ ^(ext4|xfs|btrfs|tmpfs)$ ]]
[[ -f "$repo/artifacts/acquisition/20261203T104331Z-4b57f589f8f6.tar.gz" ]]
[[ -f "$repo/artifacts/acquisition/20261203T105152Z-98ffcaaa6c25.tar.gz" ]]
timeout 15s docker version --format '{{.Server.Version}} {{.Server.Os}}/{{.Server.Arch}}' > "$report/docker.txt" \
    || prerequisite_failure 'docker version'
timeout 15s docker compose version >> "$report/docker.txt" || prerequisite_failure 'docker compose version'
inspect_image "$WATER_POSTGRES_IMAGE"
inspect_image "$app_image"

scratch="$(mktemp -d /tmp/water-warehouse.XXXXXXXX)"
export WATER_ROLE_ENV="$scratch/database.env"
export WATER_VALIDATION=1
password() { od -An -N24 -tx1 /dev/urandom | tr -d ' \n'; }
admin="$(password)" owner="$(password)" ingest="$(password)" analyst="$(password)"
printf 'POSTGRES_PASSWORD=%s\nWATER_OWNER_PASSWORD=%s\nWATER_INGEST_PASSWORD=%s\nWATER_ANALYST_PASSWORD=%s\n' \
    "$admin" "$owner" "$ingest" "$analyst" > "$WATER_ROLE_ENV"
printf 'postgres:5432:*:water_owner:%s\npostgres:5432:*:water_ingest:%s\npostgres:5432:*:water_analyst:%s\n' \
    "$owner" "$ingest" "$analyst" > "$scratch/pgpass"
unset admin owner ingest analyst
compose=(docker compose --project-name "$project" --env-file "$WATER_ROLE_ENV" -f "$repo/warehouse/local/compose.yaml")
common=(docker run --rm --pull never --platform linux/amd64 --init --read-only --cap-drop ALL
    --security-opt no-new-privileges --cpus 0.75 --memory 256m --pids-limit 64
    --tmpfs /tmp:rw,nosuid,nodev,size=32m --user "$(id -u):$(id -g)"
    --workdir /repo --env PYTHONPATH=/repo/src:/repo/tests/unit --env PGPASSFILE=/work/pgpass
    --env WATER_DB_HOST=postgres --env PSYCOPG_IMPL=binary
    --mount "type=bind,src=$scratch,dst=/work"
    --mount "type=bind,src=$repo/src,dst=/repo/src,readonly"
    --mount "type=bind,src=$repo/config,dst=/repo/config,readonly"
    --mount "type=bind,src=$repo/scripts/warehouse_gate.py,dst=/repo/scripts/warehouse_gate.py,readonly"
    --mount "type=bind,src=$repo/tests/unit/warehouse_fixtures.py,dst=/repo/tests/unit/warehouse_fixtures.py,readonly"
    --mount "type=bind,src=$repo/warehouse/migrations,dst=/repo/warehouse/migrations,readonly"
    --mount "type=bind,src=$repo/artifacts/acquisition/20261203T104331Z-4b57f589f8f6.tar.gz,dst=/archives/20261203T104331Z-4b57f589f8f6.tar.gz,readonly"
    --mount "type=bind,src=$repo/artifacts/acquisition/20261203T105152Z-98ffcaaa6c25.tar.gz,dst=/archives/20261203T105152Z-98ffcaaa6c25.tar.gz,readonly"
    --label "water.validation.project=$project" --name "$project-check"
    --entrypoint /opt/airflow/gate-venv/bin/python)

phase=artifact_and_runtime_preflight
timeout --kill-after=5s 30s "${common[@]}" --network none "$app_image" -B scripts/warehouse_gate.py preflight > "$report/preflight.ndjson"
phase=database_start
registered=1
timeout --kill-after=5s 85s "${compose[@]}" up -d --pull never --wait --wait-timeout 70 postgres > "$scratch/compose-start.log" 2>&1
before="$(timeout 10s "${compose[@]}" ps -q postgres)"
phase=postgresql_gate
timeout --kill-after=10s 180s "${common[@]}" --network "${project}_default" "$app_image" -B scripts/warehouse_gate.py run > "$report/checks.ndjson"
phase=database_recreate
timeout --kill-after=5s 85s "${compose[@]}" up -d --pull never --force-recreate --wait --wait-timeout 70 postgres > "$scratch/compose-recreate.log" 2>&1
after="$(timeout 10s "${compose[@]}" ps -q postgres)"
[[ -n "$before" && -n "$after" && "$before" != "$after" ]]
phase=persistence_check
timeout --kill-after=5s 35s "${common[@]}" --network "${project}_default" "$app_image" -B scripts/warehouse_gate.py persistence > "$report/persistence.ndjson"
cp -- "$scratch/fingerprints.json" "$report/database-fingerprints.json"
phase=complete
