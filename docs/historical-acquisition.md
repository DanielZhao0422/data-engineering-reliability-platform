# Phase 7A historical acquisition preparation

Phase 6 is closed on the [audited Airflow evidence](orchestration.md). Phase 7A fixes the evaluation scope and activation prerequisites. Owner authorization is required before registered-key validation, source dispatch or historical loading.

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

The host file `usgs.key` also matches the repository’s `*.key` ignore rule. This path is separate from the legacy Phase 3 launcher’s key path. The future authorized worker will inject it as `/run/water-live/usgs-api-key`, readable only by the worker identity. Preserve owner-only permissions on WSL and in the worker when mapping Linux UIDs. Send the key in `X-Api-Key`. Keep it out of arguments, URLs, environment dumps, task metadata, evidence, exports and conversations. [USGS key guidance](https://api.waterdata.usgs.gov/docs/ogcapi/keys/)

USGS allows limited anonymous access and uses registered keys for higher limits. Its published Water Data guidance quotes 50 requests per IP per hour anonymously and 1,000 per hour with a registered key. The gateway publishes different limits for its shared demo key and allows endpoint-specific rules. Use observed response headers and 429 handling to verify the applicable allowance. The project stays at **40 rolling-hour and 320 rolling-day attempts** across retries and pages. Dispatch serially, with at least one second between request starts in the bootstrap worker, and stop on cooldown. [USGS API rate guidance](https://waterdata.usgs.gov/blog/api-whats-new-wdfn-apis/) · [Gateway developer manual](https://api.data.gov/docs/developer-manual/)

## Fixed evaluation window and budget

- Use **2026-09-04 00:00 UTC inclusive through 2026-12-03 00:00 UTC exclusive**, for all ten configured series in accepted roster `20261203T104331Z-4b57f589f8f6`. Validate that roster and digest at execution. Measure discharge for the approved instantaneous contract and retain approval state, values and source identifiers.
- The planner yields **900 logical batches**, one series per UTC day. At 15-minute cadence that is **86,400 expected slots**. With page size 100, about 96 in-window features plus a possible right-edge feature usually fit in one page. Follow validated continuations, applying the existing four-page cap per window, one transient retry per request and 1 MiB per-response cap. Actual count, cadence and pagination depend on the provider.
- Expect roughly **900 historical HTTP attempts** with one terminal page and no retry per batch. Budget three UTC-day slices per invocation, **30 nominal requests across 30 nominal execution groups for the bootstrap**, and cap each invocation at 40 total attempts including retries. The 320/day ceiling requires at least three rolling-day allowances at that volume. Plan several calendar days of resumable work. The Phase 3 pilot and roster response ratios suggest roughly **80–165 MB of response bodies**, an order-of-magnitude estimate that excludes staging, logs, database state and backups. Re-estimate from the first authorized day. Provision at least 2 GiB additional working space for the first evaluation and track volume and host headroom before continuing. Retain the existing compute ceilings.

The repository already supports this **offline** PowerShell planning command. It uses the ten series IDs in `config/pilot.toml` and emits NDJSON when run without the assignment.

```powershell
$env:PYTHONPATH = 'src'
$plan = & .\.conda\python.exe -B -m water_reliability.cli plan bootstrap --as-of 2026-12-03T00:00:00Z
if ($LASTEXITCODE -ne 0 -or $plan.Count -ne 900) { throw 'Unexpected historical plan' }
```

## Activation and staged owner sequence

The current wrappers support offline planning/replay and manual archive execution. The Compose scheduler has internal-only networking, the owner wrapper fixes archive mode, and live transport currently requires both live authorization and scheduled mode. The existing recurring path uses `DurableQuota`, while the old `roster --live` and `pilot --live` commands use local counters. Keep those historical commands out of Phase 7. Before any live enablement, retire or route their live dispatch through the same PostgreSQL quota. Do the same for every supported new live entry point.

1. **After validation authorization**, wire a bounded one-shot worker to the same persistent PostgreSQL quota and raw volume. Give only that worker outbound access on a project-scoped bridge with no published port, retain application HTTPS host and continuation checks, and keep Airflow scheduling off. Separate explicit live dispatch permission from the cron switch. Validate the approved key with Green River and Naselle on `[2026-12-03T00:00Z, 2026-12-03T01:00Z)`, with at most four total attempts. Use the `recurring` manifest reason and defer warehouse loading so the later refresh can reuse these artifacts and advance coverage. Review HTTP status, returned scope, headers, bytes, eligibility and quota charges before widening.
2. **After bootstrap authorization**, initialize the ten warehouse coverage anchors once at `2026-09-04T00:00:00Z` using `warehouse.cli init-checkpoints --roster ROSTER --anchor UTC` under the existing restricted role. Run one bounded slice at a time. Persist the plan, identity and per-window execution lineage before dispatch. Call `acquisition.acquire_batch` with `BoundedClient` and the shared `DurableQuota`, then `replay_manifest`, `export_replay` and `warehouse.loader.load`. Incremental loading can commit verified siblings while an incomplete scope stays open.
3. **Resume by identity.** Skip exact scopes already covered by accepted receipts. Reuse a complete verified manifest or replay an uncertain load using the original manifest and digest. An incomplete capture gets a separate linked attempt when authorized and admitted. Pending charges stay reserved until a stopped worker is confirmed. Pause on 429, exhausted quota, authorization failure, invalid pagination, malformed or conflicting data, storage shortfall or unresolved commit. Record genuine empty terminal scopes as queried with zero observations, and investigate unexpected missing slots before calling the dataset representative.
4. **Publish after coverage review.** Require committed accepted scopes spanning the entire window for all ten series before the historical release. Use the existing freeze → build/test → validate → publish lifecycle with pinned candidate and operation IDs. Serialize the final load group and promotion, retain the previous release on failure, and run health and pinned reads against the committed release. The existing standalone export caps are 10,000 rows and 16 MiB by default. At historical scale use product-specific pinned reads or an explicitly bounded export review.
5. **After incremental authorization**, replay the two saved validation captures and fetch the remaining eight series for the next UTC hour using the recurring contract and shared ledger. Execute a bounded overlapping read once to distinguish identical records from genuine revisions. To keep historical products available, publish a trailing 90-day analytical window ending at `2026-12-03T01:00:00Z`, with full-window checks. The current recurring DAG publishes the forward slice by default, so it needs an explicit longer publication scope for this evaluation. Ordinary hourly Airflow scheduling remains a later, separate activation.

The manual live worker and its bounded operator commands are pending implementation and offline review. The existing commands above are API building blocks and an offline plan, with no supported live bootstrap command in this checkout.

## Evaluation and focused recovery

- Compare planned slots, accepted scope and actual observations by station and day. Separate unqueried gaps, queried empty slots, nulls, provisional values and validated changes. Track retries, endpoint allowance, bytes and elapsed acquisition, load and publication time. Record initial, unchanged and revised versions and verify replay returns the same receipt without advancing the generation.
- Record warehouse, indexes, frozen inputs, candidate and release sizes. Measure freeze, dbt models and tests, sealing, publish and pinned queries. Preserve invocation IDs, hashes and sample results. Report workflow latency, observation age, scheduling lag and local service availability as different measures. Identify any exercised behavior that remains synthetic.
- Measure consecutive recovery slices at a fixed cutoff and then compare simulated elapsed wall time with the size of the backlog. At one recovered hour per hourly run the workflow can keep pace but cannot drain an existing backlog. Evaluate serial additional bounded runs within shared quota, or a wider reviewed slice. At ten one-page requests per hour of new coverage the nominal daily recurring cost is 240 before overlap pagination, retries and reconciliation. Stop or defer catch-up when the measured rate leaves insufficient budget for the required recurring work.
- Keep the retained images for the first approved live run. Separately authorize a fresh Linux amd64 Python 3.12.16 virtual environment and a hash-locked download of the 62 wheels, including the pinned upstream parser release asset. Reserve a planning allowance of 1 GiB for the temporary venv and wheel cache, record actual bytes and duration, and run `pip check` and dbt version checks. Reuse the retained Airflow and PostgreSQL images. No new package versions or credentials are needed for the rebuild. [Lock and command](local-infrastructure.md#dependency-lock-and-verification)
- Test one independent restore after acquiring meaningful state. Drain writes, make private logical backups of both databases plus required roles, archive immutable inputs with digests, and check free disk for the backup and a second restored copy. Stop the source stack during the isolated restore to stay within the existing compute envelope. Restore with private credentials and scheduling disabled. Compare counts, selected receipt and checkpoint identities, release pointer, pinned results and sample raw hashes. Record duration and backup age. The accepted container recreation already covers restart with the original volume. [Backup operating guidance](local-infrastructure.md#compose-deployment-and-operation)

For a separately reviewed portfolio export, show where coverage is trustworthy, where provisional values or gaps matter, and how a measurement traces from the source through its receipt and release. Show replay and recovery with measured results and identify controlled failures. Credit the USGS, review third-party restrictions and applicable rights for the intended public audience, and label provisional measurements as subject to change. Keep operational evidence and credentials private. [USGS copyright and credit](https://www.usgs.gov/faqs/are-usgs-reportspublications-copyrighted) · [USGS provisional data disclaimer](https://water.usgs.gov/data/disclaimer.html)
