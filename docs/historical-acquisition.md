# Phase 7 historical acquisition

Phase 7 is closed on the [accepted engineering evaluation](engineering-evaluation.md). The bounded worker completed 900 daily acquisitions and historical publication, then committed ten incremental receipts and published a trailing 90-day release. This document retains the configuration and operator commands used to run the approved evaluation. Future live execution requires separate owner authorization.

## Registered key and local storage

1. Open the [USGS signup form](https://api.waterdata.usgs.gov/signup/) in a JavaScript-enabled browser. Complete the contact fields, provide an email address you control, and submit the free form. Retrieve the key from the resulting email and follow any verification instructions it contains. USGS describes registration as free and requiring no approval step. [USGS automation guide](https://api.waterdata.usgs.gov/docs/agents/)
2. Keep the key private. Use the WSL terminal below. The key input is hidden, and the command places it in a mode-0600 file in a mode-0700 directory outside Git. Use a dedicated platform key to avoid unmeasured use of the same key by other applications.

From PowerShell, open WSL with `wsl -d Ubuntu -- bash`. Paste this block at the Bash prompt, then enter the key only when it prompts for input.

```bash
(
  set +x
  set -eu
  umask 077
  key_dir="${XDG_STATE_HOME:-$HOME/.local/state}/water-reliability/live"
  mkdir -p -- "$key_dir"
  [[ ! -L "$key_dir" && -O "$key_dir" && "$(stat -c %a "$key_dir")" == 700 ]]
  [[ "$(findmnt -n -o FSTYPE -T "$key_dir")" =~ ^(ext4|xfs|btrfs)$ ]]
  [[ ! -e "$key_dir/usgs.key" && ! -L "$key_dir/usgs.key" ]]
  IFS= read -r -s -p 'USGS API key: ' usgs_key
  printf '\n'
  [[ "$usgs_key" =~ ^[A-Za-z0-9_-]{40}$ ]]
  set -C
  printf '%s\n' "$usgs_key" > "$key_dir/usgs.key"
  printf 'Private key file created.\n'
)
```

The host file `usgs.key` also matches the repository’s `*.key` ignore rule. This path is separate from the legacy Phase 3 launcher’s key path. The launcher checks the file owner, mode, length and Linux filesystem, then redirects it to the live worker’s stdin without a TTY. Only authorized acquisition commands receive stdin. No key file is mounted into Compose. Send the key in `X-Api-Key`. Keep it out of arguments, URLs, environment dumps, task metadata, evidence, exports and conversations. [USGS key guidance](https://api.waterdata.usgs.gov/docs/ogcapi/keys/)

USGS allows limited anonymous access and uses registered keys for higher limits. Its published Water Data guidance quotes 50 requests per IP per hour anonymously and 1,000 per hour with a registered key. The gateway publishes different limits for its shared demo key and allows endpoint-specific rules. Use observed response headers and 429 handling to verify the applicable allowance. Ordinary operation stays at **40 rolling-hour and 320 rolling-day attempts** across retries and pages. The explicit historical-only policy described below uses the same ledger. Dispatch serially, with at least one second between request starts in the bootstrap worker, and stop on cooldown. [USGS API rate guidance](https://waterdata.usgs.gov/blog/api-whats-new-wdfn-apis/) · [Gateway developer manual](https://api.data.gov/docs/developer-manual/)

## Fixed evaluation window and budget

- Use **2026-09-04 00:00 UTC inclusive through 2026-12-03 00:00 UTC exclusive**, for all ten configured series in accepted roster `20261203T104331Z-4b57f589f8f6`. Validate that roster and digest at execution. Measure discharge for the approved instantaneous contract and retain approval state, values and source identifiers.
- The planner yields **900 logical batches**, one series per UTC day. At 15-minute cadence that is **86,400 expected slots**. With page size 100, about 96 in-window features plus a possible right-edge feature usually fit in one page. Follow validated continuations, applying the existing four-page cap per window, one transient retry per request and 1 MiB per-response cap. Actual count, cadence and pagination depend on the provider.
- Expect roughly **900 historical HTTP attempts** with one terminal page and no retry per batch. At 40/hour and 320/day this volume needs at least three rolling-day allowances. The opt-in historical policy raises admission to **250 per rolling hour and 1,200 per rolling day** for the approved 900 scopes only. At the nominal count, four rolling-hour allowances suffice. The fourth allowance starts roughly three hours after the first charges. If prior charges, retries, slower capture or smaller groups consume part of an allowance, allow extra runs and delays. The Phase 3 pilot and roster response ratios suggest roughly **80–165 MB of response bodies**, an order-of-magnitude estimate that excludes staging, logs, database state and backups. Re-estimate from the first authorized day. Provision at least 2 GiB additional working space for the first evaluation and track volume and host headroom before continuing. Retain the existing compute ceilings.

The repository already supports this **offline** PowerShell planning command. It uses the ten series IDs in `config/pilot.toml` and emits NDJSON when run without the assignment.

```powershell
$env:PYTHONPATH = 'src'
$plan = & .\.conda\python.exe -B -m water_reliability.cli plan bootstrap --as-of 2026-12-03T00:00:00Z
if ($LASTEXITCODE -ne 0 -or $plan.Count -ne 900) { throw 'Unexpected historical plan' }
```

## Request-efficiency decision

| Source window | Approx. features including right edge at 15 minutes | Windows over 90 days across ten series | Requests if one terminal page per window |
| --- | ---: | ---: | ---: |
| 1 day, implemented at limit 100 | 97 | 900 | 900 |
| 3 days, hypothetical limit 300 | 289 | 300 | 300 |
| 7 days, hypothetical limit 700 | 673 | 130 | 130 |
| 10 days, hypothetical limit 1000 | 961 | 90 | 90 |

At limit 100, the larger windows still need roughly 900 requests; the seven- and ten-day cases also exceed the four-page client cap at ordinary cadence. Even with larger supported provider limits, the repository caps page size at 1,000 and the response at 1 MiB. At the retained upper pilot ratio of approximately 1.85 kB per accepted value, a three-day page is roughly 0.54 MB; seven and ten days are roughly 1.25 and 1.78 MB. That ratio is a planning reference, and shorter windows generally reduce the cost of retrying a failed capture. USGS recommends page-sized requests. Its published limits vary across guidance and do not override the local size ceilings. [USGS query efficiency](https://api.waterdata.usgs.gov/docs/ogcapi/efficiency/) ? [USGS pagination](https://waterdata.usgs.gov/blog/api-whats-new-wdfn-apis/)

The existing capture, replay and PostgreSQL receipt constraint all enforce a maximum of 24 hours. The one-day option preserves the audited half-open boundaries, manifest and receipt identity, reconciliation scope, and recovery granularity. A three-day option would require a warehouse migration, a revised capture/replay contract and measured response and timeout verification. Using limit 100 already fits a typical day in one page. Keep the 1 MiB historical page limit, four-page cap and existing configured timeout and retry limits.

## Owner commands

Run from the repository root. Initialization and archive import are offline. If the persistent Airflow services are already running, stop them before running the historical worker with `wsl -d Ubuntu -- bash scripts/orchestration.sh stop`. This keeps the worker plus PostgreSQL at **2.25 CPUs and 3 GiB RAM** and leaves Airflow scheduling off.

```powershell
wsl -d Ubuntu -- bash scripts/orchestration.sh init
wsl -d Ubuntu -- bash scripts/orchestration.sh archive-import
wsl -d Ubuntu -- bash scripts/orchestration.sh historical-plan
wsl -d Ubuntu -- bash scripts/orchestration.sh historical-status
```

### Accepted key validation

The owner validation exited 0. A separate read-only Docker audit replayed the persisted manifests and matched each capture to its PostgreSQL reservation. It used an internal service without the key, and the original captures remain in the persistent raw volume for the genuine refresh.

| Series | Execution ID | HTTP | Accepted | Bytes | Limit / remaining |
| --- | --- | ---: | ---: | ---: | --- |
| Green River | `ec73e865ab185cd38f39726606bcea7b` | 200 | 4 | 3,891 | 1,000 / 999 |
| Naselle River | `3d0471cda75756bfbb841ae8522496b4` | 200 | 4 | 3,896 | 1,000 / 998 |

The accepted interval was December 3, 2026, [00:00, 01:00) UTC. Each capture excluded one right-boundary observation. Both had zero retries, identical duplicates and quarantine. The audit checks the stored manifest digests, raw journal and staged bytes without printing raw responses or request URLs. Its repeatable owner command is `wsl -d Ubuntu -- bash scripts/orchestration.sh historical-validation-audit` while persistent PostgreSQL is running.

### Historical execution

Once bootstrap is authorized, start with ten scopes, inspect status, then repeat the continuation command for the next eligible group. The same command resumes interrupted work.

```powershell
wsl -d Ubuntu -- bash scripts/orchestration.sh historical-bootstrap --live --bootstrap-quota --batches 10
wsl -d Ubuntu -- bash scripts/orchestration.sh historical-status
wsl -d Ubuntu -- bash scripts/orchestration.sh historical-bootstrap --live --bootstrap-quota
```

The opt-in worker admits at most 250 scopes and 250 HTTP attempts per invocation, within the existing 600-second acquisition deadline, 720-second container timeout and configured aggregate byte bound. Without the flag, the previous 30-scope and 40-attempt group bounds apply. Both use the durable rolling counts and cooldown. The elevated path binds each reservation to a persisted capture for the fixed bootstrap and serializes dispatch with at least one second between starts. HTTP 429, exhausted source allowance, or an explicitly reported upstream limit below 250 engages cooldown. No counters or pending reservations are cleared by switching policy. The 1,200/day limit is local policy and the two validation responses established the hourly header only. Provision at least 2 GiB working space. The worker stops before new dispatch with less than 1 GiB free.

As an optional bounded convenience after the canary, run the continuation in a loop for up to four invocations. Stop for quota or any other nonzero exit and check status before making another attempt. Each invocation prints per-capture progress. For sustained rolling pressure, wait for older charges to expire. No command waits for quota to refill.

```powershell
for ($group = 0; $group -lt 4; $group++) {
    wsl -d Ubuntu -- bash scripts/orchestration.sh historical-bootstrap --live --bootstrap-quota
    if ($LASTEXITCODE -ne 0) { break }
}
wsl -d Ubuntu -- bash scripts/orchestration.sh historical-status
```

Read the structured stop reason before resuming. For a quota stop, use status to check the rolling counters and cooldown. For malformed responses, access errors, quarantine or missing verified evidence, review the retained artifacts first. Successful captures and receipts are reused. A source attempt interrupted before a terminal manifest retains its uncertain charge. Status reports pending reservation IDs. Once the worker is confirmed stopped, the existing archive-only service can run `scripts/orchestration.sh close-stopped-request UUID`, then stop again before historical work resumes. This records a conservative charge without a refund. Previously accepted full bootstrap/recurring coverage is skipped. A previously accepted partial pilot hour may be reobserved inside its day.

When status reports zero remaining batches and the accepted coverage has been reviewed, publish:

```powershell
wsl -d Ubuntu -- bash scripts/orchestration.sh historical-publish --publish
wsl -d Ubuntu -- bash scripts/orchestration.sh historical-status
```

Reuse the same publish command after an uncertain acknowledgment. A new `--attempt N` selects a new candidate and operation after a stale, rejected or abandoned candidate has been reviewed. Confirm an interrupted builder has stopped before abandonment. Reported candidate IDs, release IDs and timings link to the existing analytical evidence. Legacy process-local roster and pilot dispatch are retired. Ordinary Airflow live scheduling stays disabled.

The separately authorized refresh reused both saved validation manifests and acquired the remaining eight series for the approved hour. The trailing 90-day release ending at `2026-12-03T01:00:00Z` required full-window coverage. Historical publication and refresh use distinct scopes.

## Evaluation and focused recovery design

The [engineering evaluation](engineering-evaluation.md) records the completed genuine-data comparisons and independent restoration. The checks below describe the operating guidance and additional measurements considered during planning. Sustained scheduling, hosted verification and a fresh hash-locked install remain unverified.

- Compare planned slots, accepted scope and actual observations by station and day. Separate unqueried gaps, queried empty slots, nulls, provisional values and validated changes. Track retries, endpoint allowance, bytes and elapsed acquisition, load and publication time. Record initial, unchanged and revised versions and verify replay returns the same receipt without advancing the generation. The historical status command reports receipts, receipt records, versions, database bytes, budget state and a bounded 30-row pinned daily query. The five release products retain daily coverage and revision details.
- Record warehouse, indexes, frozen inputs, candidate and release sizes. Measure freeze, dbt models and tests, sealing, publish and pinned queries. Status measures a 30-row pinned daily query and in-memory NDJSON serialization. For a file-export measurement, pin the same release, time a reviewed model or date-slice export separately, and record the file size. The existing full release export cap is 10,000 rows and 16 MiB. Preserve invocation IDs, hashes and sample results. Report workflow latency, observation age, scheduling lag and local service availability as different measures. Identify any exercised behavior that remains synthetic.
- Measure consecutive recovery slices at a fixed cutoff and then compare simulated elapsed wall time with the size of the backlog. At one recovered hour per hourly run the workflow can keep pace but cannot drain an existing backlog. Evaluate serial additional bounded runs within shared quota, or a wider reviewed slice. At ten one-page requests per hour of new coverage the nominal daily recurring cost is 240 before overlap pagination, retries and reconciliation. Stop or defer catch-up when the measured rate leaves insufficient budget for the required recurring work.
- Keep the retained images for the first approved live run. Separately authorize a fresh Linux amd64 Python 3.12.16 virtual environment and a hash-locked download of the 62 wheels, including the pinned upstream parser release asset. Reserve a planning allowance of 1 GiB for the temporary venv and wheel cache, record actual bytes and duration, and run `pip check` and dbt version checks. Reuse the retained Airflow and PostgreSQL images. No new package versions or credentials are needed for the rebuild. [Lock and command](local-infrastructure.md#dependency-lock-and-verification)
- Test one independent restore after acquiring meaningful state. Drain writes, make private logical backups of both databases plus required roles, archive immutable inputs with digests, and check free disk for the backup and a second restored copy. Stop the source stack during the isolated restore to stay within the existing compute envelope. Restore with private credentials and scheduling disabled. Compare counts, selected receipt and checkpoint identities, release pointer, pinned results and sample raw hashes. Record duration and backup age. The accepted container recreation already covers restart with the original volume. [Backup operating guidance](local-infrastructure.md#compose-deployment-and-operation)

For a separately reviewed portfolio export, show where coverage is trustworthy, where provisional values or gaps matter, and how a measurement traces from the source through its receipt and release. Show replay and recovery with measured results and identify controlled failures. Credit the USGS, review third-party restrictions and applicable rights for the intended public audience, and label provisional measurements as subject to change. Keep operational evidence and credentials private. [USGS copyright and credit](https://www.usgs.gov/faqs/are-usgs-reportspublications-copyrighted) · [USGS provisional data disclaimer](https://water.usgs.gov/data/disclaimer.html)
