#!/usr/bin/env bash
set -euo pipefail
umask 077
repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
# shellcheck source=runtime-images.sh
source "$repo/scripts/runtime-images.sh"
export WATER_REPO="$repo"
unset WATER_VALIDATION WATER_SCHEDULE_ENABLED WATER_LIVE_AUTHORIZED
export WATER_ORCHESTRATION_MODE=disabled
dag=water_reliability_pipeline
fixture_dag=water_reliability_verification
state_home="${XDG_STATE_HOME:-$HOME/.local/state}/water-reliability/orchestration"
base="$repo/orchestration/local/compose.yaml"
archive="$repo/orchestration/local/archive.yaml"
project=water-orchestration
scope=""
report=""
registered=0

require_host() {
    [[ "$(uname -s)" == Linux && "$(uname -m)" == x86_64 ]]
    for program in docker od tr timeout findmnt tar; do command -v "$program" >/dev/null; done
    [[ "$WATER_POSTGRES_IMAGE" =~ ^docker\.io/library/postgres@sha256:[0-9a-f]{64}$ ]]
    [[ "$WATER_WORKER_IMAGE" =~ ^sha256:[0-9a-f]{64}$ ]]
    [[ "$WATER_AIRFLOW_BASE_IMAGE" =~ ^docker\.io/apache/airflow@sha256:[0-9a-f]{64}$ ]]
    local reference identity
    timeout 15s docker version --format '{{.Server.Version}} {{.Server.Os}}/{{.Server.Arch}}'
    timeout 15s docker compose version
    for reference in "$WATER_POSTGRES_IMAGE" "$WATER_WORKER_IMAGE" "$WATER_AIRFLOW_BASE_IMAGE"; do
        identity="$(timeout 15s docker image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}}' "$reference")" \
            || { printf 'Retained image unavailable: %s\n' "$reference" >&2; return 1; }
        [[ "$identity" == "${reference##*@} linux/amd64" ]] || return 1
        printf '%s %s\n' "$reference" "$identity"
    done
}

password() { od -An -N24 -tx1 /dev/urandom | tr -d ' \n'; }

prepare_secrets() {
    local target="$1" role value name
    if [[ -f "$target/.env" ]]; then
        for name in database.env worker.env owner.env ui-passwords.json; do
            [[ -f "$target/$name" && ! -L "$target/$name" ]] || return 1
        done
        return
    fi
    [[ -z "$(find "$target" -mindepth 1 -maxdepth 1 -print -quit)" ]] || return 1
    for role in OWNER INGEST ANALYST FREEZE DBT PUBLISH READER AIRFLOW ORCHESTRATE; do
        value="$(password)"
        printf 'WATER_%s_PASSWORD=%s\n' "$role" "$value" >> "$target/database.env"
        case "$role" in
            OWNER) printf 'WATER_OWNER_PASSWORD=%s\n' "$value" > "$target/owner.env" ;;
            AIRFLOW) printf 'WATER_AIRFLOW_PASSWORD=%s\n' "$value" >> "$target/compose-secrets" ;;
            ANALYST) ;;
            *) printf 'WATER_%s_PASSWORD=%s\n' "$role" "$value" >> "$target/worker.env" ;;
        esac
        if [[ "$role" == DBT ]]; then
            printf 'DBT_ENV_SECRET_WATER_DBT=%s\n' "$value" >> "$target/worker.env"
        fi
    done
    printf 'POSTGRES_PASSWORD=%s\n' "$(password)" >> "$target/database.env"
    printf '{"water-admin":"%s"}\n' "$(password)" > "$target/ui-passwords.json"
    # Only the API container sees this file. On the host its parent directory is mode 0700.
    chmod 0444 "$target/ui-passwords.json"
    local fernet
    fernet="$(head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '\n')"
    printf 'WATER_FERNET=%s\nWATER_JWT=%s\nWATER_API_SECRET=%s\n' \
        "$fernet" "$(password)" "$(password)" >> "$target/compose-secrets"
    mv -- "$target/compose-secrets" "$target/.env"
}

compose_for() {
    export WATER_STATE="$1"
    shift
    compose=(docker compose --project-name "$project" --env-file "$WATER_STATE/.env" -f "$base" "$@")
}

dc() {
    local duration="$1"
    shift
    timeout --kill-after=5s "$duration" "${compose[@]}" "$@"
}

scheduler() { dc "$1" exec -T -w /repo scheduler "${@:2}"; }
runtime_python=/opt/airflow/gate-venv/bin/python
gate=/fixture/gate.py

metadata() {
    dc 20s exec -T postgres bash -ec 'export PGPASSWORD="$WATER_AIRFLOW_PASSWORD"
        exec psql -XAt -v ON_ERROR_STOP=1 -h 127.0.0.1 -U water_airflow -d water_airflow -c "$1"' _ "$1"
}

initialize() {
    dc 20s config --quiet
    dc 130s up -d --wait --wait-timeout 115 postgres
    dc 100s run --rm -T --interactive=false --no-deps migrate
}

start() {
    dc 155s up -d --wait --wait-timeout 140 api processor scheduler
}

record_readiness() {
    local outcome="$1" started="$2" service probe id state
    local format='{{.State.Status}}{{printf "\t"}}{{.RestartCount}}{{printf "\t"}}{{if .State.Health}}{{.State.Health.Status}}{{printf "\t"}}{{.State.Health.FailingStreak}}{{printf "\t"}}{{len .State.Health.Log}}{{range .State.Health.Log}}{{printf "\t"}}{{.ExitCode}}{{end}}{{end}}'
    {
        printf 'operation\tcompose up --wait\nexit_code\t%s\nelapsed_seconds\t%s\n' "$outcome" "$((SECONDS - started))"
        printf 'service\tprobe\tcontainer_state\trestarts\thealth\tfailing_streak\tretained_probes\tprobe_exit_codes...\n'
        for service in postgres api processor scheduler; do
            case "$service" in
                postgres) probe=pg_isready ;;
                api) probe=api_monitor_http ;;
                processor) probe=DagProcessorJob ;;
                scheduler) probe=scheduler_heartbeat_http ;;
            esac
            id="$(dc 5s ps -a -q "$service" 2>/dev/null)" || id=""
            if [[ "$id" =~ ^[a-f0-9]{12,64}$ ]]; then
                state="$(timeout 5s docker inspect --format "$format" "$id" 2>/dev/null)" || state=inspect_failed
            else
                state=container_unavailable
            fi
            printf '%s\t%s\t%s\n' "$service" "$probe" "$state"
        done
    } > "$report/readiness.tsv"
    if [[ "$outcome" != 0 ]]; then
        printf 'Service startup exited %s. See start.txt, readiness.tsv and compose.log in the evidence directory.\n' "$outcome" >&2
    fi
}

resource_sample() {
    local containers
    containers="$(dc 15s ps -q postgres api processor scheduler)"
    [[ -n "$containers" ]] || return 1
    timeout 20s docker stats --no-stream --format '{{json .}}' $containers
}

inventory_resources() {
    local kind="$1"
    local flags=()
    if [[ "$kind" == container ]]; then flags=(-a); fi
    timeout 15s docker "$kind" ls -q "${flags[@]}" --filter "label=com.docker.compose.project=$project"
}

cleanup_gate() {
    local result=$? cleanup=not_created kind ids
    trap - EXIT
    trap ':' HUP INT TERM
    set +e
    if [[ "$stage" == worker && -s "$report/progress.tsv" ]]; then
        local recorded_seconds recorded_stage
        read -r recorded_seconds recorded_stage < <(tail -n 1 "$report/progress.tsv")
        if [[ "$recorded_stage" =~ ^[a-z_]+$ ]]; then stage="$recorded_stage"; fi
    fi
    if [[ "$registered" == 1 && "$project" =~ ^water-orch-gate-[0-9]{8}t[0-9]{6}z-[a-f0-9]{8}$ ]]; then
        cleanup=passed
        dc 15s ps -a --format json > "$report/services-final.json" 2>&1
        dc 10s logs --no-color --tail 150 > "$report/compose.log" 2>&1
        if [[ "$stage" != complete ]]; then
            bundle_evidence dbt /opt/airflow/gate/evidence 15s >> "$report/export.txt" 2>&1 || :
            bundle_evidence tasks /opt/airflow/logs 15s >> "$report/export.txt" 2>&1 || :
        fi
        dc 45s down --volumes >> "$report/cleanup.txt" 2>&1 || cleanup=failed
        for kind in container volume network; do
            ids="$(inventory_resources "$kind")" || cleanup=failed
            printf '%s\t%s\n' "$kind" "$ids" >> "$report/resources-after-cleanup.tsv"
            [[ -z "$ids" ]] || cleanup=failed
        done
    fi
    if [[ "$scope" == /tmp/water-orch-gate.* && -d "$scope" && ! -L "$scope" && -O "$scope" ]]; then
        rm -rf -- "$scope" || cleanup=failed
    fi
    local status=passed
    if [[ "$result" != 0 || "$cleanup" != passed || "$stage" != complete ]]; then
        status=failed
        if [[ "$result" == 0 ]]; then result=1; fi
    fi
    printf '{"status":"%s","stage":"%s","cleanup":"%s","exit_code":%s,"elapsed_seconds":%s,"scope":"%s"}\n' \
        "$status" "$stage" "$cleanup" "$result" "$SECONDS" "$gate_mode" > "$report/report.json"
    if [[ "$?" != 0 ]]; then
        printf 'Unable to write orchestration report.\n' >&3
        status=failed
        if [[ "$result" == 0 ]]; then result=1; fi
    fi
    printf 'Orchestration gate %s at %s. Cleanup %s. Exit %s. Evidence artifacts/orchestration/%s\n' \
        "$status" "$stage" "$cleanup" "$result" "$project" >&3
    exit "$result"
}

mark_stage() {
    stage="$1"
    printf '%s\t%s\n' "$SECONDS" "$stage" >> "$report/progress.tsv"
}

record_worker_exit() {
    local code="$1" line="$2"
    printf 'Stage %s exited %s at runner line %s.\n' "$stage" "$code" "$line" >&2
}


probe_airflow_version() {
    local started="$SECONDS" observed result=0
    observed="$(scheduler 20s airflow version 2>/dev/null)" || result=$?
    if [[ ! "$observed" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        observed=missing_or_unexpected_output
    fi
    printf 'operation\tairflow version (scheduler base runtime)\nexpected\t3.4.0\nactual\t%s\ncommand_exit_code\t%s\nelapsed_seconds\t%s\n' \
        "$observed" "$result" "$((SECONDS - started))"
    if [[ "$result" != 0 ]]; then return "$result"; fi
    [[ "$observed" == 3.4.0 ]]
}

wait_dags() {
    local started="$SECONDS" count attempt=0 query
    local deadline=$((SECONDS + 100))
    query="SELECT count(*) FROM dag d
           WHERE d.dag_id IN ('$dag','$fixture_dag') AND d.is_paused
           AND EXISTS (SELECT 1 FROM serialized_dag s WHERE s.dag_id = d.dag_id)"
    printf 'attempt\telapsed_seconds\tpaused_serialized_dags\n' > "$report/registration-probes.tsv"
    while :; do
        attempt=$((attempt + 1))
        count="$(metadata "$query")" || return
        printf '%s\t%s\t%s\n' "$attempt" "$((SECONDS - started))" "$count" >> "$report/registration-probes.tsv"
        if [[ "$count" == 2 ]]; then break; fi
        if [[ "$SECONDS" -ge "$deadline" ]]; then
            scheduler 30s airflow dags list-import-errors -o json > "$report/import-errors.json" || :
            printf 'Paused DAG registration and serialization did not reach 2 after %s polls.\n' "$attempt" >&2
            return 1
        fi
        sleep 3
    done
    scheduler 30s airflow dags list-import-errors -o json > "$report/import-errors.json"
    [[ "$(metadata 'SELECT count(*) FROM import_error')" == 0 ]]
    scheduler 30s airflow config get-value core executor > "$report/executor.txt"
    grep -Fxq LocalExecutor "$report/executor.txt"
    scheduler 30s airflow dags list -o json > "$report/dags.json"
    scheduler 30s airflow tasks list "$dag" > "$report/production-tasks.txt"
    scheduler 30s airflow tasks list "$fixture_dag" > "$report/verification-tasks.txt"
    scheduler 20s "$runtime_python" -B -c \
        'from water_reliability.orchestration.state import TASKS; print(*sorted(TASKS), sep=chr(10))' \
        > "$report/expected-tasks.txt"
    cmp "$report/expected-tasks.txt" "$report/production-tasks.txt"
    cmp "$report/expected-tasks.txt" "$report/verification-tasks.txt"
    local api_status
    api_status="$(scheduler 10s curl --silent --max-time 5 --output /dev/null \
        --write-out '%{http_code}' http://api:8080/api/v2/dags)"
    printf 'Internal API unauthenticated DAG listing HTTP %s\n' "$api_status" > "$report/api-access.txt"
    [[ "$api_status" == 401 || "$api_status" == 403 ]]
}

run_case() {
    local name="$1" cutoff="$2" expected="$3" which="$4" database="$5" state deadline started
    mark_stage "$name"
    scheduler 35s airflow dags trigger "$which" --run-id "$name" --conf "{\"cutoff\":\"$cutoff\"}" \
        > "$report/$name-trigger.txt"
    started="$SECONDS"
    deadline=$((SECONDS + 190))
    printf 'elapsed_seconds\tstate\n' > "$report/$name-polls.tsv"
    while :; do
        state="$(metadata "SELECT state FROM dag_run WHERE dag_id='$which' AND run_id='$name'")"
        printf '%s\t%s\n' "$((SECONDS - started))" "$state" >> "$report/$name-polls.tsv"
        if [[ "$state" == success || "$state" == failed || "$SECONDS" -ge "$deadline" ]]; then break; fi
        sleep 3
    done
    metadata "SELECT row_to_json(x) FROM (
        SELECT dag_id,run_id,run_type,state,conf,start_date,end_date
        FROM dag_run WHERE dag_id='$which' AND run_id='$name'
        ) x" > "$report/$name-run.json"
    metadata "SELECT row_to_json(x) FROM (
        SELECT dag_id,run_id,task_id,state,try_number,start_date,end_date
        FROM task_instance WHERE dag_id='$which' AND run_id='$name' ORDER BY start_date,task_id
        ) x" > "$report/$name-tasks.ndjson"
    [[ "$state" == "$expected" ]]
    if [[ "$state" == success ]]; then
        [[ "$(metadata "SELECT count(*) FROM task_instance WHERE dag_id='$which' AND run_id='$name' AND state='success'")" == 9 ]]
        [[ "$(metadata "SELECT count(*) FROM (
            SELECT start_date,lag(end_date) OVER (ORDER BY start_date) prior
            FROM task_instance WHERE dag_id='$which' AND run_id='$name'
        ) x WHERE start_date < prior")" == 0 ]]
    else
        [[ "$(metadata "SELECT count(*) FROM task_instance WHERE dag_id='$which' AND run_id='$name' AND task_id='report' AND state='upstream_failed'")" == 1 ]]
    fi
    scheduler 45s env WATER_DB_NAME="$database" "$runtime_python" -B "$gate" check "$name" \
        > "$report/$name-application.json"
}

verify() {
    local tag
    gate_mode="$1"
    tag="$(date -u +%Y%m%dt%H%M%Sz)-$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"
    project="water-orch-gate-$tag"
    report="$repo/artifacts/orchestration/$project"
    mkdir -p -- "$repo/artifacts/orchestration"
    mkdir -- "$report"
    stage=prerequisites
    exec 3>&1
    trap cleanup_gate EXIT
    trap 'exit 129' HUP
    trap 'exit 130' INT
    trap 'exit 143' TERM
    printf 'Private evidence directory artifacts/orchestration/%s\n' "$project" >&3
    require_host > "$report/runtime.txt" 2>&1
    [[ "$(findmnt -n -o FSTYPE -T /tmp)" =~ ^(ext4|xfs|btrfs|tmpfs)$ ]]
    scope="$(mktemp -d /tmp/water-orch-gate.XXXXXXXX)"
    prepare_secrets "$scope"
    export WATER_VALIDATION=1 WATER_ORCHESTRATION_MODE=archive
    compose_for "$scope" -f "$archive" -f "$repo/orchestration/local/verification.yaml"
    local kind ids
    for kind in container volume network; do
        ids="$(inventory_resources "$kind")"
        [[ -z "$ids" ]] || return 1
    done
    registered=1
    stage=worker
    local worker_result=0 remaining=$((32 * 60 - SECONDS))
    if (( remaining <= 0 )); then return 124; fi
    timeout --kill-after=5s "${remaining}s" bash "$repo/scripts/orchestration.sh" _verify "$project" "$scope" "$gate_mode" \
        < /dev/null > "$report/runner.log" 2>&1 3>&- || worker_result=$?
    printf 'Verification worker exit code %s.\n' "$worker_result" >> "$report/runner.log"
    return "$worker_result"
}

bundle_evidence() {
    local name="$1" source="$2" copy_timeout="$3" staging result=0 target
    target="$report/$name.tar.gz"
    [[ ! -f "$target" ]] || return 0
    staging="$(mktemp -d "$scope/export.XXXXXXXX")" || return
    # Copy individual files on Linux, then write one sequential archive to the workspace.
    dc "$copy_timeout" cp "scheduler:$source/." "$staging" || result=$?
    if (( result != 0 )); then
        printf 'Evidence copy %s exited %s. Retaining the staged subset.\n' "$name" "$result" >&2
        timeout --kill-after=5s 10s tar -czf "$report/$name.${staging##*.}.partial.tar.gz" -C "$staging" . || :
        return "$result"
    fi
    timeout --kill-after=5s 10s tar -czf "$target.tmp" -C "$staging" . || return
    mv -f -- "$target.tmp" "$target"
}

export_gate_evidence() {
    mark_stage evidence_export
    bundle_evidence dbt /opt/airflow/gate/evidence 30s > "$report/export-success.txt" 2>&1
    bundle_evidence tasks /opt/airflow/logs 30s >> "$report/export-success.txt" 2>&1
}

verify_worker() {
    project="$1"
    scope="$2"
    local gate_mode="$3"
    [[ "$gate_mode" == startup || "$gate_mode" == archive || "$gate_mode" == full ]]
    [[ "$project" =~ ^water-orch-gate-[0-9]{8}t[0-9]{6}z-[a-f0-9]{8}$ ]]
    [[ "$scope" == /tmp/water-orch-gate.* && -d "$scope" && ! -L "$scope" && -O "$scope" ]]
    report="$repo/artifacts/orchestration/$project"
    [[ -d "$report" && ! -L "$report" && -f "$report/runtime.txt" ]]
    export WATER_VALIDATION=1 WATER_ORCHESTRATION_MODE=archive
    compose_for "$scope" -f "$archive" -f "$repo/orchestration/local/verification.yaml"
    set -E
    trap 'record_worker_exit "$?" "$LINENO"' ERR
    trap 'record_worker_exit 129 "$LINENO"; exit 129' HUP
    trap 'record_worker_exit 130 "$LINENO"; exit 130' INT
    trap 'record_worker_exit 143 "$LINENO"; exit 143' TERM

    mark_stage initialize
    initialize > "$report/initialize.txt" 2>&1
    mark_stage archive_import
    dc 45s run --rm -T --interactive=false --no-deps archive > "$report/archive-import.txt" 2>&1
    mark_stage readiness
    local startup_at="$SECONDS" startup_result=0
    start > "$report/start.txt" 2>&1 || startup_result=$?
    record_readiness "$startup_result" "$startup_at"
    if [[ "$startup_result" != 0 ]]; then return "$startup_result"; fi
    resource_sample > "$report/resources-ready.ndjson" 2>&1 || :
    mark_stage runtime_preflight
    probe_airflow_version > "$report/airflow-runtime.tsv"
    scheduler 65s env PYTHONPATH=/repo/src:/repo/tests/unit WATER_DB_NAME=water_synthetic \
        "$runtime_python" -B "$gate" prepare > "$report/preflight.txt" 2>&1
    mark_stage registration
    wait_dags > "$report/registration.txt" 2>&1
    if [[ "$gate_mode" == startup ]]; then
        [[ "$(metadata 'SELECT count(*) FROM dag_run')" == 0 ]]
        mark_stage complete
        return 0
    fi
    mark_stage dag_activation
    scheduler 30s airflow dags unpause "$dag"
    if [[ "$gate_mode" == full ]]; then
        scheduler 30s airflow dags unpause "$fixture_dag"
    fi

    run_case archive 2026-11-15T01:00:00Z success "$dag" water_warehouse
    if [[ "$gate_mode" == archive ]]; then
        [[ "$(metadata 'SELECT count(*) FROM dag_run')" == 1 ]]
        [[ "$(metadata "SELECT is_paused FROM dag WHERE dag_id='$fixture_dag'")" == t ]]
        export_gate_evidence
        mark_stage complete
        return 0
    fi
    run_case initial 2024-02-29T01:00:00Z success "$fixture_dag" water_synthetic
    run_case incomplete 2024-02-29T02:00:00Z failed "$fixture_dag" water_synthetic
    mark_stage scheduler_interruption
    dc 35s stop -t 15 scheduler processor > "$report/stop.txt" 2>&1
    dc 150s up -d --wait --wait-timeout 135 processor scheduler > "$report/restart.txt" 2>&1
    run_case busy 2024-02-29T04:00:00Z failed "$fixture_dag" water_synthetic
    run_case catchup 2024-02-29T04:00:00Z success "$fixture_dag" water_synthetic
    run_case quality 2024-02-29T04:00:00Z failed "$fixture_dag" water_synthetic
    run_case stale 2024-02-29T04:00:00Z failed "$fixture_dag" water_synthetic
    run_case publish_busy 2024-02-29T05:00:00Z failed "$fixture_dag" water_synthetic
    run_case lost_ack 2024-02-29T05:00:00Z success "$fixture_dag" water_synthetic
    run_case rate 2024-02-29T06:00:00Z failed "$fixture_dag" water_synthetic
    resource_sample > "$report/resources-after-cases.ndjson" 2>&1 || :
    mark_stage quota_boundaries
    scheduler 60s env PYTHONPATH=/repo/src:/repo/tests/unit WATER_DB_NAME=water_synthetic \
        "$runtime_python" -B "$gate" quota-boundary > "$report/quota-boundary.json"

    mark_stage focused_persistence
    local side side_id
    for side in before after; do
        side_id="$(dc 15s ps -q postgres)"
        [[ -n "$side_id" ]]
        printf '%s\n' "$side_id" > "$report/postgres-$side.txt"
        scheduler 45s env PYTHONPATH=/repo/src:/repo/tests/unit WATER_DB_NAME=water_synthetic \
            "$runtime_python" -B "$gate" snapshot > "$report/persistence-$side.json"
        metadata "SELECT dag_id || '|' || run_id || '|' || state FROM dag_run ORDER BY dag_id,run_id" \
            > "$report/airflow-$side.tsv"
        if [[ "$side" == before ]]; then
            dc 120s up -d --force-recreate --wait --wait-timeout 105 postgres \
                > "$report/recreate.txt" 2>&1
        fi
    done
    [[ "$(cat "$report/postgres-before.txt")" != "$(cat "$report/postgres-after.txt")" ]]
    cmp "$report/airflow-before.tsv" "$report/airflow-after.tsv"
    cmp "$report/persistence-before.json" "$report/persistence-after.json"
    export_gate_evidence
    mark_stage complete
}

operation="${1:-help}"
case "$operation" in
    verify) [[ "$#" == 1 ]]; verify full ;;
    verify-startup) [[ "$#" == 1 ]]; verify startup ;;
    verify-archive) [[ "$#" == 1 ]]; verify archive ;;
    _verify) [[ "$#" == 4 ]]; verify_worker "$2" "$3" "$4" ;;
    prerequisites) require_host ;;
    live-validate|historical-bootstrap|historical-plan|historical-status|historical-validation-audit|historical-publish|refresh|refresh-publish|refresh-replay)
        if [[ ! -f "$state_home/.initialized" || ! -f "$state_home/.env" ]]; then
            printf 'Initialize the persistent platform and import the reviewed archive first.\n' >&2
            exit 1
        fi
        compose_for "$state_home" -f "$repo/orchestration/local/historical.yaml"
        shift
        service=historical
        interactive=false
        input=/dev/null
        case "$operation" in
            live-validate|historical-bootstrap|refresh)
                [[ "${1:-}" == --live ]]
                if [[ "$operation" == live-validate ]]; then
                    [[ "$#" == 1 ]]
                    command=validate-key
                elif [[ "$operation" == refresh ]]; then
                    [[ "$#" == 1 ]]
                    command=refresh
                else
                    bootstrap_args=("$@")
                    shift
                    cap=30
                    if [[ "${1:-}" == --bootstrap-quota ]]; then
                        cap=250
                        shift
                    fi
                    if [[ "$#" != 0 ]]; then
                        [[ "$#" == 2 && "$1" == --batches && "$2" =~ ^[1-9][0-9]{0,2}$ ]]
                        (( $2 <= cap ))
                    fi
                    set -- "${bootstrap_args[@]}"
                    command=bootstrap
                fi
                input="${XDG_STATE_HOME:-$HOME/.local/state}/water-reliability/live/usgs.key"
                if [[ ! -f "$input" || -L "$input" || ! -O "$input" || "$(stat -c '%a:%s' "$input")" != 600:41 ||
                    ! "$(findmnt -n -o FSTYPE -T "$input")" =~ ^(ext4|xfs|btrfs)$ ]]; then
                    printf 'Expected the owner-only Linux key file. See docs/historical-acquisition.md.\n' >&2
                    exit 1
                fi
                resolved="$(realpath -e -- "$input")"
                [[ "$resolved" != "$repo/"* ]]
                service=historical-live
                interactive=true
                ;;
            historical-publish|refresh-publish)
                [[ "${1:-}" == --publish ]]
                if [[ "$#" != 1 ]]; then
                    [[ "$#" == 3 && "$2" == --attempt && "$3" =~ ^([1-9][0-9]?|100)$ ]]
                fi
                command="${operation#historical-}"
                ;;
            *)
                [[ "$#" == 0 ]]
                command="${operation#historical-}"
                ;;
        esac
        active="$(dc 20s ps -q --status running api processor scheduler)"
        if [[ -n "$active" ]]; then
            printf 'Stop Airflow before running the historical worker.\n' >&2
            exit 1
        fi
        if [[ "$operation" != historical-validation-audit ]]; then
            dc 130s up -d --wait --wait-timeout 115 postgres
        fi
        dc 750s run --rm -T --no-deps --interactive="$interactive" "$service" "$command" "$@" < "$input"
        ;;
    cleanup-verification)
        [[ "$#" == 2 && "$2" =~ ^water-orch-gate-[0-9]{8}t[0-9]{6}z-[a-f0-9]{8}$ ]]
        project="$2"
        report="$repo/artifacts/orchestration/$project"
        [[ -d "$report" && ! -L "$report" && -f "$report/runtime.txt" ]]
        for kind in container volume network; do
            ids="$(inventory_resources "$kind")"
            for id in $ids; do
                [[ "$id" =~ ^[a-zA-Z0-9_.-]+$ ]]
                if [[ "$kind" == container ]]; then
                    timeout 20s docker container rm -f "$id"
                else
                    timeout 20s docker "$kind" rm "$id"
                fi
            done
            remaining="$(inventory_resources "$kind")"
            [[ -z "$remaining" ]]
        done
        printf 'Cleanup passed for %s. No labeled containers, volumes or networks remain.\n' "$project"
        ;;
    init|start|stop|restart|status|health|trigger-archive|archive-import|close-stopped-request|abandon-stopped-candidate)
        [[ "$operation" != init ]] || require_host
        if [[ "$operation" == init ]]; then
            mkdir -p -m 700 -- "$state_home"
            [[ ! -L "$state_home" && -O "$state_home" && "$(stat -c %a "$state_home")" == 700 ]]
            [[ "$(findmnt -n -o FSTYPE -T "$state_home")" =~ ^(ext4|xfs|btrfs)$ ]]
            prepare_secrets "$state_home"
        fi
        [[ -f "$state_home/.env" ]]
        export WATER_ORCHESTRATION_MODE=archive
        compose_for "$state_home" -f "$archive" -f "$repo/orchestration/local/ui.yaml"
        case "$operation" in
            init)
                active="$(dc 20s ps -q --status running api processor scheduler)"
                [[ -z "$active" ]] || { printf 'Stop Airflow services before migrating.\n' >&2; exit 1; }
                initialize
                touch -- "$state_home/.initialized"
                ;;
            start) [[ -f "$state_home/.initialized" ]]; start ;;
            status) dc 20s ps -a ;;
            health) scheduler 30s "$runtime_python" -B -m water_reliability.orchestration.cli health ;;
            stop) dc 50s stop -t 20 ;;
            restart) [[ -f "$state_home/.initialized" ]]; dc 50s stop -t 20; start ;;
            archive-import) dc 45s run --rm -T --interactive=false --no-deps archive ;;
            trigger-archive)
                scheduler 30s airflow dags unpause "$dag"
                scheduler 30s airflow dags trigger "$dag" --conf '{"cutoff":"2026-11-15T01:00:00Z"}'
                ;;
            close-stopped-request|abandon-stopped-candidate)
                [[ "$#" == 2 ]]
                scheduler 30s "$runtime_python" -B -m water_reliability.orchestration.cli "$operation" "$2"
                ;;
        esac
        ;;
    help)
        printf '%s\n' 'Usage: bash scripts/orchestration.sh {prerequisites|init|start|status|health|archive-import|trigger-archive|stop|restart|verify|verify-startup|verify-archive|cleanup-verification RUN|close-stopped-request UUID|abandon-stopped-candidate UUID}' \
            'Historical commands: historical-plan | historical-status | historical-validation-audit | live-validate --live | historical-bootstrap --live [--bootstrap-quota] [--batches N] | historical-publish --publish [--attempt N]' \
            'Refresh commands: refresh --live | refresh-replay | refresh-publish --publish [--attempt N]'
        ;;
    *) exit 2 ;;
esac
