# Implementation roadmap and architecture deviation

**Phase 2B owner decision, 2026-12-03.** The zero-cost local architecture supersedes the Phase 1B GCP recommendation, operating cost model (including the CSV), and cloud compatibility plan. Prior cloud and spending approvals are superseded. The Phase 1B files in `research/architecture/`, scratch BigQuery SQL and Phase 1A source evidence remain historical and byte-preserved. Phase 2A remains the offline baseline at `fdf495b`, including the historical cloud config validation surface; migrate that surface with the first local runtime code.

| Earlier decision | Phase 2B decision and implication |
| --- | --- |
| GCS generation control and object lifecycle | Create-only filesystem writes, checksums, manifests and named raw volume. PostgreSQL admission and durable receipt tables provide concurrency and recovery. Backup, retention and disk monitoring move to the operator. |
| BigQuery and its dbt adapter | PostgreSQL constraints, COPY and transactionally tested upserts/revision history. dbt-postgres plus isolated candidates and atomic release metadata. Benchmarks and query plans replace billed-byte optimization. |
| Cloud Run Jobs, Workflows and Scheduler | Airflow LocalExecutor on Docker Compose. One host controls uptime, recovery, image builds and storage. Durable backlog planning covers bounded recovery windows. |
| Cloud IAM, Secret Manager, Terraform, Artifact Registry and cloud logging | Local role grants, file-based secrets, Compose, pinned local images, logs and SQL operational records. Hosted CI remains bounded. Public exposure is a reviewed static site only. |

The project retains the accepted USGS source, temporal and provenance rules, logical grains, tests, quality-gated publication, rollback and reproducibility goals. The local stack avoids required fees and exercises relational constraints, concurrency control and local operations. It transfers runtime availability, backups and patching to the owner.

## Gates

| Stage | Deliverable and gate |
| --- | --- |
| **2A · Offline foundation** | Complete on Windows, with the portable Linux suite subsequently verified in Phase 2C. Hosted Actions is pending. [Development](development.md) |
| **2B · Local architecture revision** | Proposed local stack, licensing and operating boundaries, [local setup checklist](local-infrastructure.md) and [synthetic gate](local-compatibility.md). Stop after documentation. |
| **2C · Runtime preflight and synthetic compatibility** | Accepted. Run `water-compat-20261203t093146z-8322c1f1` verified all nine stages and label-scoped cleanup after the pinned parser-wheel repair. [Compatibility evidence](local-compatibility.md) |
| **3 · Roster and durable raw acquisition** | Accepted and closed. The roster verified ten primary discharge series. The Green River and Naselle pilot passed live pagination, boundary and byte-for-byte replay checks. The warehouse gate loaded both retained pilot batches. [Phase 3 evidence](source-acquisition.md) |
| **4 · PostgreSQL warehouse and reconciliation** | Accepted and closed. The pinned PostgreSQL 17.12 Linux gate verified the genuine pilot and isolated synthetic scenarios for typed loads, histories, receipts, recovery, coverage, withdrawals, persistence and cleanup. [Warehouse evidence](warehouse-verification.md) |
| **5 · dbt marts and publication** | Accepted and closed. The pinned Linux retry verified five products, atomic release publication, pinned reads, controlled rollback and 129 matching relation fingerprints after recreation. [Phase 5C evidence](analytics-verification.md) |
| **6 · Compose runs, orchestration and recovery** | Accepted and closed. All ten scheduler cases, quota and focused PostgreSQL recreation passed. The full runner exited 124 during evidence export. The repair has Docker-stub coverage and awaits owner-runtime validation. [Phase 6 evidence](orchestration.md) |
| **7 · Operational verification** | Accepted and closed. The genuine 90-day bootstrap and one-hour refresh yielded 86,367 observations and 910 committed receipts. Ten offline replays preserved committed data, two quality-gated releases remained independently readable and a disposable restore matched the source logical audits. The engineering evaluation separates live evidence from controlled revision and failure cases. Continuous operation and hosted verification remain unverified. [Engineering evaluation](engineering-evaluation.md) |
| **8 · Public presentation** | Ready for owner scoping. Review rights and sensitive content. Obtain explicit remote, push and publication authorization. Prepare a small static case study using approved material and reproducible synthetic evidence. Keep a portable offline copy. [Verified export interface](orchestration-handoff.md#phase-8-static-presentation-interface) |

## Portfolio positioning

Use **Environmental Data Engineering & Reliability Platform** with the subtitle **An Automated Incremental Data Platform for Water Monitoring and Analytical Reliability**. The preceding statistical and machine-learning projects demonstrate analytical methods and modelling. This project can demonstrate trustworthy data delivery under source change and failures.

After implementation and verification, foreground PostgreSQL schema and transaction design, COPY/upserts, revision traceability, idempotency and advisory locking. Show Airflow scheduling/backfill and job recovery, Compose service boundaries and volume recovery, dbt modelling/testing/lineage, and safe release promotion. Support descriptions with executed evidence. The revised scope removes hands-on managed services, IAM federation, Terraform-based cloud provisioning, warehouse scan billing and regional managed deployment. Availability depends on the owner's host and network. The static case study remains independently viewable on qualifying free hosting.
