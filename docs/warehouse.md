# Phase 4 PostgreSQL warehouse

Phase 4 is accepted and closed. The warehouse implements the [accepted acquisition contract](warehouse-handoff.md) and passed the [Linux verification gate and evidence audit](warehouse-verification.md) on PostgreSQL 17.12, Python 3.12.16 and Psycopg Binary 3.3.9. The gate uses only the database server and a short-lived Python process from the retained Phase 2C image. The Phase 3 checkpoint is `935bfe9`.

## Design decisions

- Keep two schemas. `water` contains source metadata, current state, histories and read interfaces. `water_ops` contains receipts, coverage, evidence and quality records. Transaction-local temporary tables hold typed COPY rows and reconciliation decisions. These isolate uncommitted inputs and disappear on commit or rollback.
- Use ordered, checksum-verified SQL migrations with transactional DDL and a small Python runner. A large migration framework adds installation and configuration overhead for a PostgreSQL-only schema. A one-time privileged bootstrap creates roles and an empty database. Ordinary migrations run as the database owner and preserve existing state.
- Use an append-only version table with a current pointer and separate evidence clocks. This retains an initial version, genuine business revisions, withdrawals and reappearances. Refreshing evidence has no version effect. A separate global UUID map permits multiple source UUIDs for a single logical observation while preventing cross-key aliasing.
- Serialize warehouse writes with a nonblocking transaction advisory lock for the whole database. The ten-series pilot is small. Series-only locks would leave shared UUID collisions, roster registration and migration ordering to additional lock protocols. A retry receives the same receipt after an ambiguous commit.
- Use capture completion to order distinct complete reads. Provider modification time remains provenance. Equal capture times with contrary state are ambiguous. Historical evidence cannot replace newer state. Absence uses a stricter rule than ordinary presence because the source exposes no tombstone feed and paginated reads have no snapshot guarantee.
- Keep tables unpartitioned. The 86,400 observation estimate assumes uninterrupted 15-minute cadence. The primary keys serve series/time and per-observation history reads. Additional indexes serve receipt identity, coverage and failed-run review. Use bounded measurements before reconsidering indexing or partitioning.

## Model

```mermaid
erDiagram
    LOCATION ||--o{ SERIES : identifies
    SERIES ||--o{ ROSTER_SERIES : selected_as
    ROSTER ||--o{ ROSTER_SERIES : fixes
    ROSTER ||--o{ EXECUTION : admits
    ROSTER_SERIES ||--o{ RECEIPT : scopes
    ROSTER_SERIES ||--o| CHECKPOINT : anchors
    EXECUTION ||--o{ RECEIPT : supplies
    ATTEMPT ||--o| RECEIPT : commits
    ATTEMPT ||--o{ QUARANTINE : diagnoses
    RECEIPT ||--o{ RAW_PAGE : identifies
    RAW_PAGE ||--o{ LINEAGE : locates
    SERIES ||--o{ OBSERVATION : measures
    OBSERVATION ||--|{ OBSERVATION_VERSION : evolves
    OBSERVATION ||--|{ SOURCE_UUID : maps
    SOURCE_UUID ||--o{ LINEAGE : corroborates
    RECEIPT ||--o{ OBSERVATION_VERSION : records
    RECEIPT ||--o{ ABSENCE : informs
    OBSERVATION ||--o{ ABSENCE : tracks
```

The key for a current observation is source, series and UTC observation instant. Its history adds an integer version. Version 1 records the initial insertion. Later business changes, confirmed withdrawals and reappearances can add versions. The same business hash may recur. A withdrawal version points to both the decision receipt and the last content receipt. Current state retains the observation when withdrawn. The source UUID map is unique per source and UUID. Its composite foreign key in lineage binds each page feature to the correct observation. Several UUIDs may corroborate one observation.

`water.series_metadata` exposes the PostgreSQL dimensions and digest-bound station and series feature snapshots. Time-zone-less series metadata stays as raw text. A roster digest binds the source metadata and its selection. Time-series identifiers and leading-zero codes are text. PostgreSQL stores exact `NUMERIC`, original value text, field presence, `TIMESTAMPTZ`, UUIDs, digests, and source quality text. Raw bodies stay outside PostgreSQL. Page ordinal, source UUID, feature ordinal, object digest and original source fields supply the lineage.

Database constraints enforce identity, foreign keys, accepted source axes, hash shape, interval order, admissible transitions and finite values. The loader validates UTC timestamp precision, whether a decimal fits PostgreSQL without rounding, exact raw artifacts, scope and business-content hashes. It preserves the difference between missing, explicit null and zero. The source event time, source modification time, page receipt, capture completion, warehouse version time and future publication time represent distinct clocks. The source contract leaves first publication time unknown.

## Apply and recover

Use the digest from reviewed intake as the required `--manifest-sha256`. The CLI pins the accepted roster report SHA-256 and matches the configured series IDs to the audited metadata bodies. It validates the terminal manifest and its relative path, then replays the original ordered pages and request journals. It serializes the replay result and compares all three stage files byte-for-byte before database admission. This detects normalization drift or altered staged bytes. A manifest digest anchors a trusted local intake decision. The loader does not authenticate source responses beyond the acquisition provenance. Replay costs an extra read and bounded in-process normalization, and prevents unverified staging from bypassing the source contract.

Psycopg loads typed observations and verified page references with `COPY FROM STDIN`. Temporary tables enforce key uniqueness and compatible types. Set-oriented SQL checks record count, half-open boundaries, evidence clocks, page coordinates and cross-batch UUID mappings. Capture completion orders evidence per key. A newer capture can revise business content even when the source modification clock is missing, equal or earlier. Older content contributes lineage without overwriting newer state. Equal capture with contrary state or content rejects the batch. An equal capture with the same present content can add lineage without changing the current row. A newer identical business record can refresh representative UUID, original text and source clocks without changing its version.

The loader acquires one transaction advisory lock before roster registration, receipt lookup or mutation. Migrations and checkpoint initialization obey the same order. A busy connection returns a retryable disposition without holding up the active writer. Transaction rollback or session termination releases the lock. The gate uses independent connections to contend on the same artifact, an overlapping scope and a different series. Plan for serialized writes at pilot scale.

Execution plus logical batch is unique. The manifest and processing identities are independently unique, and the receipt binds both staging digests, the processing marker digest and the approved roster. A new execution may reread the same logical window. Matching immutable identity returns the existing receipt and its original committed counts and coverage effect. Conflicting identity and artifact reuse rejects the load. The receipt ID orders warehouse commits under admission, with possible gaps from rolled-back sequence allocations.

Current state, versions, raw page and row references, coverage, receipt and the committed attempt are in one transaction. There is no implicit transaction retry. If a commit acknowledgment is lost, retry the same manifest and digest. The existing receipt determines the outcome. Failure diagnostics use a separate short transaction after rollback. Quarantine stores sanitized codes and raw page and feature references. A conflict attempt retains the verified intake identities and its conflict count. A lost connection can prevent durable failure diagnostics. The returned `diagnostic_recorded` flag distinguishes that case. A commit-unknown outcome is resolved against the receipt, which already carries the successful attempt ID if the transaction committed. This provides idempotent replay and atomic warehouse effects.

## Coverage and withdrawal

`water.accepted_coverage` derives one accepted half-open scope per receipt. An empty, completely queried and eligible scope can appear in coverage. Counts identify observed samples and boundary exclusions separately. Coverage alone establishes neither cadence nor measurement completeness. There is no analytical publication checkpoint in this phase.

Run `init-checkpoints` with an explicit frozen UTC anchor to enable the recurring lane. Only committed `bootstrap` and `recurring` windows can move those checkpoints. PostgreSQL combines adjacent and overlapping ranges and advances only across the component containing the anchor. Gaps hold the checkpoint until their bridge commits. Historical manual, recent and older reconciliations, pilot runs and roster probes contribute their own accepted scopes. They have no recurring checkpoint effect. The `checkpoints` JSON maps approved series IDs to UTC coverage ends for `water_reliability.cli plan recurring --checkpoints`.

The withdrawal policy requires two complete eligible `recent` or `older` reads for the same exact half-open scope and approved roster, from different executions. The second must start at least one hour after the first completes. Only observations within the accepted 90-day planning horizon at capture are eligible for absence inference. This bounds the inference and provides time separation in the absence of tombstones and source snapshot isolation. The first absence is suspicion. The second corroborates the project's withdrawal state. Different window shapes, repeated processing, historical/out-of-order results, archived pilot or manual reasons, and incomplete or conflicting reads cannot confirm withdrawal. Fresh presence resolves suspicion or creates a reappearance version after confirmation. Version history and the absence log preserve both evidence reads. The gate exercises these states with synthetic input only.

## Roles, execution and Phase 5

`water_owner` owns the two schemas and migrations. `water_ingest` can stage data and write facts and receipts within its table grants. It cannot alter schema, delete warehouse history or update version rows. `water_analyst` can read the curated interfaces and cannot stage, apply or migrate. The isolated PostgreSQL instance is separate from Airflow metadata. Keep later Airflow tasks on a restricted ingestion login and provide dbt only approved read grants and its own candidate-write role. PostgreSQL attaches to an internal Docker network without published ports. Inject role passwords through a private Linux runtime file. The CLI uses libpq `PGPASSFILE` or owner-managed runtime credentials. Avoid passwords in command arguments and maintain source and database storage on private native Linux paths or Docker volumes.

Migrations apply in lexicographic sequence from `0001`, with exact SHA-256 recorded in `water_ops.schema_migration`. Equivalent reapplication is a no-op. Missing, renamed, reordered or modified history fails. Pending migrations are applied in one transaction in this small schema, so an error rolls back the entire pending set. Use a new numbered file when changing an applied schema. The migration uses standard PostgreSQL DDL and does not replace databases.

For a provisioned private service with the package installed (`pip install '.[warehouse]'`) and a role-specific passfile, run these commands from the repository root. The migration invocation chooses the owner role and apply operations use the ingest role. Keep the passfile and approval inputs private.

```bash
python -B -m water_reliability.warehouse.cli migrate
python -B -m water_reliability.warehouse.cli load "$MANIFEST" --manifest-sha256 "$DIGEST" --roster "$APPROVED_ROSTER"
python -B -m water_reliability.warehouse.cli init-checkpoints --anchor "$UTC_ANCHOR" --roster "$APPROVED_ROSTER"
python -B -m water_reliability.warehouse.cli checkpoints --roster "$APPROVED_ROSTER"
```

The [Phase 5 handoff](analytics-handoff.md) identifies the implemented input relations, access boundaries, receipt-generation freeze, dbt candidate checks, and atomic publication and retention requirements.

## Owner verification gate

Run from the repository root in ordinary PowerShell with Docker Desktop already started and the Phase 2C images retained.

```powershell
wsl -d Ubuntu -- bash scripts/warehouse.sh verify
```

| Scope | Bound |
| --- | --- |
| Images and dependencies | Local digest-pinned PostgreSQL 17.12 and the retained Phase 2C image ID with Python 3.12.16 and Psycopg Binary 3.3.9. The runner validates both references before calling Docker. It exports its validated PostgreSQL pin as the required `WATER_POSTGRES_IMAGE` Compose input. Image preflight fails if either image is absent. The gate performs no installs or pulls. |
| Services | One PostgreSQL container with two disposable databases, one internal project network and one Linux-backed Docker volume. A short-lived validation container uses the retained image solely as a Python runtime. |
| Runtime resources | PostgreSQL 0.75 CPU, 512 MiB RAM, 128 PIDs, 96 MiB shared memory. Validation 0.75 CPU, 256 MiB RAM, 64 PIDs, 32 MiB tmpfs. Peak configured container memory limits total 768 MiB. |
| Disk | Reserve approximately 512 MiB of free local Docker and WSL storage for PostgreSQL initialization, WAL, two small databases, and private scratch. This estimate excludes the already-retained images and is not a filesystem quota. PostgreSQL container logs rotate at 2 MiB with two files. |
| Data | 8 genuine accepted pilot observations in their own database. Performance run has 960 unique synthetic observations, one changed row in a 96-row recheck and one identical replay. Other controlled scenarios add fewer than 50 unique synthetic observations. |
| Time | 30 seconds for application preflight, 85 seconds for each of the two database starts, 180 seconds for integration, 35 seconds for the persistence check, and bounded removal and inventory checks. Allow up to about 10 minutes including failure cleanup. |
| Evidence | `artifacts/warehouse/water-warehouse-<run>/` contains step NDJSON, the bounded query plan, image and Docker versions, persistence fingerprints and a cleanup summary. Partial results are preserved on failure. Docker prerequisite failures record the failed operation in `prerequisite-error.txt`. Failed inspections include the validated reference. Malformed input is redacted. |
| Cleanup | Stop the named verification container if needed and remove only the unique Compose project's services, network and volume. Verify label-scoped removal. Delete the native Linux scratch directory containing copied raw evidence and disposable credentials. The runner does not start Airflow/dbt or use public networking. |

The gate checks migration rollback and recovery, restricted roles, genuine source values, zero pilot rejections, receipt replay, revision/reversion, overlapping and gapped coverage, withdrawal corroboration, concurrent attempts, independent session termination, pre-commit fault points and simulated acknowledgment loss. It then recreates the database container with the same volume and compares table fingerprints across both databases. The bounded performance evidence covers COPY, reconciliation and transaction timings, a replay, relation sizes and an actual synthetic range-query plan. It does not measure deployed throughput, uptime or disaster recovery.

The first Linux attempt, `water-warehouse-20261203t115206z-7bf8fbaf`, stopped at image inspection before creating Docker resources. The runner's PostgreSQL digest omitted the `e` in `70ec7277` and Compose had an extra `6` at the same location. The repair uses the 64-character repository digest recorded by the successful Phase 2C pull and inspection. The Python runner still uses the retained Phase 2C local image ID. Run `bash tests/warehouse_prerequisites.sh` with Bash and standard core utilities to exercise the preflight and check Compose inputs with Docker stubbed out.

## Verification recorded during implementation

- Windows Python 3.12.16 passed 61 full offline tests, 60 CI-mode tests, 21 acquisition regression tests, 10 warehouse unit tests, and nine compatibility unit tests. Each invocation had zero failures and zero skips. The targeted acquisition and warehouse tests are subsets. CI mode excludes one private research integrity test by design. Dependency integrity, Ruff, compilation, Bash syntax and Git whitespace checks passed.
- A supplemental native Windows run used PostgreSQL 18.3 with Python 3.13.15 and Psycopg Binary 3.2.10. All eight database scenarios passed, including eight genuine pilot rows, eight initial versions, two receipts and two idempotent replays. A native PostgreSQL process restart against the same local cluster preserved fingerprints for 15 tables in each database. The supplemental environment used disposable loopback authentication and did not test Docker volume recreation or the supported Linux package versions.
- The bounded native synthetic run inserted 960 unique observations and applied one revision in a 96-row reread. The ten load transactions took 95–118 ms each. The full experiment took 2.851 s, including fixture I/O and execution, and its identical replay took 77 ms. The primary-key bitmap scan returned 96 rows in 0.095 ms execution time. The four inspected relations occupied 1,744,896 bytes including their indexes. These figures describe the native synthetic experiment only.
- The owner-run Linux gate `water-warehouse-20261203t120216z-d30e9333` passed all ten scripted steps and project-scoped cleanup. The audit rechecked the pilot inputs, runtime pins, persistence results and measurements. The Phase 2C wheel lock rebuild and hosted CI remain unverified. [Linux audit](warehouse-verification.md)
