# Durable USGS source acquisition

**Phase 3 accepted and closed.** The owner verified ten western Washington series in `20261203T104331Z-4b57f589f8f6` and completed the bounded acquisition pilot in `20261203T105152Z-98ffcaaa6c25`. Both pilot batches passed the offline evidence audit and are eligible inputs for Phase 4. The accepted [source contract](../research/source-feasibility/source-contract.md) and [feasibility assessment](../research/source-feasibility/source-acceptance.md) govern USGS OGC API v1. The application uses parameter `00060`, statistic `00011`, and `ft^3/s` for primary instantaneous discharge.

## Application interfaces

| Module | Responsibility |
| --- | --- |
| `water_reliability.config` and `config/pilot.toml` | Validate non-secret pilot selections, planning limits, timeout values and request policies. The active configuration is local and offline by default. |
| `water_reliability.planning.plan_batches` | Produce immutable `PlannedBatch` inputs from explicit UTC cutoffs, roster IDs and committed coverage checkpoints. |
| `water_reliability.transport` | Perform certificate-verified direct HTTPS reads, budget attempts and response bytes, and classify errors. Supports an injectable transport and quota ledger. |
| `water_reliability.acquisition.acquire_batch` | Acquire one series and window with an explicit client, page size and page ceiling. Returns the immutable terminal manifest path when that marker can be written. |
| `water_reliability.acquisition.replay_manifest` and `export_replay` | Verify a completed acquisition, normalize it offline and produce portable staging and rejection artifacts. |
| `water_reliability.raw_storage` | Own private storage paths, atomic create-only writes and checksummed JSON evidence. |
| `water_reliability.live_validation`, `water_reliability.cli`, and `scripts/acquisition.sh` | Bound the two acceptance experiments, expose offline commands and run Linux verification independently of the warehouse and scheduler. |

The implementation reuses the existing source types, UTC and decimal rules, `usgs-continuous-v1` business hash, continuation guard, batch manifest invariants and byte budget. The research programs and scratch compatibility utilities retain their separate semantics. Python's standard library supplies HTTP, JSON, hashing and filesystem operations. NDJSON carries exact decimal strings, record-level provenance and structured rejection fields with a small loader surface. Parquet would add a runtime dependency and separate precision/schema decisions for this bounded evidence.

## UTC planning and request controls

The source interval is closed. Local ownership is half-open `[start, end)`. A valid observation at the exact right boundary is counted separately and excluded from that batch's records. The planner uses explicit event times. Source modification timestamps are recorded for later reconciliation. They serve neither as an event-time checkpoint nor as withdrawal evidence.

- **Bootstrap.** Freeze the roster and explicit cutoff, then plan up to 90 days split at UTC midnight. Identical series and windows have identical logical batch IDs across planning modes.
- **Recurring and catch-up.** Take the committed contiguous coverage end for each series. Supply the intended hourly cutoff, subtract the configured three-hour overlap and advance at most seven days of new coverage per plan. Run later catch-up slices from newly committed coverage.
- **Recent and older reconciliation.** Recheck the configured number of completed recent UTC days and independently rotate one older UTC day per series through the remainder of the configured horizon. The rotation is deterministic by date and sorted roster.
- **Manual.** Supply both boundaries, restrict the request to historical time and at most the bootstrap span, and split it into day-or-smaller batches. The Phase 3 CLI emits plans for these modes. Live execution through the CLI is limited to the two acceptance experiments.

Observation GETs are explicit `f=json`, `limit`, `time_series_id` and `datetime` queries. Next URLs must use the same HTTPS endpoint, literal decoded request scope and one new opaque cursor. The client rejects redirects, duplicate or changed query parameters, unsafe destinations and repeated cursors. A response is accepted only after its media type, GeoJSON envelope, feature count, continuation and any advertised match count agree. A terminal page with no advertised match count establishes that the returned chain ended. Source snapshots and global completeness require independent evidence.

The client reserves an attempt before dispatch and counts response-body bytes from successful reads, errors and truncated bodies. It checks known content lengths before reading and caps each streaming read by the remaining page and execution budgets. The checked-in settings use five-second connection and 15-second read timeouts with a 25-second request deadline. Socket operations, DNS and TLS inherit the standard-library and platform timeout behavior. Deadline checks also bound retries, spacing and subsequent dispatch. One retry is allowed for timeout, connection failure, truncation, or HTTP 500, 502, 503 and 504, with at least a one-second wait and a longer valid `Retry-After` when feasible. HTTP 429 stops the execution and records the delay for operator review. Other client errors, TLS validation failures, invalid JSON, incompatibilities, rejected next links, exhausted budgets and local write failures stop the affected experiment. Response bodies outside safe retention limits can be omitted while the attempt metadata remains recorded.

The `RollingQuota.debit(monotonic_now)` interface is process-local. It caps dispatch at the provisional 40 attempts per rolling hour and 320 per rolling day. Separate processes and restarts need durable coordinated admission, debits and deferral. The standalone commands do not schedule requests. A free key can be provided privately at runtime via `USGS_API_KEY` for a direct invocation or a mode-0600/0400 `usgs-api-key` file at the private Linux evidence root for the wrapper. Credentials use only the `X-Api-Key` header. The client avoids logging arbitrary HTTP error text, URLs with cursors, or request headers. A detected key echo is charged to the byte budget and withheld from raw storage. Anonymous limits can stop either experiment. A 429 is a stop condition. Review the recorded `Retry-After` before a new attempt and consider owner registration of a free key if needed. [USGS credential and quota guidance](https://api.waterdata.usgs.gov/docs/ogcapi/keys/)

## Raw evidence, replay and staging

The live wrapper stores evidence under `${XDG_STATE_HOME:-$HOME/.local/state}/water-reliability` inside Ubuntu and bind-mounts it as `/state`. Live mode requires a private ext4, XFS or Btrfs root. Keep operational state on a Linux-backed filesystem. Native Windows checks exercise functional storage behavior and skip directory fsync.

```text
usgs/<execution>/<series>/<window>_<batch-prefix>/
  request-NNN.started.json
  request-NNN.result.json
  page-NNN-request-NNN-<sha256>.body
  complete.json or incomplete.json
  staging/{observations.ndjson,rejections.ndjson,processing.json}
runs/<execution>/
  roster-evidence.json or pilot-evidence.json
  monitoring-locations/ and time-series-metadata/   (roster only)
```

Each attempt directory is exclusive. The writer fsyncs the bytes in a temporary sibling, creates the final name with a hard link, and syncs the containing directory. An exact immutable object can be reused. Conflicting bytes raise an error. A new invocation uses a new execution ID. Completion is written last and requires an ordered, validated terminal chain. Failed and partially acquired bodies can remain available for diagnosis. A killed process may leave a request start and raw objects without either terminal marker. This does not confer coverage. The protocol establishes atomic filesystem behavior and requests durability from the Linux filesystem. Power-loss behavior of the complete WSL and host storage stack remains unverified.

The terminal manifest records the source and endpoint, approved selectors, explicit UTC window, execution and logical batch identities, version, started/completed times, per-page retrieval and source response times, file names, ordered ordinal, digest, size, feature count, request and retry counts and completion status. Request journals record sanitized result classes, byte counts and available rate-limit metadata. Raw source bodies may contain opaque cursors and remain private.

Replay reconstructs and validates scope from the completed manifest and the raw response chain. It checks exact content digests, byte and feature counts, ordered references and request journals, and uses original acquisition times. A syntactically valid terminal retrieval may still be ineligible for warehouse coverage. A normalized row preserves the logical tuple `(source_system, time_series_id, observation_time_utc)`, UUID, source clocks, exact measurement text and canonical decimal string, parameter, statistic, unit, quality text and present business fields. Zero, explicit null and missing values remain distinct. Refresh-only changes leave the business hash unchanged.

Within a batch, equivalent business records sharing the logical key collapse to one row and retain all page/feature references and UUIDs. The first position supplies the representative row. Conflicting content and UUID reuse across keys quarantine the affected groups. Missing/invalid identifiers, bad timestamps, unexpected series/parameter/unit or invalid measurements yield structured rejection codes and source references. Any quarantine blocks the batch's warehouse eligibility. The right endpoint is an ordinary scope boundary and is counted separately. Cross-batch deduplication and evidence conflicts remain warehouse responsibilities. `processing.json` is written last and records counts, stage-file sizes and SHA-256 digests, a deterministic processing ID, eligibility and the source manifest hash. Equivalent replay of the same bytes yields the same artifacts.

## Live acceptance procedure

The commands in this section record the Phase 3 experiments. For future acquisition, use the [Phase 7A plan](historical-acquisition.md), which requires shared PostgreSQL budget admission before live dispatch.

Run the Linux tests first. They reuse the accepted digest-pinned Python/Airflow image as a Python container and do not start Airflow, dbt or PostgreSQL. The test containers use `--network none`, read-only source mounts and scratch temporary storage. They rely on the existing image retained by Phase 2C. This workflow neither rebuilds the stack nor installs from the 62-wheel lock.

```powershell
wsl -d Ubuntu -- bash scripts/acquisition.sh test
```

**Step A — ten-series roster.** The shortlist uses published streamgage location IDs spanning southwestern coastal streams, the Chehalis and Hood Canal areas, central Puget Sound, the Stillaguamish, Skagit and Nooksack, including the Green River control. Query location and time-series metadata in two single-page CQL2 requests. Validate Washington stream geometry, one primary instantaneous point series per station, exact parameter/statistic/unit, historical period bounds, at least six distinct HUC8 units and ten distinct series. Record metadata `end` relative to the recent window as an advisory diagnostic. The observation queries decide recent availability. Then sample a recent two-hour UTC slice for each series and a two-hour slice beginning 90 days before the cutoff. By default the recent slice ends one hour behind the current UTC hour. Each sample needs three non-null, eligible readings and reports observed cadence. Gaps outside the sampled slices remain unmeasured. [Published western Washington streamgages](https://pubs.usgs.gov/sir/2005/5194/pdf/SIR20055194.4.pdf#page=83) · [Station index](https://pubs.usgs.gov/sir/2012/5078/pdf/sir20125078.pdf#page=15) · [USGS CQL2 guidance](https://api.waterdata.usgs.gov/docs/ogcapi/complex-queries/)

**First roster run.** The private archive `artifacts/acquisition/20261203T102830Z-8e49aec50fb6.tar.gz` contains two HTTP 200 responses totaling 27,564 bytes. Both pages were terminal and returned 10 features each. All 10 stations passed location checks and occupied 10 HUC8 units. All 10 series joined and matched the primary instantaneous discharge contract. The old gate required metadata `end` at or after 07:00 UTC on December 3, 2026. Nine series reported same-day ends between 05:45 and 06:45 UTC and passed the repaired historical eligibility gate in offline replay. The returned Deming series ended September 30, 2005, before the historical sample. The private archive regression reproduces these counts. The earlier feasibility run also documented metadata lag on the Green River control. [Source acceptance assessment](../research/source-feasibility/source-acceptance.md)

The original shortlist remains the roster-validation command's default. The approved retry explicitly selected Nooksack River at Ferndale (`USGS-12213100`) in place of Nooksack River at Deming (`USGS-12210500`), within the same HUC8. The selector evaluates the whole shortlist before dispatching observation probes. If fewer than ten pass metadata checks, it stops and reports why. The terminal report includes pagination status, counts at each stage, rejection reasons and geographic coverage. [USGS Nooksack basin streamgages](https://pubs.usgs.gov/sir/2019/5008/sir20195008.pdf#page=26)

**Budget:** 22 nominal attempts, 24 hard cap including retries, 4 MiB aggregate, 256 KiB per response and a 180-second dispatch budget. Metadata requests ask for at most 100 features and stop if nonterminal. Each observation slice permits one page of at most 100 features. Any incomplete scope stops the workflow and retains evidence up to that point. Review `roster-evidence.json` before accepting the IDs or running Step B.

```powershell
wsl -d Ubuntu -- bash scripts/acquisition.sh roster --live --nooksack-ferndale
```

**Step B — bounded historical pilot.** The reviewed roster evidence selects Green River near Auburn (`USGS-12113000`, the control) and Naselle River near Naselle (`USGS-12010000`, the lowest remaining location ID). The command reads the reviewed report and replays the selected stations' recent and historical sample manifests before dispatch. The fixed UTC window is `2026-11-15T00:00:00Z/2026-11-15T01:00:00Z`. If the observed 15-minute cadence holds on that date and aligns with the hour, expect five source features, three pages of size two (2+2+1), and four in-window records per series. Each series permits at most six pages. The combined limits remain **12 attempts** including retries, **1 MiB** aggregate, **128 KiB** per response, and a **120-second** dispatch budget with a stop on HTTP 429. Each series must have a completed eligible acquisition with a non-null observation. The report records whether pagination actually occurred. An empty, incomplete or rejected scope is evidence for review.

```powershell
wsl -d Ubuntu -- bash scripts/acquisition.sh pilot --live --roster runs/20261203T104331Z-4b57f589f8f6/roster-evidence.json
```

The same wrapper can export one run into ignored `artifacts/acquisition/` for local audit. It includes that run's metadata, reports, raw bodies, journals and staging outputs. Replace `PILOT-RUN-ID` with the pilot's printed run identifier and keep the archive owner-controlled.

```powershell
wsl -d Ubuntu -- bash scripts/acquisition.sh export PILOT-RUN-ID
```

For an offline inspection or planning session from the repository root with the package importable:

```powershell
& .\.conda\python.exe -B -m water_reliability.cli validate-config
& .\.conda\python.exe -B -m water_reliability.cli plan bootstrap --as-of 2026-12-03T00:00:00Z --roster <reviewed-roster-evidence.json>
& .\.conda\python.exe -B -m water_reliability.cli inspect <manifest.json>
& .\.conda\python.exe -B -m water_reliability.cli replay <complete.json> --output <private-staging-directory>
```

## Accepted ten-series roster

The successful private archive `artifacts/acquisition/20261203T104331Z-4b57f589f8f6.tar.gz` has SHA-256 `62958f79a93241016803338cbe52c98457fe0da9a5dbab8e0234d1b44d32c8dd`. The terminal `roster-evidence.json` SHA-256 is `ca0f7f96c7cc742b92c918c547c71e601f086db77e3fbd210e9dabbae625acce`. The location and series metadata response digests are `a1451bed9e36ff7ef76971a33fe641d376bfeef67e828be363a3a9dbe97ca8db` and `0ef87a23fd60112542949fc814683c7156bda7c6f45ce9c1fa678fc8540282c5`, respectively.

The 22 start/result pairs all reconciled to HTTP 200 bodies with matching sizes and SHA-256. The two metadata pages each returned ten unique joined features. The 20 observation probes each had one terminal page with nine raw features, eight accepted and one at the excluded right boundary. All 20 replays reproduced the archived staging files byte-for-byte. There were zero retries, candidate rejections, quarantined rows, or duplicate keys or UUIDs among the 160 accepted observations. The report recorded 21.184 seconds elapsed, 145,612 bytes total, and a largest response of 18,504 bytes. Retained files contained no credential tokens or credential-bearing parameters. The journals recorded no rate-limit or retry-after header values.

All rows use parameter `00060`, statistic `00011`, and `ft^3/s`. The recent probe was **2026-12-03 07:00–09:00 UTC** and the historical probe was **2026-09-04 09:00–11:00 UTC**. Every station yielded **8 recent and 8 historical observations** at **15-minute** intervals, all provisional. The table rounds coordinates to six decimals. Metadata end times are on **2026-12-03 UTC**.

| Monitoring location | Station | Time-series ID | HUC8 | Latitude, longitude | Metadata begin UTC | Metadata end UTC | Selection rationale |
| --- | --- | --- | --- | --- | --- | --- | --- |
| USGS-12113000 | Green River near Auburn | `45679625c808404186ccc40c5272725b` | 17110013 | 47.312323, −122.204008 | 1987-10-01 07:15 | 05:45 | Green River control and central Puget Sound coverage |
| USGS-12010000 | Naselle River near Naselle | `cb4b2f6c17dd434c8f88b0cf7e998e77` | 17100106 | 46.373994, −123.743482 | 1987-10-01 08:00 | 06:30 | Southwestern coastal basin |
| USGS-12027500 | Chehalis River near Grand Mound | `166cb6575b73476fbd9cf030afb65865` | 17100103 | 46.775934, −123.035692 | 1987-10-01 08:00 | 06:00 | Chehalis mainstem coverage |
| USGS-12035000 | Satsop River near Satsop | `12c7f2127950444fa8c1d0b509426564` | 17100104 | 47.000651, −123.494884 | 1987-10-01 08:00 | 06:15 | Separate southwestern subbasin |
| USGS-12061500 | Skokomish River near Potlatch | `b56856d31f7d4aa9a7d1de80ef163be9` | 17110017 | 47.309815, −123.177099 | 1989-10-01 07:15 | 06:30 | Hood Canal drainage |
| USGS-12101500 | Puyallup River at Puyallup | `f61b9e73db514d56aa4242b19ed29424` | 17110014 | 47.208434, −122.327065 | 1988-01-16 08:15 | 06:45 | Lower Puyallup coverage |
| USGS-12119000 | Cedar River at Renton | `4a31c21acbd04ab18f81fc00fa61cea1` | 17110012 | 47.482600, −122.203455 | 1986-12-01 08:15 | 06:15 | Cedar River and Lake Washington drainage |
| USGS-12167000 | North Fork Stillaguamish River near Arlington | `d8aeb083a78448df94a397cb4b387cd8` | 17110008 | 48.261464, −122.047617 | 1989-10-01 08:00 | 06:15 | Stillaguamish basin coverage |
| USGS-12200500 | Skagit River near Mount Vernon | `9f2fb2ec2de44399a2312b103e8f204b` | 17110007 | 48.444828, −122.335437 | 1988-10-01 07:00 | 06:30 | Lower Skagit coverage |
| USGS-12213100 | Nooksack River at Ferndale | `40e8147ea7834c4fbe67005ba7024d6d` | 17110004 | 48.844792, −122.589314 | 1989-10-01 08:00 | 06:30 | Replaces Deming in the same Nooksack HUC8 |

The ten stations occupy ten distinct HUC8 units. The metadata end times preceded the last accepted recent reading by **120–180 minutes**, including 180 minutes at Green River. The probes showed no gaps or cadence variation within the sampled windows. They support two-hour availability and cadence at each site. Continuous 90-day coverage and sustained source quota remain unverified.

## Accepted two-series pilot

The private export `artifacts/acquisition/20261203T105152Z-98ffcaaa6c25.tar.gz` contains 27 regular files. Its SHA-256 is `d07722677d40a5cadca7901d0bc0de1fa66d50a74f4a10799352908984865829`. Its `pilot-evidence.json` SHA-256 is `11b76c551f91140e98c92e8cc35f8fc8ae23859c27311c86dcdec1e4bc34a82f`. The report's roster digest matches the accepted roster report above. The pilot entry point replays both selected stations' recent and historical roster samples before dispatch. The closeout rechecked those links and replayed all 20 roster observation manifests.

| Station | Requests | Features per page | Accepted | Right boundary retained in raw | Duplicate keys / UUIDs | Quarantine |
| --- | --- | --- | --- | --- | --- | --- |
| Green River near Auburn | 1–3 | 2, 2, 1 | 4 | 1 | 0 / 0 | 0 |
| Naselle River near Naselle | 4–6 | 2, 2, 1 | 4 | 1 | 0 / 0 | 0 |

For each series the initial request specified `f=json`, `limit=2`, the exact roster `time_series_id` and the closed source interval `2026-11-15T00:00:00Z/2026-11-15T01:00:00Z`. The returned location, parameter, statistic and unit matched the roster on all ten features. Pages 1 and 2 supplied distinct opaque next cursors with the same HTTPS endpoint and selectors. Page 3 contained one feature and no next link. Every page's `numberReturned` matched its feature count. The source omitted `numberMatched`. Self links omit the continuation cursor and journals omit outbound URLs, so the audit establishes the complete chain under the application protocol from retained next links, request order and page contents. Exact outbound cursor values have no independent wire log. Completion applies to this traversal of each bounded query. A source-wide count and snapshot isolation are unverified.

All six start/result pairs reconciled to HTTP 200 bodies with matching manifest and journal lengths and SHA-256. Each series received 2,749, 2,749 and 1,895 bytes, totaling 7,393 bytes. Combined usage was **6 of 12 attempts, 14,786 of 1,048,576 bytes, and zero retries**. The largest response was **2,749 of 131,072 bytes**. The report recorded **5.182 s elapsed** under a **120 s dispatch budget**. Green River and Naselle batch elapsed times were **2.155 s** and **2.971 s**. The first and final request start journals span **5.001794 s** (10:51:52.724732 to 10:51:57.726526 UTC). The last receipt at 10:51:57.858878 UTC extends the span to **5.134146 s**. The journal start-to-receipt values were 0.350718, 0.149342, 0.147414, 0.148849, 0.122129 and 0.132352 s. These use recorded UTC receipt and start times. Exact dispatch and wire latency were not separately instrumented. No 429, retry-after, or rate-limit value was recorded during the pilot. Controlled tests verify immediate stop on 429.

At 00:00, 00:15, 00:30 and 00:45 UTC, Green River returned exact source strings `650`, `650`, `650`, `650` and Naselle returned `298`, `301`, `301`, `298`. The 01:00 UTC features (`656` and `298`) remain in raw page 3. All ten were provisional with explicit null qualifier and method category. All measurements were present and nonzero. The closeout independently matched the eight staged rows to the original measurements, canonical decimals, UUIDs, key times, normalized and original source modification times, present business fields and page/feature provenance. It recomputed all eight `usgs-continuous-v1` business hashes.

Both manifests replayed offline with the original page order, body checksums and journal references. All six output files matched the originals byte-for-byte, including both empty rejection files and both `processing.json` markers. The observations SHA-256 values are `363c82279cd5e4721e101370919df57f28fde451c9c56c7c7632449ce7463dc0` (Green River, 4,572 bytes) and `747d2727b0b94d262bf3f56c4bf7e54e2f5ff361b36892bdbaaa2a8136316885` (Naselle, 4,576 bytes). Both empty rejection files have SHA-256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`. Same-manifest replay retains original acquisition clocks and writes no new processing wall clock. A new acquisition can have different clocks, execution and processing identities, and file digests for equal business content.

## Closeout assessment

| Requirement | Status | Evidence |
| --- | --- | --- |
| Deterministic planning, UTC half-open windows, bootstrap, overlap, recent and older reconciliation, bounded catch-up | Verified | Synthetic planner tests cover leap day, stable scope identity, catch-up, overlap, older rotation and manual bounds. The live pilot verified endpoint exclusion. |
| HTTP controls, retries and byte accounting | Verified | Live journal accounting and policy limits above. Synthetic tests verify transient retries, partial bytes, timeout/budget behavior, redirect refusal and 429 stop. |
| Safe pagination, immutable raw writes, partial retention and terminal manifests | Verified | Two live terminal chains and matching original bodies. Synthetic tests verify unsafe links, cycles, conflicting files, corruption, limits and partial coverage handling. |
| Exact normalization, duplicate and conflict handling, quarantine and replay | Verified | Independent live record comparison and byte-for-byte replay. Synthetic tests exercise missing/null/zero distinctions, duplicates, UUID collisions and invalid records. |
| Credential protection | Verified for the anonymous pilot and controlled tests | Private export contains scoped data and ordinary tar owner metadata. Inspection found no credential-bearing parameters, secrets, environment dump or absolute machine paths. The keyed live path is unexecuted. |
| Windows and Linux | Verified | Windows Python 3.12.16 ran 51 full offline, 50 CI-mode, 21 acquisition-only and 9 compatibility unit tests, each with zero failures and zero skips. CI mode excludes one retained-research test by design. Dependency integrity, Ruff lint and formatting, Python compilation, Bash syntax and Git whitespace checks passed. Owner Linux reported 59 passed, one private archive test skipped and zero failures. This documentation-only closeout used the owner Linux results. |
| Ten-series roster and actual multi-page acquisition | Verified | Accepted archived roster and audited six-response pilot. |
| Warehouse integration interface | Verified | Both complete batches replayed as eligible in Phase 3 and later passed the Phase 4 Linux validation load. Persistent operational coverage is still pending. |
| Sustained use and full history | Conditional | Scheduling and larger historical runs depend on approved follow-on work and sustained quota evidence. The current attempt ledger is process-local. |

The 34 readable authoritative research files matched the recorded aggregate fingerprint. All 272 Phase 2C evidence files matched their per-file inventory. The protected Phase 1A originals were left in place under their existing ACL. All three acquisition archives were preserved. The first roster archive SHA-256 is `0b42f070a858a40aa6740aa0e363b728167ff51b93fe8c5d98b9f5ae899ec1f8`. The archive hashes and pilot report hash first recorded here serve as local baselines. Raw bodies and opaque cursors stay private.

## Phase 4 handoff

Both retained pilot batches passed the [PostgreSQL loader contract](warehouse-handoff.md) in the Phase 4 Linux gate. The disposable database recorded two historical scopes and no recurring checkpoint movement. Persistent warehouse coverage remains future operational work. Phase 6 owns scheduled acquisition, the production-shaped historical bootstrap and durable quota coordination with Phase 4's admission interface. The owner has yet to obtain a registered free USGS API key. Sampled provisional observations may change. Phase 7 owns throughput and uptime measurements and authorized hosted GitHub Actions verification. An independent rebuild from the Phase 2C dependency lock remains unexecuted and belongs to future runtime reproducibility verification. [Warehouse evidence](warehouse-verification.md)
