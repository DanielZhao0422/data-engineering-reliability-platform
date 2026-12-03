# Environmental Data Engineering & Reliability Platform

*An incremental cloud data platform for water monitoring and analytical reliability*

USGS updates river observations as measurements arrive, source systems refresh records and historical data changes. This project asks how an automated platform can deliver accurate, current and trustworthy analytical data through revisions, repeated runs and operational failures.

**Status:** The offline foundation has been verified on Windows with Anaconda Python 3.12.16. Source feasibility is accepted for planning. GitHub Actions, Linux compatibility and the synthetic cloud test are pending. Sustained API quota and operating costs remain deployment gates.

## Pilot and architecture

The planned pilot covers ten primary instantaneous discharge series in western Washington through USGS Water Data OGC API v1. It uses a 90-day historical bootstrap, hourly polling with a three-hour overlap, daily recent-history reconciliation and a rotating older-day recheck. Sustained scheduling requires an owner-managed USGS key and verified quota. The shipped roster is empty pending the source roster assignment.

Develop locally on Windows with Python 3.12. The approved cloud design targets `us-central1`. An acquisition job will store immutable USGS pages and manifests in GCS. BigQuery will reconcile observations and revision history, and dbt Core will build and test analytical products. A separate publication checkpoint will protect the latest validated release. Cloud Run Jobs, Cloud Workflows and Cloud Scheduler will run the pipeline. Terraform, Artifact Registry, IAM, Secret Manager and Cloud Logging/Monitoring support the design. GitHub Actions is for repository checks and future controlled delivery. The full assessment is retained locally at `research/architecture/architecture-assessment.md`.

## Local development

Use native PowerShell from the repository root. Run the first three commands for initial setup only. The Windows setup resolved Anaconda Python 3.12.16 in `.conda`.

```powershell
& "$env:USERPROFILE\miniconda3\Scripts\conda.exe" create --prefix "$PWD\.conda" python=3.12 pip --yes
& .\.conda\python.exe -m pip install -r requirements-dev.txt
& .\.conda\python.exe -m pip install --no-build-isolation --no-deps -e .
& .\.conda\python.exe -VV
& .\.conda\python.exe -m pip check
& .\.conda\python.exe -B scripts/check_offline.py
& .\.conda\python.exe -B scripts/check_offline.py --ci
& .\.conda\python.exe -m ruff check src tests scripts
& .\.conda\python.exe -m ruff format --check src tests scripts
```

Phase 2A verification on Windows passed 30 full-suite tests, 29 CI-mode tests, `pip check`, Ruff lint and Ruff formatting. The full suite includes an integrity check that requires two locally retained Phase 1A request logs. Use `--ci` in a clean checkout to run the application suite and portable research tests. The validation harness under `research/` is historical. [Development and evidence guide](docs/development.md)

## Repository map

| Path | Contents |
|---|---|
| `src/water_reliability/` | Configuration, source records, UTC/identity/hashes, request guards and manifest contracts |
| `config/pilot.toml` | Non-secret pilot defaults for offline development |
| `tests/`, `scripts/check_offline.py` | Synthetic fixtures, unit tests and the offline test runner |
| `research/` | Source validation utilities and offline regressions, with research reports and evidence retained locally |
| `warehouse/compatibility/`, `docs/` | Scratch SQL, development instructions and future cloud test plan |
| `.github/workflows/offline.yml` | Prepared Python 3.12 checks for Windows and Linux |

Next is the separately authorized synthetic cloud compatibility test, followed by roster validation, raw acquisition, warehouse reconciliation, dbt marts, and orchestration and recovery. A publication demonstration follows operational verification. The full roadmap is retained locally at `research/architecture/security-and-roadmap.md`. [Cloud test plan](docs/cloud-compatibility.md)
