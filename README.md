# Environmental Data Engineering & Reliability Platform

*An Automated Incremental Data Platform for Water Monitoring and Analytical Reliability*

USGS updates river observations as measurements arrive, source systems refresh records and historical data changes. This project asks how an automated platform can deliver accurate, current and trustworthy analytical data through revisions, repeated runs and operational failures.

**Phase 6 accepted and closed.** The owner runs verified LocalExecutor workflows, durable request budgets, recovery and PostgreSQL persistence. The full gate timed out during evidence export after verification completed. Phase 7A prepares [bounded historical acquisition](docs/historical-acquisition.md) for separate live authorization. [Acquisition audit](docs/source-acquisition.md) · [Warehouse verification](docs/warehouse-verification.md) · [Analytical verification](docs/analytics-verification.md) · [Orchestration and owner verification](docs/orchestration.md)

## Pilot and architecture

The planned pilot covers ten primary instantaneous discharge series in western Washington through USGS Water Data OGC API v1. It uses a 90-day historical bootstrap, hourly polling with a three-hour overlap, daily recent-history reconciliation and a rotating older-day recheck. Sustained scheduling requires an owner-managed USGS key and verified quota. The configured roster is pinned to the [audited live evidence](docs/source-acquisition.md#accepted-ten-series-roster).

The pilot design uses Python 3.12, immutable local filesystem storage, PostgreSQL, dbt Core with dbt-postgres, and Airflow LocalExecutor on Docker Compose. The bounded Linux gates exercised reconciliation and atomic analytical publication using archived source observations and separate synthetic cases. Continuous 90-day coverage and production Airflow scheduling remain planned. The host must be available for scheduled ingestion. GitHub Actions is planned for repository verification, and an owner-approved static GitHub Pages case study would stay accessible while the host is offline. [Architecture](docs/local-architecture.md) · [Runtime and licensing](docs/local-infrastructure.md)

## Local development

Use native PowerShell from the repository root. The existing Windows setup uses Anaconda Python 3.12.16 in `.conda`. Run the two installation commands only when preparing that environment. For a fresh setup, use a Python 3.12 standard virtual environment and substitute its interpreter in the commands below.

```powershell
& .\.conda\python.exe -m pip install -r requirements-dev.txt
& .\.conda\python.exe -m pip install --no-build-isolation --no-deps -e .
& .\.conda\python.exe -VV
& .\.conda\python.exe -m pip check
& .\.conda\python.exe -B scripts/check_offline.py
& .\.conda\python.exe -B scripts/check_offline.py --ci
& .\.conda\python.exe -m ruff check src tests scripts
& .\.conda\python.exe -m ruff format --check src tests scripts
```

Phase 5C verification on Windows passed 78 full-suite tests and 77 local CI-mode tests, plus dependency integrity, Ruff lint and formatting. The full suite includes an integrity check that requires two locally retained Phase 1A request logs. Use `--ci` in a clean checkout to run the application suite and portable research tests. The validation harness under `research/` is historical. [Development and evidence guide](docs/development.md)

Run the synthetic compatibility harness from PowerShell with Docker Desktop running. It uses Ubuntu WSL2 and retains local evidence under ignored `artifacts/local-compatibility/`.

```powershell
wsl -d Ubuntu -- python3 compatibility/local/run_gate.py
```

For the acquisition-only Linux checks, use `wsl -d Ubuntu -- bash scripts/acquisition.sh test`. The documented roster and pilot commands require explicit live approval. [Acquisition commands](docs/source-acquisition.md#live-acceptance-procedure)

## Repository map

| Path | Contents |
|---|---|
| `src/water_reliability/` | Configuration, planning, bounded transport, raw manifests, normalization, replay, acquisition CLI and PostgreSQL load/reconciliation |
| `config/pilot.toml` | Non-secret pilot defaults for offline development |
| `tests/`, `scripts/check_offline.py` | Synthetic fixtures, unit tests and the offline test runner |
| `research/` | Source validation utilities and offline regressions, with research reports and evidence retained locally |
| `compatibility/local/` | Synthetic Compose, PostgreSQL, dbt and Airflow harness and Linux dependency lock |
| `warehouse/migrations/`, `warehouse/local/` | PostgreSQL migrations, restricted roles and isolated PostgreSQL configuration |
| `analytics/dbt/`, `analytics/migrations/` | dbt product models and tests, and PostgreSQL analytical release metadata and reader interfaces |
| `orchestration/`, `scripts/orchestration.sh` | Local Airflow deployment, DAG, coordination migration and isolated verification |
| `src/water_reliability/orchestration/` | Workflow intents, request ledger, bounded catch-up and health CLI |
| `src/water_reliability/analytics/` | Frozen candidate inputs, dbt execution evidence, quality validation, promotion, rollback and pinned export |
| `warehouse/compatibility/`, `docs/` | Historical BigQuery scratch SQL and engineering documentation |
| `.github/workflows/offline.yml` | Prepared Python 3.12 checks for Windows and Linux |

The bounded warehouse and analytical gates use disposable validation databases, retained Phase 2C images and Phase 3 archives. [Warehouse gate](docs/warehouse.md#owner-verification-gate) · [Analytical gate](docs/analytics.md#owner-integration-gate) · [Roadmap](docs/implementation-roadmap.md)
