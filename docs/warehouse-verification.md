# Phase 4 warehouse acceptance evidence

Phase 4 is accepted and closed. The owner executed the bounded gate in ordinary PowerShell on 2026-12-03. Run `water-warehouse-20261203t120216z-d30e9333` retained the terminal result `passed / complete / passed cleanup` and individual evidence for all ten scripted checks. The run used separate disposable databases for archived USGS observations and controlled synthetic scenarios. This closeout audited those files and the assertions in the runner, independently replayed the two pilot manifests offline, and made documentation changes only. The target gate was not rerun.

## Target runtime

| Item | Verified value and evidence |
| --- | --- |
| PostgreSQL | 17.12, `SHOW server_version_num = 170012` in `migration_and_roles`. |
| PostgreSQL repository reference | `docker.io/library/postgres@sha256:1eff563f6c868b9b433566e9f3cf6e5c79fbd3b95bf70ec7277d376cdbfc50d7`. It matches the authoritative Phase 2C pull and repository digest. The retained inspection separately reports the image ID `sha256:1eff563f6c868b9b433566e9f3cf6e5c79fbd3b95bf70ec7277d376cdbfc50d7`. The repaired runner supplied the same validated repository reference to inspection and Compose. |
| Python image | Local image ID `sha256:ce6f3087b11e8062d39a6a5d52dc225729de97a0866787f79f4043826b704f95`, matched to the retained Phase 2C build. Both inspected images were Linux amd64. |
| Python and Psycopg | Preflight recorded Python 3.12.16, Psycopg 3.3.9, and the active binary implementation. Phase 2C's retained gate-venv inventory (`command-029.txt`) records `psycopg-binary==3.3.9` for that same image and virtual environment. |
| Dependency integrity | Phase 2C `command-026.txt` and `command-028.txt` record passing `pip check` in the two retained environments. Phase 4 checked imports and runtime versions in the retained image. It did not rerun Linux `pip check` or rebuild the dependency lock. Windows closeout `pip check` passed separately. |
| Container engine | Docker server 29.10.1 on Linux amd64 and Docker Compose v5.8.1 in `docker.txt`. |

The first Phase 4B attempt stopped before creating resources because its PostgreSQL digest was malformed. The retained successful image inspection and SQL server version resolve that prerequisite issue. The supplemental native results came from PostgreSQL 18.3, Python 3.13.15 and Psycopg Binary 3.2.10 on Windows. [Gate and native verification](warehouse.md) · [Phase 2C baseline](local-infrastructure.md#phase-2c-runtime-baseline)

## Ten scripted checks

| Step | Outcome | Retained result and scope of the assertion |
| --- | --- | --- |
| `archive_and_runtime_preflight` | Pass | Two archives passed digest and tar member validation. Python, Psycopg and the active binary implementation matched. |
| `migration_and_roles` | Pass | PostgreSQL `170012`, three roles. A deliberate division-by-zero in a second migration rolled back the preceding schema creation on the fresh synthetic database. Migration 0001 then applied once and reapplied with no pending migration on both databases. A byte change in a scratch copy of the applied migration was rejected as `migration_history_mismatch`. |
| `genuine_pilot` | Pass | Eight current rows, eight initial versions, receipts 1 and 2 and two receipt replays. SQL compared timestamps, source UUIDs, exact measurements, version, state and approval status. |
| `synthetic_versions_and_identity` | Pass | Four versions for one key and three synthetic business changes. Three conflicts were rejected. The check distinguished exact decimal, explicit null, missing, and zero, and PostgreSQL rejected a nonfinite value. |
| `synthetic_coverage_and_quality` | Pass | First series reached 2024-02-29 03:00 UTC across the bridged gap. The other series stayed at its anchor. Invalid and incomplete loads did not advance checkpoints. One invalid measurement was quarantined with a durable rejected-attempt record. |
| `synthetic_withdrawals` | Pass | The synthetic sequence covered suspicion, restored presence, corroboration and reappearance. The runner also checked replay, too-short separation, different scope, a stale reappearance, the retention horizon and a second key left withdrawn. |
| `transaction_rollback_and_lost_ack` | Pass | Five pre-commit fault points preserved the committed data fingerprint. One post-commit acknowledgment failure resolved by replay through the committed receipt. |
| `independent_session_concurrency` | Pass | Five competing attempts received `busy`. Retries succeeded after rollback and backend termination. |
| `bounded_performance` | Pass | 960 unique synthetic benchmark observations, one revised row in a 96-row reread, one identical replay, ten batch timings and a 96-row indexed query. |
| `container_recreation_persistence` | Pass | Equality comparison passed for 15 tables in each database after container recreation. |

`preflight.ndjson` and `persistence.ndjson` hold the first and last results. `checks.ndjson` holds the eight intervening results. Step results summarize passing SQL and Python assertions. Individual query transcripts, failure-point dumps, and catalog dumps were not exported. The current `0001_warehouse.sql` SHA-256 is `843e96127009275eb13222160c7f36f89cf5b94b3dab798e0d86944442dccb11`. The gate verifies checksums through the migration runner and its deliberate mismatch test. It does not export `water_ops.schema_migration`.

## Schema and security

The gate applied the production-oriented migration to fresh databases. Typed `COPY FROM STDIN` with transaction-local constraints, the successful constrained writes, the row counts, replay and UUID conflict checks verify the loaded identities and uniqueness for these cases. The migration defines foreign keys linking roster, series, versions, receipts, pages and UUID-bound lineage. The audit inspected those definitions. The gate did not run an isolated adversarial test against every foreign key. SQL verified UTC event instants, source UUID equality, exact unconstrained `NUMERIC` including `12345678901234567890.1234567890`, separate missing and explicit null presence flags, valid zero and a nonfinite-value rejection.

The owner role migrated and read the database. Ingest loaded through its restricted grants. The gate connected as ingest and analyst, verified that neither was a superuser and that both were denied schema DDL. It tested analyst read access to `water.current_observations` and checked that analyst lacked raw-page SELECT and observation UPDATE privileges. Compose inspection establishes an internal project network and no published database port. The configuration uses SCRAM host authentication, disposable credentials and separate grants, and mounts source artifacts read-only. The gate connected within the project network. It did not perform an external reachability test or comprehensive security audit.

## Genuine pilot and synthetic reconciliation

The independent offline replay verified the roster archive and its pinned ten-series metadata, the pilot archive `20261203T105152Z-98ffcaaa6c25`, both approved terminal manifest digests, the original request/page chains and all three staging artifacts per batch. The roster report SHA-256 was `ca0f7f96c7cc742b92c918c547c71e601f086db77e3fbd210e9dabbae625acce`. Both scopes were complete, each with three pages, four accepted rows, zero quarantines and one excluded right-boundary feature. In UTC on 2026-11-15, the event times were 00:00, 00:15, 00:30 and 00:45 in the half-open **[00:00, 01:00)** window. All eight observations were provisional instantaneous discharge in ft³/s.

| Series | Values in event order | Verified terminal manifest SHA-256 |
| --- | --- | --- |
| Green River near Auburn | 650, 650, 650, 650 | `6fb6b9ebdcfa1e68656840e6253c273b6abc8a7e7aab4e1a1eda8cbdd09dc4a9` |
| Naselle River near Naselle | 298, 301, 301, 298 | `a34db35fa777fdddf0b37374fd7ae9c074640e96ec6750ab8c0fb47bd0cc9737` |

The gate compared each stored source UUID to its archived page feature. Constraints and the stage digest/coordinate checks linked the eight lineage rows to the six raw-page records.

Both initial loads reported four initial versions. A replay of each manifest returned its original receipt and counts. The SQL assertions still found eight current observations, eight versions and two receipts after both replays. There were two accepted `pilot` scopes and zero recurring checkpoint rows in the genuine validation database. Both disposable databases were removed at cleanup. These scopes are validation evidence.

The synthetic revised key moved through `12.3 → 30 → 33 → 12.3` as one initial version and three revisions, including a reversion. Equivalent content with different decimal text refreshed evidence. A later UUID and source modification change also refreshed evidence without a new version, and unchanged content returned `unchanged`. Older contradictory content returned `stale`. Equal capture with contradictory content, cross-key UUID reuse and a conflicting receipt identity each produced their named rejection. The test observed two UUIDs for one logical observation. Missing or altered artifacts, mismatched digests, incomplete captures and quarantined input were covered by the quality scenarios and offline regressions.

Capture completion orders eligible evidence per logical key. A newer read revised the measurement even with a missing or earlier source modification timestamp. SQL inspection confirms the nullable modification time is retained on current state and versions, and source fields and clocks are preserved in lineage. The archive replay independently inspected the source timestamps. The Linux gate did not export a per-row SQL result for those timestamps. Capture ordering is a local precedence rule. Multi-page reads have no upstream transactional snapshot guarantee and capture time cannot establish source publication or permanent deletion. Synthetic revisions and withdrawals are controlled fixtures.

## Recovery and admission

Every fault injected before commit returned `rolled_back` and recorded a diagnostic in a separate transaction. The runner compared the same pre-load and post-failure fingerprints across 13 business/evidence tables after each attempt. It excluded attempts and quarantine from that comparison. Coverage is derived from receipts and the checkpoint table was included.

| Injection | Writes reached before failure | Verified committed state |
| --- | --- | --- |
| `after_staging` | Typed temporary staging | Business/evidence fingerprint unchanged. No new receipt, coverage or checkpoint effect. |
| `after_receipt` | Receipt and raw-page references staged inside the transaction | Same. Receipt and linked references rolled back. |
| `after_current` | Current observation and absence decisions applied inside the transaction | Same. Current state and receipt rolled back. |
| `after_versions` | History inserted inside the transaction | Same. Current and version writes rolled back with the receipt. |
| `after_coverage` | Lineage written and recurring checkpoint computation run | Same. Checkpoint, receipt-derived coverage and prior writes rolled back. |

The runner retried the **same** artifact through all five injected failures, then allowed it to commit on the next attempt and injected the acknowledgment error after commit. It returned `commit_unknown`. SQL found one initial effect under the committed receipt. A subsequent ordinary retry returned `replayed`, found that receipt's original attempt ID, preserved the business/evidence fingerprint and reported the 04:00 UTC checkpoint. This demonstrates atomic committed warehouse effects, idempotent replay and durable receipt-based recovery in the tested cases.

An independent writer held the transaction admission lock after staging. Same-artifact, overlapping-window and different-series attempts each returned `busy` while it held the lock. After release, the original succeeded, its replay reused the receipt, and the other two attempts applied. Two more contenders received `busy` while an independent connection held the lock. One applied after explicit rollback. The other applied after verified `pg_terminate_backend` terminated the holder. The database-wide nonblocking lock governs cooperating writers using the admission contract. Keep this design for the pilot. The bounded run establishes no material need for finer locks.

## Coverage and absence

The synthetic checkpoint remained at its anchor when an empty recurring scope arrived ahead of a gap. An out-of-order manual scope added accepted coverage without advancing it. The first bootstrap reached 01:00 UTC. An overlapping and adjacent recurring bridge advanced it to 03:00 UTC. An already covered overlapping window left it unchanged. The bad manifest digest, incomplete capture and invalid measurement left the checkpoint unchanged. A completed empty acquisition can establish an accepted queried scope under the lane rules. It does not establish sample completeness.

The first eligible absence changed the current state to `suspected` without adding a version. Replaying the receipt supplied no second independent read. The fixture used identical capture start and completion timestamps within each run. The half-hour follow-up and a same-start/different-end follow-up left suspicion unresolved. A fresh sighting cleared suspicion without a version. A later pair with the same approved roster and exact scope, distinct executions and one hour between first completion and second start produced a withdrawal version retaining the prior measurement and content receipt. A stale sighting did not clear it. A new sighting produced a reappearance version. Manual, incomplete and beyond-horizon absence were ineligible. The SQL enforces matching roster, matching half-open scope and the one-hour rule. The test used one roster and did not exercise a separate wrong-roster absence fixture. The policy records corroborated absence, a conservative operational interpretation of source behavior.

## Persistence and cleanup

The runner required distinct PostgreSQL container IDs around `--force-recreate` in the same Compose project, with its named `database` volume mapped to the data directory. The retained pre-recreation fingerprint file records sorted row digests and counts for **15 tables per database**. After recreation the runner independently recomputed the fingerprints and asserted exact equality before emitting the passing persistence record. The two container IDs and second fingerprint set were not separately exported.

The comparison covered location, series and roster metadata, observations and versions, UUIDs, execution, receipts and their derived accepted coverage, checkpoints, absence, attempts, quarantine, raw-page references and row lineage. The genuine fingerprint has 8 observations, 8 versions, 2 receipts, 8 lineage rows and no checkpoints or absence rows. The synthetic fingerprint has 970 observations, 977 versions, 45 receipts, 2 checkpoints, 9 absence rows, 67 attempts, 1 quarantine row and 1,080 lineage rows. The raw bodies and migration catalog were outside this comparison.

`postgres-state.txt` records a running, healthy container immediately before teardown. `cleanup.txt` records stopping and removing the generated container and removing its named volume and network. The runner also performs label-scoped container, volume and network absence checks and fails cleanup if any output is nonempty or a command fails. The final cleanup status records that those checks passed. The raw inventory outputs were not retained, and the audit did not query the Docker daemon. This was same-volume recreation and cleanup, with no physical restart or disaster recovery exercise.

## Bounded benchmark

The ten timed initial loads inserted 96 rows each. The eleven distinct benchmark loads include the 96-row reread, which recorded one revision and 95 unchanged rows. One additional identical replay returned the existing receipt. The reread transaction duration was not exported.

| Measurement | Minimum | Median | Maximum | Sum |
| --- | ---: | ---: | ---: | ---: |
| Initial load transaction | 428.900 ms | 480.224 ms | 563.270 ms | 4.912029 s |
| Typed staging portion | 6.498 ms | 6.776 ms | 8.195 ms | 0.070528 s |
| Reconciliation portion | 409.237 ms | 458.363 ms | 547.816 ms | 4.705260 s |

The ten-transaction sum excludes artifact construction and pre-transaction validation. The full benchmark took **5.828358 s**, including fixture I/O, reread, replay and query/report work. The replay took **19.387 ms** wall time. The range query ran in **0.080 ms** with **0.222 ms** planning time. It used a bitmap index scan on `observation_pkey` feeding a bitmap heap scan with four exact heap blocks, 96 visible rows and zero shared read blocks in the retained plan. Total relation sizes were 278,528 bytes for observations, 598,016 for versions, 212,992 for receipts and 655,360 for lineage, totaling 1,744,896 bytes including indexes.

The complete gate took approximately **47 seconds**, from the run identifier's UTC start timestamp to the final report's file modification time after cleanup. The runner does not store a dedicated total-duration measurement. The configured envelope was 1.5 CPUs and 768 MiB RAM across PostgreSQL and the Python worker, approximately 512 MiB additional storage provision, and about ten minutes including cleanup. Peak CPU, RAM and disk use were not sampled. The native Windows experiment separately recorded 95–118 ms initial transactions, a 77 ms replay and a 0.095 ms indexed query. The workload shape is comparable and the environments differ. These timings describe the bounded local runs. The roughly 86,400-observation engineering evaluation belongs to Phase 7.

## Acceptance and evidence retention

| Requirement | Assessment |
| --- | --- |
| Relational schema, versioned migrations, roles and security boundaries | **Verified** within the scoped DDL, grant and topology checks above. |
| Artifact verification, typed bulk COPY, exact numerical representation and UTC handling | **Verified** through archive replay, typed staging, constrained database writes and row assertions. |
| Transactional reconciliation, append-only versions and durable receipts | **Verified** through archive and synthetic loads, transitions and receipt replays. |
| Concurrency admission | **Verified** for cooperating connections, including rollback and termination. |
| Gap-aware coverage and conservative withdrawal confirmation | **Verified** in disposable validation databases. |
| Genuine integration, pre-commit fault injection and post-commit receipt recovery | **Verified** through the individual Linux step records. |
| Approved Linux PostgreSQL, persistent-volume recreation and project-scoped cleanup | **Verified** from runtime records, per-database fingerprints and the bounded runner's reported checks. |
| Full 90-day acquisition, free registered USGS key, sustained quota and durable cross-process request budgets, scheduled acquisition and production Airflow | **Conditional** future operational scope. |
| Project dbt transformations and atomic publication, larger-scale verification, sustained uptime, hosted CI, independent wheel-lock rebuild, public presentation and publication | **Unexecuted** in this phase. The earlier synthetic compatibility experiment remains separate. |

The nine private files of the successful run have a closeout inventory SHA-256 of `29d20640140302013807df534662afff0d48a206c995ec5feb531af74e02b507` over sorted UTF-8 `file-name<TAB>sha256<LF>` lines. The audit rechecked the 34 readable research files, 272 Phase 2C evidence files, three acquisition archives, and nine files from the earlier failed and native warehouse runs against their retained fingerprints. Evidence stays outside Git. The [Phase 5 specification](analytics-handoff.md) is ready for separate owner scoping.
