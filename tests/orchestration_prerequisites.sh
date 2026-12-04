#!/usr/bin/env bash
set -euo pipefail

repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
tmp_root="$(cd -- "${TMPDIR:-/tmp}" && pwd -P)"
sandbox="$(mktemp -d "$tmp_root/water-orch-stub.XXXXXXXX")"
[[ "$(cd -- "$sandbox" && pwd -P)" == "$tmp_root"/water-orch-stub.* ]]
trap 'rm -rf -- "$sandbox"' EXIT
mkdir -p "$sandbox/bin" "$sandbox/scripts"
cp -- "$repo/scripts/orchestration.sh" "$repo/scripts/runtime-images.sh" "$sandbox/scripts/"
cat > "$sandbox/bin/uname" <<'EOF'
#!/usr/bin/env bash
case "$1" in -s) printf '%s\n' Linux ;; -m) printf '%s\n' x86_64 ;; *) exit 1 ;; esac
EOF
cat > "$sandbox/bin/findmnt" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' ext4
EOF
cat > "$sandbox/bin/docker" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
case "$1/$2" in
    version/--format) printf '%s\n' '29.10.1 linux/amd64' ;;
    compose/version) printf '%s\n' 'Docker Compose version v5.8.1' ;;
    image/inspect)
        [[ "${FAIL_IMAGE:-0}" == 0 ]] || exit 1
        printf '%s linux/amd64\n' "${*: -1}" | sed 's/.*@//'
        ;;
    compose/--project-name)
        printf '%s\n' "$*" >> "$TEST_DOCKER_TRACE"
        case " $* " in
            *' run --rm -T --interactive=false --no-deps migrate '*)
                if [[ "${FAILURE_MODE:-}" == worker_killed ]]; then
                    kill -KILL "$TEST_WORKER_PID"
                elif [[ "${FAILURE_MODE:-}" == command_failed ]]; then
                    printf 'Simulated migration command failed.\n' >&2
                    exit 42
                fi
                ;;
            *' up -d --wait '*' api processor scheduler '*)
                if [[ "${FAILURE_MODE:-}" == readiness_failed ]]; then
                    printf 'container api-1 is unhealthy\n' >&2
                    exit 1
                fi
                ;;
            *' exec -T postgres '*)
                case "${*: -1}" in
                    *'serialized_dag'*) printf '2\n' ;;
                    *'count(*) FROM import_error'*) printf '0\n' ;;
                    *'count(*) FROM dag_run'*)
                        if [[ "$FAILURE_MODE" == archive_* ]]; then printf '1\n'; else printf '0\n'; fi
                        ;;
                    *'SELECT is_paused FROM dag'*) printf 't\n' ;;
                    *'SELECT state FROM dag_run'*) printf 'success\n' ;;
                    *'SELECT row_to_json(x)'*) printf '{}\n' ;;
                    *"state='success'"*) printf '9\n' ;;
                    *'lag(end_date)'*) printf '0\n' ;;
                    *) exit 1 ;;
                esac
                ;;
            *' exec -T -w /repo scheduler '*)
                case " $* " in
                    *' airflow version '*)
                        case "$FAILURE_MODE" in
                            airflow_wrong) printf '3.3.0\n' ;;
                            airflow_noise) printf 'unexpected text\n' ;;
                            airflow_missing) exit 127 ;;
                            *) printf '3.4.0\n' ;;
                        esac
                        ;;
                    *' tasks list '*|*'print(*sorted(TASKS)'*) printf 'acquire\nbuild\nfreeze\nplan\npublish\nreconcile\nreport\nseal\nverify\n' ;;
                    *' prepare '*)
                        if [[ "$FAILURE_MODE" == venv_failure ]]; then
                            printf '{"operation":"dbt_entrypoint","actual":false}\n'
                            exit 1
                        fi
                        ;;
                    *' config get-value core executor '*) printf 'LocalExecutor\n' ;;
                    *' curl '*' http://api:8080/api/v2/dags '*) printf '401' ;;
                    *' dags list '*|*' dags list-import-errors '*) ;;
                    *' dags unpause '*|*' dags trigger '*) [[ "$FAILURE_MODE" == archive_* ]] ;;
                    *' check archive '*) [[ "$FAILURE_MODE" == archive_* ]]; printf '{}\n' ;;
                    *) exit 1 ;;
                esac
                ;;
            *' ps -a -q '*)
                printf '%s\n' aaaaaaaaaaaa
                ;;
            *' config --quiet '*|*' up -d --wait '*|*' ps -a '*|*' logs --no-color '*|*' down --volumes '*|*' run --rm -T --interactive=false --no-deps archive '*) ;;
            *' cp scheduler:'*)
                [[ "${FAILURE_MODE:-}" == archive_* && "${*: -1}" == /tmp/water-orch-gate.*/export.* ]]
                printf 'private evidence\n' > "${*: -1}/example.txt"
                if [[ "$FAILURE_MODE" == archive_timeout && "$*" == *'/gate/evidence/.'* ]]; then
                    exit 124
                fi
                ;;
            *) printf 'unhandled compose call\n' >&2; exit 1 ;;
        esac
        ;;
    inspect/--format)
        printf 'running\t1\tunhealthy\t2\t2\t7\t7\n'
        ;;
    container/ls|volume/ls|network/ls)
        printf '%s\n' "$*" >> "$TEST_DOCKER_TRACE"
        ;;
    *) printf 'bad docker call: %s\n' "$*" >&2; exit 1 ;;
esac
EOF
chmod +x "$sandbox/bin/uname" "$sandbox/bin/docker" "$sandbox/bin/findmnt"
export PATH="$sandbox/bin:$PATH"
export TEST_DOCKER_TRACE="$sandbox/docker-calls.txt"

bash "$sandbox/scripts/orchestration.sh" prerequisites > "$sandbox/prerequisites.txt"
[[ "$(grep -c 'sha256:' "$sandbox/prerequisites.txt")" == 3 ]]

if FAIL_IMAGE=1 bash "$sandbox/scripts/orchestration.sh" verify > "$sandbox/failure.txt"; then
    exit 1
fi
reports=("$sandbox"/artifacts/orchestration/*/report.json)
grep -Fq '"stage":"prerequisites","cleanup":"not_created"' "${reports[0]}"
[[ ! -e "$TEST_DOCKER_TRACE" ]]

if bash "$sandbox/scripts/orchestration.sh" cleanup-verification water-orchestration; then
    exit 1
fi
[[ ! -e "$TEST_DOCKER_TRACE" ]]

run="$(basename -- "$(dirname -- "${reports[0]}")")"
bash "$sandbox/scripts/orchestration.sh" cleanup-verification "$run"
[[ "$(wc -l < "$TEST_DOCKER_TRACE")" == 6 ]]
[[ "$(grep -c "label=com.docker.compose.project=$run" "$TEST_DOCKER_TRACE")" == 6 ]]
cat > "$sandbox/worker-env" <<'EOF'
if [[ "${1:-}" == _verify ]]; then
    if [[ "${FAILURE_MODE:-}" == zero_exit ]]; then exit 0; fi
    export TEST_WORKER_PID="$BASHPID"
fi
EOF

check_failure() {
    local mode="$1" wanted_stage="$2" wanted_code="$3" actual=0 evidence output
    output="$sandbox/$mode.txt"
    : > "$TEST_DOCKER_TRACE"
    FAILURE_MODE="$mode" BASH_ENV="$sandbox/worker-env" \
        bash "$sandbox/scripts/orchestration.sh" verify > "$output" 2>&1 || actual=$?
    [[ "$actual" == "$wanted_code" ]]
    evidence="$(sed -n 's/^Private evidence directory //p' "$output")"
    [[ -n "$evidence" ]]
    grep -Fq "\"status\":\"failed\",\"stage\":\"$wanted_stage\",\"cleanup\":\"passed\",\"exit_code\":$wanted_code" \
        "$sandbox/$evidence/report.json"
    grep -Fxq "Orchestration gate failed at $wanted_stage. Cleanup passed. Exit $wanted_code. Evidence $evidence" "$output"
    grep -Fq 'down --volumes' "$TEST_DOCKER_TRACE"
    [[ "$(wc -l < "$sandbox/$evidence/resources-after-cleanup.tsv")" == 3 ]]
    [[ ! -e "$sandbox/$evidence/archive-import.txt" ]]
    if [[ "$mode" == command_failed ]]; then
        grep -Fq 'Simulated migration command failed.' "$sandbox/$evidence/initialize.txt"
    fi
}

check_failure command_failed initialize 42
check_failure worker_killed initialize 137
check_failure zero_exit worker 1
printf '7 orchestration prerequisite, supervision and cleanup cases passed (Docker stub).\n'

status=0
FAILURE_MODE=readiness_failed bash "$sandbox/scripts/orchestration.sh" verify-startup \
    > "$sandbox/readiness-failure.txt" 2>&1 || status=$?
[[ "$status" == 1 ]]
evidence="$(sed -n 's/^Private evidence directory //p' "$sandbox/readiness-failure.txt")"
grep -Fq '"stage":"readiness","cleanup":"passed","exit_code":1' "$sandbox/$evidence/report.json"
grep -Fq '"scope":"startup"' "$sandbox/$evidence/report.json"
grep -Fq 'container api-1 is unhealthy' "$sandbox/$evidence/start.txt"
grep -Fq $'api\tapi_monitor_http\trunning\t1\tunhealthy\t2\t2\t7\t7' "$sandbox/$evidence/readiness.tsv"
grep -Fq 'Service startup exited 1.' "$sandbox/$evidence/runner.log"
grep -Fq 'Orchestration gate failed at readiness. Cleanup passed. Exit 1.' "$sandbox/readiness-failure.txt"
[[ ! -e "$sandbox/$evidence/registration.txt" ]]
printf '1 additional startup readiness diagnostic case passed (Docker stub).\n'

: > "$TEST_DOCKER_TRACE"
FAILURE_MODE=startup_ok bash "$sandbox/scripts/orchestration.sh" verify-startup \
    > "$sandbox/startup-ok.txt" 2>&1
evidence="$(sed -n 's/^Private evidence directory //p' "$sandbox/startup-ok.txt")"
grep -Fq '"status":"passed","stage":"complete","cleanup":"passed","exit_code":0' "$sandbox/$evidence/report.json"
grep -Fq '"scope":"startup"' "$sandbox/$evidence/report.json"
grep -Fq 'Internal API unauthenticated DAG listing HTTP 401' "$sandbox/$evidence/api-access.txt"
grep -Fq 'serialized_dag' "$TEST_DOCKER_TRACE"
grep -Fq 'tasks list water_reliability_verification' "$TEST_DOCKER_TRACE"
if grep -Eq 'dags (unpause|trigger)|tasks list .*--tree' "$TEST_DOCKER_TRACE"; then exit 1; fi
printf '1 additional startup-only routing case passed (Docker stub).\n'

check_preflight_failure() {
    local mode="$1" expected_exit="$2" pattern="$3" actual=0 evidence output
    output="$sandbox/$mode.txt"
    : > "$TEST_DOCKER_TRACE"
    FAILURE_MODE="$mode" bash "$sandbox/scripts/orchestration.sh" verify-startup > "$output" 2>&1 || actual=$?
    [[ "$actual" == "$expected_exit" ]]
    evidence="$(sed -n 's/^Private evidence directory //p' "$output")"
    grep -Fq "\"stage\":\"runtime_preflight\",\"cleanup\":\"passed\",\"exit_code\":$expected_exit" "$sandbox/$evidence/report.json"
    grep -Fq "$pattern" "$sandbox/$evidence/airflow-runtime.tsv"
    [[ ! -e "$sandbox/$evidence/registration.txt" ]]
    grep -Fq 'down --volumes' "$TEST_DOCKER_TRACE"
    if [[ "$mode" == venv_failure ]]; then
        grep -Fq 'dbt_entrypoint' "$sandbox/$evidence/preflight.txt"
        grep -Fq 'WATER_DB_NAME=water_synthetic /opt/airflow/gate-venv/bin/python -B /fixture/gate.py prepare' "$TEST_DOCKER_TRACE"
    else
        [[ ! -e "$sandbox/$evidence/preflight.txt" ]]
    fi
}
check_preflight_failure airflow_wrong 1 $'actual\t3.3.0'
check_preflight_failure airflow_noise 1 $'actual\tmissing_or_unexpected_output'
check_preflight_failure airflow_missing 127 $'command_exit_code\t127'
check_preflight_failure venv_failure 1 $'actual\t3.4.0'
printf '4 runtime preflight exit, diagnostics and routing cases passed (Docker stub).\n'

: > "$TEST_DOCKER_TRACE"
FAILURE_MODE=archive_ok bash "$sandbox/scripts/orchestration.sh" verify-archive \
    > "$sandbox/archive-ok.txt" 2>&1
evidence="$(sed -n 's/^Private evidence directory //p' "$sandbox/archive-ok.txt")"
grep -Fq '"status":"passed","stage":"complete","cleanup":"passed","exit_code":0' "$sandbox/$evidence/report.json"
grep -Fq '"scope":"archive"' "$sandbox/$evidence/report.json"
[[ "$(grep -c 'dags trigger ' "$TEST_DOCKER_TRACE")" == 1 ]]
grep -Fq 'dags trigger water_reliability_pipeline --run-id archive --conf {"cutoff":"2026-11-15T01:00:00Z"}' "$TEST_DOCKER_TRACE"
grep -Fq 'WATER_DB_NAME=water_warehouse /opt/airflow/gate-venv/bin/python -B /fixture/gate.py check archive' "$TEST_DOCKER_TRACE"
if grep -Eq 'dags unpause water_reliability_verification|quota-boundary|--force-recreate' "$TEST_DOCKER_TRACE"; then exit 1; fi
for name in archive-run.json archive-tasks.ndjson archive-application.json; do
    [[ -s "$sandbox/$evidence/$name" ]]
done
[[ -f "$sandbox/$evidence/export-success.txt" ]]
for bundle in dbt tasks; do
    [[ "$(tar -xOzf "$sandbox/$evidence/$bundle.tar.gz" ./example.txt)" == 'private evidence' ]]
done
[[ "$(wc -l < "$sandbox/$evidence/resources-after-cleanup.tsv")" == 3 ]]
printf '1 archive-only routing and evidence case passed (Docker stub).\n'

status=0
FAILURE_MODE=archive_timeout bash "$sandbox/scripts/orchestration.sh" verify-archive \
    > "$sandbox/archive-timeout.txt" 2>&1 || status=$?
[[ "$status" == 124 ]]
evidence="$(sed -n 's/^Private evidence directory //p' "$sandbox/archive-timeout.txt")"
grep -Fq '"stage":"evidence_export","cleanup":"passed","exit_code":124' "$sandbox/$evidence/report.json"
grep -Fq 'Evidence copy dbt exited 124.' "$sandbox/$evidence/export-success.txt"
[[ ! -e "$sandbox/$evidence/dbt.tar.gz" && -s "$sandbox/$evidence/tasks.tar.gz" ]]
partial=("$sandbox/$evidence"/dbt.*.partial.tar.gz)
[[ "${#partial[@]}" == 2 ]]
for bundle in "${partial[@]}"; do
    [[ "$(tar -xOzf "$bundle" ./example.txt)" == 'private evidence' ]]
done
printf '1 evidence-export timeout and partial retention case passed (Docker stub).\n'
