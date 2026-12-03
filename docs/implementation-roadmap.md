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
| **2A · Offline foundation** | Complete on Windows, with Phase 2A evidence in [Development](development.md). Hosted Actions and Linux checks are pending. |
| **2B · Local architecture revision** | Proposed local stack, licensing and operating boundaries, [local setup checklist](local-infrastructure.md) and [synthetic gate](local-compatibility.md). Stop after documentation. |
| **2C · Runtime preflight and synthetic compatibility** | Owner authorizes and performs the setup checklist. Then separately scope the minimal scratch Compose/SQL/dbt/Airflow harness and run it with tiny controlled fixtures. Record install versions, dependency resolution, exactness, rollback, admission, restart and cleanup. This is the next assignment. |
| **3 · Roster and durable raw acquisition** | Validate the ten primary series progressively from the known control. Verify identities, sample cadence and response sizing in scoped live windows only with owner approval. Add replay, terminal and partial manifests, checksum verification and a bounded request/quota ledger. Register any key privately and only when scoped. |
| **4 · PostgreSQL warehouse and reconciliation** | Migrations, exact typed staging, constraints, metadata and revision history, durable apply receipts and coverage state. Test partial failure and concurrent admission, late arrivals, overlap, corroborated withdrawals and rebuild parity. |
| **5 · dbt marts and publication** | Verify product grains and definitions, build private candidates, test atomic promotion, failure isolation and pinned-reader rollback. |
| **6 · Compose runs, orchestration and recovery** | Implement persistent scheduling and logs, operational views, manual recovery and backup/restore. Run synthetic reboot and catch-up cases. After live approval and quota evidence, ramp from small slices to the bounded 90-day bootstrap and ten-series recurring pilot. |
| **7 · Operational verification** | Measure source quota, freshness, headroom and retention, compare incremental outcomes with a trusted rebuild, and record paused and missed slots. Run Linux and hosted CI when permitted and label controlled faults separately. |
| **8 · Public presentation** | Review rights and sensitive content. Obtain explicit remote/push/publication authorization. Publish a small static Pages case study with prior approved snapshots and reproducible synthetic evidence. Keep a portable offline copy and document recovery or shutdown. |

## Portfolio positioning

Use **Environmental Data Engineering & Reliability Platform** with the subtitle **An Automated Incremental Data Platform for Water Monitoring and Analytical Reliability**. The preceding statistical and machine-learning projects demonstrate analytical methods and modelling. This project can demonstrate trustworthy data delivery under source change and failures.

After implementation and verification, foreground PostgreSQL schema and transaction design, COPY/upserts, revision traceability, idempotency and advisory locking. Show Airflow scheduling/backfill and job recovery, Compose service boundaries and volume recovery, dbt modelling/testing/lineage, and safe release promotion. Support descriptions with executed evidence. The revised scope removes hands-on managed services, IAM federation, Terraform-based cloud provisioning, warehouse scan billing and regional managed deployment. Availability depends on the owner's host and network. The static case study remains independently viewable on qualifying free hosting.
