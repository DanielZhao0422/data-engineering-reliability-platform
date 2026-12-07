#!/usr/bin/env bash
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
root="$(cd "${TMPDIR:-/tmp}" && pwd -P)"
scratch="$(mktemp -d "$root/water-historical-stub.XXXXXXXX")"
[[ "$(cd "$scratch" && pwd -P)" == "$root"/water-historical-stub.* ]]
trap 'rm -rf -- "$scratch"' EXIT
export XDG_STATE_HOME="$scratch"
export TRACE="$scratch/calls.txt"
state="$scratch/water-reliability"
mkdir -p "$scratch/bin" "$state/orchestration" "$state/live"
touch "$state/orchestration/.initialized" "$state/orchestration/.env"
# Deliberate dummy value. The stub checks that it arrives only through stdin.
printf '%040d\n' 0 > "$state/live/usgs.key"
cat > "$scratch/bin/docker" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >> "$TRACE"
case " $* " in
    *" ps -q --status running "*)
        if [[ "${ACTIVE_AIRFLOW:-0}" == 1 ]]; then printf 'scheduler\n'; fi
        ;;
    *" up -d --wait --wait-timeout 115 postgres "*) ;;
    *" --interactive=true historical-live validate-key --live "*|*" --interactive=true historical-live bootstrap --live --bootstrap-quota --batches 250 "*|*" --interactive=true historical-live refresh --live "*)
        IFS= read -r key
        [[ "$key" == "$(printf '%040d' 0)" ]]
        ;;
    *" --interactive=false historical status "*|*" --interactive=false historical publish --publish "*|*" --interactive=false historical validation-audit "*|*" --interactive=false historical refresh-replay "*|*" --interactive=false historical refresh-publish --publish "*)
        if IFS= read -r _; then exit 1; fi
        ;;
    *) exit 1 ;;
esac
EOF
cat > "$scratch/bin/findmnt" <<'EOF'
#!/usr/bin/env bash
printf 'ext4\n'
EOF
cat > "$scratch/bin/stat" <<'EOF'
#!/usr/bin/env bash
printf '%s:41\n' "${TEST_KEY_MODE:-600}"
EOF
chmod +x "$scratch/bin/"*
export PATH="$scratch/bin:$PATH"

if bash "$repo/scripts/orchestration.sh" live-validate 2>/dev/null; then exit 1; fi
if bash "$repo/scripts/orchestration.sh" refresh 2>/dev/null; then exit 1; fi
if bash "$repo/scripts/orchestration.sh" refresh --live --bootstrap-quota 2>/dev/null; then exit 1; fi
if bash "$repo/scripts/orchestration.sh" refresh-replay --live 2>/dev/null; then exit 1; fi
if bash "$repo/scripts/orchestration.sh" refresh-publish 2>/dev/null; then exit 1; fi
if bash "$repo/scripts/orchestration.sh" historical-bootstrap --live --batches 31 2>/dev/null; then exit 1; fi
if bash "$repo/scripts/orchestration.sh" historical-bootstrap --live --bootstrap-quota --batches 251 2>/dev/null; then exit 1; fi
if TEST_KEY_MODE=644 bash "$repo/scripts/orchestration.sh" live-validate --live 2>/dev/null; then exit 1; fi
[[ ! -e "$TRACE" ]]
if ACTIVE_AIRFLOW=1 bash "$repo/scripts/orchestration.sh" live-validate --live 2>/dev/null; then exit 1; fi
[[ "$(wc -l < "$TRACE")" == 1 ]]
bash "$repo/scripts/orchestration.sh" live-validate --live
bash "$repo/scripts/orchestration.sh" historical-bootstrap --live --bootstrap-quota --batches 250
bash "$repo/scripts/orchestration.sh" historical-status
bash "$repo/scripts/orchestration.sh" historical-validation-audit
bash "$repo/scripts/orchestration.sh" historical-publish --publish
bash "$repo/scripts/orchestration.sh" refresh --live
bash "$repo/scripts/orchestration.sh" refresh-replay
bash "$repo/scripts/orchestration.sh" refresh-publish --publish
if grep -q "$(printf '%040d' 0)" "$TRACE"; then exit 1; fi
printf '17 historical and refresh wrapper admission and routing cases passed (Docker stub).\n'
