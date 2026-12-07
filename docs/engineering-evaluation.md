# Phase 7 engineering evaluation

Phase 7 is accepted and closed. The bounded local USGS evaluation completed a 90-day bootstrap, a one-hour refresh, offline receipt replay, two analytical publications and an independent restore. Phase 7F reviewed the retained evidence without rerunning acquisition, publication or recovery. Raw captures, operational output and backup files remain in owner-controlled Linux storage.

## Genuine USGS results

The original half-open UTC window ran from 2026-09-04 00:00 to 2026-12-03 00:00. All ten series had 90 committed daily scopes each. The 900 historical receipts and terminal pages yielded 86,327 logical observations with matching initial versions, receipt records and representative lineage rows. The retained historical captures accounted for 900 HTTP 200 responses, zero retries and 44,666,850 response bytes.

The exact 15-minute grid contained 86,400 expected slots. The warehouse had 86,327 matched numeric values and 73 missing slots across 29 contiguous intervals. All 900 daily scopes completed, giving **100% acquisition-window coverage** and **99.9155% numeric completeness**. All matched observations had numeric values. The historical audit found zero off-grid observations, null measurements or duplicate logical keys. The missing positions were already absent from the retained USGS responses. Their underlying cause and subsequent availability remain unknown.

The refresh covered `[2026-12-03 00:00, 2026-12-03 01:00)` UTC. The worker used eight new requests and reused two registered-key validation captures, committing ten incremental receipts and all 40 expected numeric observations. The comprehensive audit and accepted acquisition evidence establish **86,367 genuine warehouse observations, 910 committed receipts, 910 durable HTTP 200 ledger entries and 44,705,815 cumulative response bytes**. There were zero genuine business revisions and zero request-to-receipt discrepancies. The SQL audit's explicit page-to-request discrepancy check covers bootstrap receipts. The refresh evidence accounts for the ten incremental receipts through the eight new requests and two previously charged validation captures.

The offline replay returned all ten existing receipts and added ten replay-attempt records. The before and after audits agree on receipt identity and content, warehouse generation, observation and version counts, checkpoints, release state and the request ledger fingerprint. Replay added zero observations and zero HTTP requests.

## Analytical releases and final operational state

Incremental acquisition was followed by a full analytical build from frozen warehouse inputs for the trailing 90-day release. Both releases remained independently readable by ID. All five original published model payload fingerprints matched the baseline and all ten model payload fingerprints across the two releases matched their recorded inventories. Both builds recorded five successful dbt models and 17 passing quality tests. Across the 89 overlapping full UTC dates, all 890 comparable `discharge_daily` rows matched after excluding candidate and generation identifiers.

| Measure | Final owner evidence |
| --- | --- |
| Warehouse generation and publication epoch | 910 and 2 |
| Original release | `a83eef79-a36f-5471-9acc-69ec56f1c5ff` |
| Active release | `dbe0f02b-e274-57cf-a3da-cc12b1dbb40f` |
| Active analytical window | `[2026-09-04 01:00, 2026-12-03 01:00)` UTC |
| Coverage endpoint for all ten series | 2026-12-03 01:00 UTC |
| Latest valid observation for all ten series | 2026-12-03 00:45 UTC |
| Warehouse and Airflow database sizes | 721,688,243 and 11,125,263 bytes |
| Ordinary rolling request usage at status time | 8/40 hourly and 8/320 daily. Zero pending reservations and no cooldown. |
| Pinned 30-row query and serialized payload | 3.891 ms for one local query and 24,090 bytes serialized in memory |

The final `historical-status` command recreated the persistent PostgreSQL container. It became healthy with its existing data preserved and was the only remaining orchestration container. Its receipt and observation totals cover the historical scope. Use the comprehensive audit for complete warehouse totals. Database sizes above come from the final owner audit. Logical recovery was verified with separately captured source and restore summaries.

The original publication took 49.449949 seconds from snapshot `as_of` to publication, including recorded stages of 9.304262 seconds to freeze, 15.509027 seconds to seal and 2.016338 seconds to publish. Retained dbt artifacts report 3.237963 seconds for models and 10.261609 seconds for tests. These and the final query time are single local measurements.

## Independent recovery

The owner restored a post-refresh backup of the warehouse and Airflow databases into an independent disposable PostgreSQL instance. The backup included the required roles and separate raw and evidence volume archives. Both restored volumes were compared with their archives. The source and restored database audits agreed on logical results, including generation 910, both releases, model fingerprints, coverage and request accounting. Airflow metadata counts matched. Phase 7F independently rechecked all seven backup checksums and compared the retained source and restored audit outputs after dropping the physical storage size rows.

The specialized historical raw audit checked **900 historical manifests, 86,327 normalized records, 86,327 source records, 900 requests, zero retries and 44,666,850 response bytes**. The raw audit's scope was the historical manifests. The post-refresh database audit covered all 910 receipts and request ledger entries. The historical dbt artifact hashes matched and verification recorded five successful models and 17 passing tests. The disposable container and all three recovery volumes were removed. The owner inspection and Phase 7F label query both found zero remaining recovery resources. The private backup was retained.

| Individually timed stage | Seconds |
| --- | ---: |
| Role backup | 0.153 |
| Warehouse backup | 10.310 |
| Airflow backup | 0.295 |
| Raw volume backup | 5.736 |
| Evidence volume backup | 0.727 |
| Warehouse restore | 24.983 |
| Airflow restore | 0.909 |
| Raw volume restore | 2.291 |
| Evidence volume restore | 0.591 |
| Restored database audit | 69.887 |

The retained backup directory occupied 211,571,003 bytes and the restored PostgreSQL data directory occupied 1,252,987,256 bytes. The measurements cover individual stages under one local configuration. Complete recovery elapsed time and formal recovery time or recovery point guarantees were unmeasured.

## Evidence transport and audit method

The owner successfully transported multiline shell scripts from PowerShell into WSL as Base64-encoded UTF-8 with LF newlines. PowerShell built the body in a literal here-string. WSL decoded a positional argument and passed the decoded script to Bash with pipe failure propagation. The corrected multiline evidence wrapper grouped the shell steps before output redirection, used fail-fast and pipeline checks, and kept output files in a private Linux directory. This also kept PowerShell from expanding Bash variables and redirections. The transport test used harmless marker output. Base64 is a transport encoding. Credentials enter the authorized worker through its dedicated private stdin path.

```powershell
$phase7Script = @'
set -euo pipefail
printf '%s\n' 'transport-ok'
'@
$phase7Payload = [Convert]::ToBase64String(
    [Text.Encoding]::UTF8.GetBytes(($phase7Script -replace "`r`n", "`n") + "`n")
)
wsl.exe --exec bash -o pipefail -c 'printf "%s" "$1" | base64 -d | bash' _ $phase7Payload
$phase7Exit = $LASTEXITCODE
```

For SQL scripts supplied by redirection, the corrected invocation kept Docker stdin open with `docker exec -i`. Without `-i`, a redirected SQL file may never reach `psql`. Commands that used a CLI query argument, such as `psql -c`, did not depend on stdin. WSL handled Linux file and stream redirection. The audit SQL sets `ON_ERROR_STOP` and runs in a repeatable-read, read-only transaction. [Comprehensive audit SQL](../scripts/phase7e-audit.sql) · [Historical receipt inventory](../scripts/phase7e-receipts.sql) · [Historical raw auditor](../scripts/phase7e_raw_audit.py)

## Verification boundaries and Phase 8 handoff

- Phase 7F passed 120 full offline tests and 119 CI-mode tests on Windows Python 3.12.16, plus dependency integrity, Ruff lint and formatting. Ubuntu WSL passed 119 CI-mode tests on its installed Python 3.14.4. Git Bash syntax checks and all three launcher prerequisite suites passed, including 17 historical and refresh cases with a Docker stub. Compose validated the merged historical configuration with placeholders and service env-file resolution disabled. These checks ran without USGS access.
- Genuine-data evidence covers fixed-window acquisition and publication, bounded incremental refresh, idempotent replay, pinned reads, same-volume PostgreSQL recreation and independent backup restoration. The live evaluation observed zero genuine business revisions. Earlier controlled fixtures tested revision, withdrawal and return, retry, quota pressure, failure, publication contention and uncertain completion. [Warehouse verification](warehouse-verification.md) · [Analytical verification](analytics-verification.md) · [Orchestration verification](orchestration.md)
- The full Phase 6 orchestration gate exited **124** at evidence export after the accepted scheduler, quota and persistence assertions completed. Some raw dbt exports were missing or truncated. The export repair passed Docker-stub coverage. Owner-runtime validation remains outstanding. Phase 7 backup and evidence transport checks exercised different paths. [Phase 6 evidence](orchestration.md#readiness-retry-diagnosis)
- Sustained scheduling, real host outage recovery, recurring source quota and hosted CI were outside this closeout. Static portfolio preparation can use the verified aggregate results after the owner scopes Phase 8. Genuine public exports require separate rights and sensitivity review and explicit owner authorization before external publication. [Phase 8 export interface](orchestration-handoff.md#phase-8-static-presentation-interface)
