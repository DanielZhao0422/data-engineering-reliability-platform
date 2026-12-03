# Phase 5C analytical integration evidence audit

**Phase 5 accepted and closed on 2026-12-03.** Owner run `water-analytics-20261203t205945z-dba5686f` passed on the retained Linux runtime after the fingerprint role and evidence-routing repair. The audit independently inspected the archives, exports, dbt files and fingerprint inventory, and checked the runner for assertions whose raw query results were transient. The terminal message agrees with `report.json` (`passed`, `complete`, `cleanup: passed`), all six scenario records, the additional fingerprint-preparation record and the persistence comparison. The gate was not rerun for closeout. [Implementation and earlier execution history](analytics.md)

## Retained runtime and files

| Item | Evidence from the successful run |
| --- | --- |
| PostgreSQL | 17.12 (`170012`) queried in both databases. Both warehouse and analytical migrations applied, and reapplying the analytical migration found no pending file. |
| Image | Repository reference `docker.io/library/postgres@sha256:1eff563f6c868b9b433566e9f3cf6e5c79fbd3b95bf70ec7277d376cdbfc50d7`. The reported image ID has the same digest. |
| Python worker image | Local image ID `sha256:ce6f3087b11e8062d39a6a5d52dc225729de97a0866787f79f4043826b704f95`. Both images match Phase 2C and report Linux amd64. |
| Python and adapter | CPython 3.12.16 on Linux x86_64, Psycopg 3.3.9 with its binary implementation and package version 3.3.9. dbt Core 1.12.8, dbt-postgres 1.11.0 and experimental parser 2.0.11. |
| Preflight | In-image `pip check` passed, both acquisition archives verified and architecture and binary driver assertions passed. A fresh Linux installation from the hash-locked requirements remains unexecuted. |
| Isolation | Owner launched via Ubuntu WSL. Docker Engine 29.10.1 server reported Linux amd64 and Compose reported v5.8.1. No new image pull or dependency install was part of the gate. PostgreSQL ran on a private network with an isolated named volume and no published host port. |

`preflight.ndjson`, `docker.txt`, `images.txt`, `role-setup.txt` and `postgres-state.txt` record the runtime and setup. The successful run retains 455 files beneath the ignored `artifacts/analytics/` directory. The closeout inventory hash is `24022239a4804c78f7ba48895fb8803685d149a9d5f5fbe179d941267e43085a` over sorted UTF-8 `relative-path<TAB>sha256<LF>` lines. [Retained runtime baseline](local-infrastructure.md#phase-2c-runtime-baseline)

## Scenario results

| Step in checks.ndjson | Recorded outcome |
| --- | --- |
| `migrations_and_runtime` | Pass. Two PostgreSQL 17.12 databases initialized with migration reapplication verified. |
| `genuine_pilot_and_roles` | Pass. Eight present provisional observations and eight initial versions committed through two receipts, and both exact artifacts replayed. Generation 2 published at epoch 1. Reader private-access denials and dbt write denials passed. |
| `stable_snapshot_and_first_release` | Pass. Generation 5 first release published. Interrupted freeze rolled back. Interrupted build state was abandoned. A second generation-5 candidate used its frozen inputs after later commits. Stale promotion failed. |
| `build_test_and_row_failures` | Pass. Broken model, failing added singular test, substituted required model and altered candidate output each triggered the expected rejection. |
| `atomic_promotion_and_recovery` | Pass. Pre-commit fault and independent-session admission contention preserved the earlier release. A simulated lost post-commit acknowledgment resolved by receipt replay at generation 22, epoch 2. Both release pins were readable. |
| `rollback_and_subsequent_publication` | Pass. Rollback selected generation 5 at epoch 3 and retained generation 22 as the high-water mark. Fresh generation-22 promotion succeeded at epoch 4. |
| `analytical_fingerprint_preparation` | Pass. Recorded 21 genuine and 108 synthetic relation fingerprints, then compared them after recreation in `persistence.ndjson`. |

## Actual dbt invocations

The audit matched each `manifest.json` to its `run_results.json` invocation UUID, verified unique invocation UUIDs, reconciled the status totals with both `console.txt` and `dbt.log`, and checked the candidate-specific source and output schema bindings and model/test inventories. Each of the five production models is a table. Each clean test execution had **seven mandatory singular tests and ten generic tests**. The singular checks were `candidate_generation`, `coverage_invariants`, `discharge_reconciliation`, `freshness_invariants`, `output_keys`, `reliability_reconciliation` and `revision_consistency`. The generic inventory covered two accepted-values checks, five required-field checks, two uniqueness checks and one series relationship.

| Candidate and case | dbt run invocation and outcome | dbt test invocation and outcome |
| --- | --- | --- |
| `53973c61` genuine | `3e78c915-0101-4576-9288-f49568a0939e`, five successes | `4ca599b1-e0e9-4cdb-a051-78fe430ab5de`, 17 passes |
| `2d5199e2` first synthetic | `42e3e6b8-c541-4790-b8e7-16284dacf7d8`, five successes | `f3cefcbf-43e5-4d50-8633-495b2554cdce`, 17 passes |
| `0d48e311` stale | `3b740742-63c0-46c7-8949-1f12fcd86a18`, five successes | `0218bdfd-0bf5-49dc-a197-4a067e6f367b`, 17 passes |
| `a432000c` broken model | `3b39739d-9d2b-4f6a-8464-40583e34010e`, two successes, one error, two skips | Blocked |
| `676a572c` failed quality | `85c35de4-b6a3-42db-a9a0-d599d652ea51`, five successes | `0b330451-1657-4809-a82e-7a7f991a1534`, 17 passes and one intentional failure |
| `4bb2381b` substituted model | `39c49063-4afd-4bed-b225-726a610ac63c`, five dbt successes with the wrong inventory | Blocked |
| `cd9833bc` altered after tests | `f9ca27e1-1faa-4a95-bf51-481230b39f9e`, five successes | `a395a0bf-6a3f-49a7-a94f-8dd7f1fe2454`, 17 passes |
| `40601fd2` benchmark | `984d03e6-7be2-47e4-bb41-d6442120d6d0`, five successes | `0a419a95-e2cd-4dc2-986b-6b26d60f9a56`, 17 passes |
| `a5023050` after rollback | `8eb3b9fd-c340-4c3b-8137-1b5f5f33af8f`, five successes | `5d184d4b-0556-48e2-b48a-7ad43e444f8f`, 17 passes |

Nine model invocations produced 45 node results (42 successes, one deliberate error, two dependent skips). Seven test invocations produced 120 node results (119 passes, one deliberate failure). Six complete successful builds each ran five required models and passed all 17 tests. Four of these were published across the two databases. One passed validation and became stale. One failed validation after a post-test alteration. The added `intentional_quality_failure` returned one violating row and was required to pass with the rest of that invocation's enabled test inventory. All seven production singular checks passed even in that fault case. The broken `series_catalog` referenced a deliberately absent relation and skipped downstream `discharge_daily` and `series_freshness`. The substituted `unapproved_revision_model` replaced `revision_events` and was rejected despite successful dbt execution.

All four benchmark artifact SHA-256 values matched the run/test attestation in `checks.ndjson`. For the other invocations, invocation consistency and statuses were independently checked and manifest/results files are hashed in the closeout inventory. Their database-side attestations are represented by the candidate metadata digest and the runner's validation assertions. The retained run has no raw candidate metadata dump. For each export, hashing each exact PostgreSQL JSONB payload, sorting the row hashes and hashing the concatenation independently reproduced all five model digests in the release header and the pre-recreation candidate relations.

## Genuine archived pilot

The audit read the original archived response pages and accepted NDJSON from `20261203T105152Z-98ffcaaa6c25`. It verified the page sizes and checksums, the two exact one-hour manifest scopes and the original accepted outputs. Each response chain contained five source features including one at the right boundary. Four from each station belonged to **2026-11-15 [00:00, 01:00) UTC**.

| Series | Readings at 00:00, 00:15, 00:30 and 00:45 UTC | Min / mean / max in ft³/s |
| --- | --- | --- |
| Green River near Auburn | 650, 650, 650, 650 | 650 / 650 / 650 |
| Naselle River near Naselle | 298, 301, 301, 298 | 298 / 299.5 / 301 |

The generation-2 release `53973c61-61af-4326-b677-f386ab76f6fb` had one catalog row per approved series and one daily and freshness row per series. Both sampled rows carry 3,600 window and queried seconds, four expected, four queried and four valid slots, zero absent queried slots, completeness 1 within the queried hour, and four provisional samples. The other eight series have zero queried slots, four unqueried slots, zero missing queried slots and null sample statistics and queried completeness. The UTC date groups that hour. The release supplies no complete-day or continuous historical coverage claim.

The two durable historical-scope receipts were 1 and 2. Their eight linked version-1 rows match the original values and statuses. Receipt reuse added two attempts and zero new versions or receipts. All transitions were initial and the recurring checkpoints were absent. Operational output recorded four attempts, two applied, two reused, eight inserts, zero revisions, zero coverage advances, zero rejected attempts and zero quarantines. The receipt and attempt clocks place that row on December 3, distinct from November 15 observation time. Both latest valid observation times are 00:45 UTC, with an event age of 1,628,094.551332 seconds at the frozen 20:59:54.551332 UTC December 3 reference. Acquisition/capture finished that morning, the warehouse recorded the loads shortly before the freeze, and release publication occurred at 21:00:09.717243 UTC. These are separate clocks. The age describes archive age at evaluation. The eight unsampled series have unknown observation freshness.

## Synthetic metrics and conditions

| Product and unique grain within release | Observed and reviewed semantics |
| --- | --- |
| `series_catalog` by source and series | Exactly two synthetic series and ten genuine series with unique keys. Catalog fixes instantaneous discharge parameter `00060`, statistic `00011` and `ft^3/s` for the approved roster. |
| `discharge_daily` by source, series and UTC date | Synthetic series one on February 29, 2024 had min 0, max 8, arithmetic mean 4 and two numeric values. One value was zero, one field missing and one explicit null. The approved 8 and three provisional present rows are distinct. The overlapping receipt added no duplicate duration. Two hours queried out of 24 gave eight queried slots of 96, 88 unqueried, four absent queried slots and two valid queried slots (2/8). March 1 had four queried, three absent and one valid slot (1/4). The other series on March 1 had zero queried, 96 unqueried, zero queried absences and null completeness. A retained withdrawn row is excluded from the numeric denominator while still occupying its observed slot. Ten benchmark days held 96 values each at 7.5, with 96 queried slots and mean 7.5 each day. |
| `series_freshness` by source and series | Tests tied observation age to the frozen `as_of` and checked latest valid versus latest present event time. Synthetic coverage ends February 29 at 02:00 and 01:00 UTC, while series one's latest event is March 11 at 23:45. Later scoped receipts and acquisition/recording clocks serve different purposes from contiguous recurring coverage. |
| `revision_events` by source, series, event instant and version | 975 version rows from 969 keys with 969 initial versions, three business revisions, two withdrawals and one reappearance. The 8 → 8 approval change contributes no measurement revision. The 8 → 9 → 8 sequence contributes signed +1 and −1, absolute 1 each, and one business-content reversion. A decimal-format refresh was counted operationally without a new version. Withdrawal records carry distinct decision and content receipts. Reappearance is separate from revision. |
| `load_reliability` by UTC operational day | 22 committed loads and 24 attempts, including one receipt reuse and one rejected unattributed incomplete attempt. Two committed loads were empty, three advanced recurring coverage, and the receipt totals included three revisions, one refresh, two suspicions, two corroborated withdrawals and one reappearance. Recorded failure fraction was 1/24. Busy publication is a separate operation and is outside these load-attempt measures. |

The daily mean uses exact numeric samples for present measurements. Suspected or withdrawn values stay visible via counts and are excluded from valid sample statistics. The model assumes a 15-minute UTC grid for slot expectations. Off-grid present observations can contribute to sample statistics independently of that grid. Queried completeness uses `NULLIF(queried_slots, 0)`, and recorded load failure fraction uses `NULLIF(attempts, 0)`. Missing measurements and unqueried periods require distinct display labels. Instantaneous rates support sample statistics in ft³/s. A time-integrated volume, an official USGS daily statistic, sustained actual cadence, first-source-publication lag, and a scheduled availability denominator require separate evidence or a different measure. Operational averages use recorded attempt intervals, including prevalidation when recorded. The archived scope and fixed analytical reference must accompany the metrics. [Metric definitions](analytics.md#warehouse-inputs-and-model-inventory)

## Frozen inputs and quality gates

Generation is the greatest committed warehouse receipt ID across a database, with zero when empty. The freezer first acquires session advisory admission on the warehouse key, begins a repeatable-read transaction, acquires the same transaction-level key and releases the session lock. Commit of the frozen relations and metadata releases the transaction lock. Independent later warehouse transactions can proceed while dbt reads private copies. The gate froze two generation-5 candidates with nine current observations, nine versions and five receipts. Both substantive input inventories matched one another and their own post-load, pre-recreation fingerprints. The two single-row context digests differ because each records its own identity and reference time. The stale manifest binds all nine sources to its own frozen schema. Its sealed output kept nine revision events, against 975 version rows and 22 receipts in the later freeze. This tests build after later commits with earlier inputs held fixed.

| Controlled fault | Rejection and lifecycle | Pointer and prior release |
| --- | --- | --- |
| Interrupted freeze | Injected before snapshot commit, verified schema absent and zero candidate records. | Called before first synthetic promotion, so there was no earlier synthetic release in that branch. |
| Interrupted build | Runner set a persisted candidate to `building` then verified explicit transition to `abandoned`. No dbt invocation or sealed output. | First release stayed current through the stale/failure sequence. This is an interrupted-state simulation rather than process termination during dbt. |
| Broken model | `dbt_run_failed`, build rejected. Promotion returned `candidate_not_validated`. | First pointer unchanged and pinned bytes matched. |
| Failed quality test | `dbt_test_failed`, build rejected. Promotion returned `candidate_not_validated`. | First pointer unchanged and pinned bytes matched. |
| Required model substituted | `dbt_model_inventory` before testing. Build rejected and promotion returned `candidate_not_validated`. | First release remained pinned and readable. The scenario asserts the pinned bytes here, with pointer assertions in adjacent cases. |
| Candidate rows altered | dbt passed, then the runner removed candidate catalog rows. `candidate_output_mismatch` rejected validation of the built candidate. | First pointer unchanged and pinned bytes matched. |
| Stale publication | `candidate_stale` at promotion after warehouse advancement. The sealed candidate stayed validated and private. | First release remained current. |

Validation binds the expected run and test invocation inventories and hashes to the candidate. It checks output fingerprints before and after tests, then rechecks artifacts, inputs, row fingerprints, keys, counts and required accepted coverage when sealing. Sealing copies exact rows into a separate publisher-controlled relation. Promotion checks live generation, checkpoint fingerprint, expected previous release and epoch, and historical bounds. It uses the sealed copy. A valid candidate can go stale whenever a new receipt commits or the admission preconditions change. Repeated warehouse writes can starve promotion. Phase 6 should test sequencing and deferral and Phase 7 should measure it under load. [Build and publication implementation](analytics.md#lifecycle-reads-and-recovery)

## Publication, recovery and consumer pins

| Synthetic sequence | Release | Generation | Epoch | Highest generation |
| --- | --- | --- | --- | --- |
| Initial publish | `2d5199e2-c84c-4577-80e4-ee79cbda8389` | 5 | 1 | 5 |
| Second publish and replay | `40601fd2-5059-4613-bcee-807e4ef50435` | 22 | 2 | 22 |
| Controlled rollback | `2d5199e2-c84c-4577-80e4-ee79cbda8389` | 5 | 3 | 22 |
| Fresh publish after rollback | `a5023050-323a-4301-b10e-80837a5123a4` | 22 | 4 | 22 |

The synthetic verified-through time was 01:00 UTC February 29, 2024 throughout this sequence. The second release has a wider display window than its required coverage. Current release, epoch, generation high-water and published-through checkpoint are committed with the operation receipt and release rows. An independent reader saw the initial pointer during the forced pre-commit failure, and the same pointer survived rollback. A different session holding warehouse admission caused `warehouse_busy` for the publisher. After a simulated acknowledgment loss after commit, retrying the identical UUID returned a durable `replayed` receipt at epoch 2. Four persisted synthetic receipts account for the four completed pointer moves. The pre-commit and busy attempts left no additional receipt or epoch. This verifies atomic publication and receipt-based recovery for the controlled boundaries.

Rollback was epoch-guarded and restored the byte-identical first release. The implementation only changes analytical publication metadata and records a rollback operation. The generation-22 warehouse remained admissible for the subsequent promotion and the highest generation stayed 22. The gate did not retain a separate whole-warehouse before/after rollback digest. The two database scopes have independent generations and epochs.

The runner resolved the current release with the reader role and read all five products through a release pin, including byte-identical reads of the older synthetic release across promotion and rollback. Reader attempts to query frozen and unapproved outputs, create in a candidate schema or update publication state were denied. dbt could read frozen data and was denied warehouse state writes and frozen-table deletes. Independent unpinned pointer lookups can see different epochs. Export uses a release pin and a read-only repeatable-read transaction. The retained genuine and synthetic NDJSON files contain 39 and 1,004 product rows respectively, with one consistent release ID and generation per file. [Phase 8 export contract](orchestration-handoff.md#phase-8-static-presentation-interface)

## Fingerprint repair and recreation

The successful run fingerprinted **129 relations**, all with row counts and SHA-256 values in `analytical-fingerprints.json`. The file hash `d206e7d465025a4ae9538aee84fdbd82c9d72acb6454e135e82ae0a3fcf9c77b` matches both preparation and recreation records. The scope follows the production state inventory and role grants.

| Category and role | Inventory | Genuine | Synthetic |
| --- | --- | ---: | ---: |
| Fixed metadata via `water_owner` | `analytics_ops.schema_migration`, `candidate`, `release`, `release_row`, `validated_row`, `publication`, `publication_receipt` in each database | 7 | 7 |
| Committed frozen inputs via `water_publish` | `context`, `series`, `observations`, `versions`, `receipts`, `checkpoints`, `attempts`, `absence`, `lineage` for every committed candidate, including abandoned and rejected candidates | 9 | 81 |
| Validated and published model tables via `water_publish` | The five required models in each validated or published candidate schema | 5 | 20 |
| Total | One genuine candidate and nine synthetic candidates overall | 21 | 108 |

In the fixed relation order above, row counts are **1, 1, 1, 39, 0, 1, 1** for genuine and **1, 9, 3, 2,026, 18, 1, 4** for synthetic. The 18 retained sealed rows belong to the generation-5 stale candidate. Its presence and five fingerprinted tables corroborate the privately validated lifecycle state. The published synthetic tables contain 18, 1,004 and 1,004 rows by release. Rejected candidate output tables were outside the comparison. Quality attestations and candidate outcomes are covered by the candidate relation digest and the retained dbt artifacts. The Phase 4 inventory separately covers the warehouse base tables.

The earlier role error concerned the trust boundary between the owner-managed metadata and the freezer-owned input schemas. The repair uses existing publisher grants and leaves the reader scope unchanged. The runner's only routing changes around this evidence write the analytical inventory directly to the mounted report directory and copy the warehouse scratch inventory only on the warehouse path. Source and retained role checks support the privilege distinction. No migration checksum or grant changed for the repair. The audit inspected the scripts and the successful migration reapplication. The persisted ledger is represented by a count and digest rather than a raw migration-row export.

The shell had to obtain two nonempty, distinct PostgreSQL container IDs around a successful `--force-recreate` in the same Compose project using the retained named `database` volume. The persistence worker recomputed the inventory and compared exact counts and digests across both databases before reporting pass, with zero missing or mismatched compared relations. The wrapper retained neither container ID, the recreation console log, nor a second fingerprint file. The run therefore supports actual recreation with the same volume and passing compare, with only the original inventory available for direct inspection. Cleanup logged removal of the project-named PostgreSQL container, database volume and internal network. The wrapper also queried label-filtered containers, workers, volumes and networks and required empty results for passing cleanup. Raw list outputs were not retained and Phase 5C did not independently inspect live Docker state. This tests persistence across container recreation. Independent backup restoration and machine disaster recovery remain unexecuted for this analytical gate.

## Bounded performance

| Measurement from the successful retry | Result |
| --- | --- |
| Workload | Eight genuine observations. 969 unique synthetic observations, including 960 benchmark keys. |
| Timed freezes | Genuine 0.090162 s, first synthetic 0.324094 s, stale 0.238239 s, benchmark 0.323527 s. |
| Benchmark dbt | Model invocation 1.476944 s and test invocation 1.657559 s. Across all invocations, model time totaled 13.187113 s (0.430425–2.034754 s) and test time 10.566050 s (1.268044–1.800548 s). Totals include deliberate faults and omit work outside the invocation artifacts. |
| Publication | 0.087610 s for the measured benchmark promotion call through simulated post-commit acknowledgment loss. Separate pre-commit, contention, receipt-replay and rollback timings were unavailable. |
| Consumer read and export | One pinned count query 0.000979 s. Synthetic export with parse/check/write 0.048631 s, 988,101 bytes. Genuine export 31,396 bytes with no separately retained duration. |
| Benchmark dbt relation sizes | `revision_events` 270,336 bytes and 16,384 bytes each for the other four by `pg_total_relation_size`, totaling 335,872 bytes. |
| Validation and persistence durations | Successful checks recorded. No dedicated validation, recreation or persistence compare duration retained. |
| Total | **127 seconds** including cleanup, from the wrapper's `elapsed.json`. |

The configured envelope was 0.75 CPU and 512 MiB for PostgreSQL, plus 1 CPU and 768 MiB for the analytical worker. The approximately 1 GiB additional storage provision and approximately 20-minute allowance were planning bounds. The gate did not sample peak CPU, memory or total disk usage. This bounded workload does not establish sustained throughput or availability. The earlier 153-second Linux run and supplemental native PostgreSQL experiments are recorded separately. The approximately 86,400-observation evaluation is deferred to Phase 7. [Earlier runs](analytics.md#first-linux-execution-and-fingerprint-repair)

## Acceptance and preservation

| Material requirements | Classification and evidence |
| --- | --- |
| Production analytical models, actual dbt execution, analytical metric correctness and mandatory quality tests | **Verified** for the declared bounded products and inputs. Reviewed model grains, actual inventories and metrics, raw-to-release samples and synthetic outcomes. |
| Frozen inputs, candidate lifecycle, candidate inventory and artifact verification | **Verified** from snapshot fingerprints and schema bindings, delayed builds, recorded rejections and artifact validation. The benchmark attestation and both export fingerprints were directly recomputed. |
| Atomic publication, ordering, durable operation receipts, contention and failure recovery | **Verified** for the controlled sequence, two pre-commit refusal cases and acknowledgment replay. |
| Pinned access, controlled rollback and database-role isolation | **Verified** from pinned byte comparisons, recorded release/epoch outcomes and explicit denial checks. |
| Genuine-source integration and synthetic verification | **Verified** using the archived one-hour pilot and isolated controlled workload. |
| Docker volume recreation, fingerprint match and project-scoped cleanup | **Verified** from the runner's asserted identity change, exact persistence comparison and removal and absence checks. Raw inventory limitations are recorded above. |
| Continuous or scheduled operation, sustained quota, larger-scale performance, lock rebuild, hosted CI and publication | **Unexecuted** in Phase 5. These are future-phase responsibilities outside Phase 5 acceptance. The public-use rights decision is conditional on asset-level review and owner authorization. |

Preservation checks matched the 34 readable research files to their recorded aggregate, all 272 Phase 2C files to their per-file inventory, all three Phase 3 archives to their recorded hashes and all nine accepted warehouse files to their prior aggregate. Six native and three earlier failed warehouse files are also present and were rehashed, for 18 warehouse files total. The earlier individual warehouse hashes were not separately available in the workspace. The protected research original remains under its existing access controls. No prior evidence was written.

The private `artifacts/analytics/phase-5c-evidence-sha256.json` creates a per-file baseline for all 920 retained analytics files across the five-file native run, seven-file native privilege repair, 453-file first Linux run and 455-file successful Linux run. Its file SHA-256 is `bdcf21aa9b08623d3250f180629cd8201c4b4148641f8daec2ce688d2c10e02c`. All four directories matched the new inventory on re-read. New baselines attest the bytes inspected at closeout. The historical evidence and this private inventory stay outside Git. [Regression commands and results](development.md) · [Phase 6 handoff](orchestration-handoff.md)
