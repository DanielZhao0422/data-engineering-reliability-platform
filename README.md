# Environmental Data Engineering & Reliability Platform

*An Automated Incremental Data Platform for Water Monitoring and Analytical Reliability*

During my software development internship at Terrasoft, I encountered data reliability challenges and gained exposure to work involving water-level monitoring. That experience motivated this independent project, which uses public USGS river discharge measurements to investigate how external data can remain trustworthy for reporting and decisions through missing readings, corrections, repeated runs and operational failures.

The local portfolio case study and reliability lab explain the engineering decisions and let readers inspect the verified refresh, historical data gaps and controlled failure scenarios. [Preview and evidence guide](portfolio/README.md)

**Phase 7 engineering is accepted and closed.** The local evaluation committed 86,367 genuine USGS observations across ten series, 900 historical receipts and ten incremental receipts. The original 90-day window had 100% acquisition-window coverage and 99.9155% numeric completeness. The one-hour refresh added all 40 expected observations. Ten offline replays added zero observations and zero requests. Both analytical releases remained readable, and an independent backup restoration matched the retained logical audits. [Engineering evaluation](docs/engineering-evaluation.md)

## Pilot and architecture

The pilot covers ten primary instantaneous discharge series in western Washington through USGS Water Data OGC API v1. The live evaluation used a fixed 90-day bootstrap and a bounded one-hour refresh. Hourly polling with overlap and rotating historical rechecks remain a scheduling design. Sustained scheduling and quota characterization remain unverified. [Accepted roster](docs/source-acquisition.md#accepted-ten-series-roster) · [Historical acquisition](docs/historical-acquisition.md)

The local stack uses Python 3.12, immutable filesystem storage, PostgreSQL, dbt Core with dbt-postgres, and Airflow LocalExecutor on Docker Compose. Earlier Linux gates exercised revision and failure scenarios with controlled fixtures. The full Phase 6 orchestration gate recorded exit 124 during evidence export after its accepted assertions completed. Docker-stub checks cover the export repair and owner-runtime validation remains outstanding. Phase 8 covers a separately authorized static portfolio presentation. [Architecture](docs/local-architecture.md) · [Orchestration verification](docs/orchestration.md) · [Roadmap](docs/implementation-roadmap.md)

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

Phase 7F verification on Windows passed 120 full-suite tests and 119 local CI-mode tests, plus Ruff lint and formatting. The full suite includes an integrity check that requires two locally retained Phase 1A request logs. Use `--ci` in a clean checkout to run the application suite and portable research tests. The validation harness under `research/` is historical. [Development and evidence guide](docs/development.md)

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
