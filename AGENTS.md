# Repository Guidelines

## Project Purpose and Status

The Environmental Data Engineering & Reliability Platform is the third project in a professional portfolio for Canadian data engineering, analytics engineering, data analytics, business intelligence, and data science internships and co-ops. Its objective is to repeatedly deliver correct, timely, trustworthy analytical data through source changes, reruns, and operational failures. Demonstrate routine operation and recovery with reproducible evidence. Prioritize architectural coherence, correctness, reliability, reproducibility, maintainability, and security.

USGS water data and the hybrid Google Cloud architecture are accepted for implementation planning. See the source acceptance and architecture documents under `research/`. Cloud compatibility, sustained source quota and operating costs require deployment verification.

## Phase Scope and Authorization

- Work within this project directory. Leave neighboring projects and their research artifacts untouched. Follow the current phase's scope and acceptance criteria, then stop until the owner explicitly scopes the next phase.
- Document the rationale, alternatives, implications, and risks before making a major architectural change. Justify each technology or dependency by its contribution to the system. Resume keywords alone are insufficient.
- Obtain explicit owner authorization before creating cloud resources, incurring charges, or pushing or publishing repository contents.
- Keep documentation aligned with implementation. Identify what is proposed, implemented, and verified.

## Source Contracts and Provenance

Before substantial source-specific implementation, establish and document:

- The authoritative source location, license, and publication or redistribution restrictions. Verify redistribution rights independently of public accessibility.
- Source identifiers, observation grain, schema, data contracts, publication cadence, and historical availability.
- Pagination, rate limits, update and revision behavior, deletion semantics, missing-data conventions, and what the source exposes for incremental acquisition.

Preserve provenance and acquisition metadata, including appropriate checksums or source version identifiers. Keep source records traceable through transformations. Document changes to records and the disposition of invalid values. Preserve missing observations as missing and prohibit fabricated source observations.

## Temporal Correctness

- Define event time, observation time, source update time, source publication time, ingestion time, processing time, and downstream publication time separately. Record which timestamps the source supplies and which the system records.
- Document time zones, window boundaries and their inclusivity, and how validity and freshness are measured. Preserve the distinction between missing values and valid zeros.
- Use a timestamp watermark for historical revisions only when the source contract establishes that it exposes those revisions. Document how older changes are detected or reconciled.

## Incremental Processing and State

- Design acquisition and transformation around the source contract. Where applicable, use stable business keys and durable ingestion state. Handle new, updated, duplicate, revised, and late-arriving records. Make reruns safe.
- Use transactional writes, deterministic merges, or partition replacement as appropriate. Define execution and commit boundaries, concurrency behavior, and checkpoint ownership. Advance checkpoints only after the work they represent is durably committed. Keep partial work from corrupting valid downstream data.
- Retain enough raw data and metadata, subject to source restrictions, to replay and recover. Describe delivery guarantees accurately. At-least-once execution with idempotent writes should be reported as such. Claim exactly-once processing only with supporting implementation and evidence.

## Warehouse and Transformation Design

- Document table grain, natural and surrogate keys where appropriate, relationships and cardinality, fact and dimension semantics, incremental transformations, and historical change handling.
- Define analytical marts, metrics, and source-to-output lineage. Validate key uniqueness, referential integrity, join cardinality, and relevant business rules. Add warehouse layers or abstractions only when they serve a clear purpose.

## Orchestration and Operational Reliability

- Where applicable, implement and verify workflow dependencies, schedules, parameterized execution windows, retries, timeouts, failure detection, backfill, and recovery.
- Track freshness, execution logs, and operational metadata. Define success criteria separately for workflow tasks and end-to-end data publication.
- Define the conditions for safe downstream publication. Protect the last valid analytical outputs when upstream ingestion, transformation, or validation fails.

## Testing and Engineering Verification

- Add tests for changed behavior. Use small, clearly named synthetic fixtures where appropriate and keep them alongside the tests that use them. Keep tests deterministic where feasible.
- Cover relevant input cases such as empty batches, missing fields, invalid types, duplicates, overlapping retrieval windows, late arrivals, historical revisions, and compatible and incompatible schema changes.
- Verify relevant failure and recovery cases such as partial downloads, interrupted writes, failed transformations, retries, repeated ingestion, failed checkpoint transitions, backfill correctness, and freshness violations. Assert actual records, checkpoint state, and publication outcomes after failure and recovery.
- Compare incremental results with a trusted full rebuild when the architecture supports it. Measure system behavior with observable outcomes and identify synthetic failures as controlled tests. Report benchmark results, test counts, performance improvements, reliability statistics, and deployment achievements only as supported by recorded evidence.

## Cloud Infrastructure and Security

- Apply least privilege. Use environment variables or managed secret mechanisms as appropriate. Never commit API credentials, access tokens, passwords, private keys, cloud service-account credentials, sensitive environment files, or restricted source data.
- Document infrastructure prerequisites, configuration, deployment boundaries, estimated operating costs, and cleanup procedures. Treat budget alerts as notifications. Enforce any authorized spending limit through applicable controls and operating procedures.
- Label execution accurately as local, simulated, temporary cloud execution, or continuously deployed. Obtain explicit owner authorization before provisioning, including any paid infrastructure.

## Reproducible Development and Review

- Use explicit dependency management and appropriate version constraints. Keep configuration separate from implementation where practical. Avoid unnecessary dependencies and generated artifacts.
- Document actual module paths and setup, lint, test, and execution commands as they are established. Use the README and CI configuration as references. Run relevant checks from the repository root when applicable.
- Group related changes by pipeline, quality check, or reliability component. Follow nearby formatting and use the configured formatter and linter. Use names that convey purpose, identifiers, units, and time zones, such as `customer_id`, `event_time_utc`, and `max_lag_minutes`.
- Once Git is initialized, use clear, imperative commit subjects. In pull requests, describe the change, affected datasets or jobs, and verification results. Link the related issue when available. Document required migrations, backfills, and configuration changes.


## Local Python Foundation

- The application package is `src/water_reliability/`. Use Python 3.12 with the project-local environment and pinned development tools described in `README.md`. Keep machine-local settings separate from `config/pilot.toml`.
- Run `python -B scripts/check_offline.py` from the repository root for application and research tests. Use `--ci` in a clean Git checkout without the retained request logs. Run `python -m ruff check src tests scripts` and `python -m ruff format --check src tests scripts` after installing the pinned tools.
- Keep the original feasibility utilities and evidence reproducible. Keep raw responses, local logs and external runs outside the Git index. Document any distinction between checks executed on the available interpreter and checks executed on the supported target.
- Follow `docs/cloud-compatibility.md` only under separate owner authorization for cloud access, resource creation and spend. The local test suite requires no cloud account or live source access.

## Evidence and Assignment Reporting

At the end of each assignment, report:

1. Work completed.
2. Important decisions and their rationale.
3. Files created or modified.
4. Commands actually executed.
5. Verification performed.
6. Actual test and execution results.
7. Known limitations and unresolved issues.
8. Deviations from the approved scope.
9. Decisions requiring owner approval.
10. The recommended next step.

Distinguish directly inspected evidence, executed results, external documentation, assumptions, proposed functionality, and unverified claims. Report an unexecuted command or test as unexecuted.

## Publication and Professional Presentation

- Keep complete local engineering materials separate from approved public artifacts where necessary. Check source redistribution rights before preparing public data artifacts.
- Describe actual system behavior. Label live data, archived observations, controlled demonstrations, and synthetic fixtures accurately.
- Reserve claims such as enterprise-grade, production-proven, continuously operational, and commercially deployed for cases with sufficient evidence.
