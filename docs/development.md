# Development and evidence boundaries

## Environment and dependencies

The Windows development environment is the ignored repository-local `.conda` prefix with Python 3.12.16 from Anaconda. For fresh setups, use `py -3.12 -m venv .venv` with an installed Python 3.12 interpreter and substitute `& .\.venv\Scripts\python.exe` in the README commands. The offline foundation runs on native Windows. The synthetic compatibility harness runs through the owner-installed Ubuntu WSL Docker CLI. [README](../README.md) · [Local infrastructure](local-infrastructure.md)

The offline application package has zero external runtime dependencies. Build tooling and Ruff are pinned in `pyproject.toml` and `requirements-dev.txt`. The synthetic runtime uses the verified image digests and isolated Linux dependency inventory from the accepted owner run. [Dependency verification](local-infrastructure.md#dependency-lock-and-verification)

## Phase 2A verification

Phase 2A verification used the existing `.conda\python.exe`. Python reported 3.12.16, `pip check` found no broken requirements, the full suite passed all 30 tests (14 application and 16 research), CI mode passed all 29 tests (14 application and 15 research), and Ruff reported clean lint and all six files formatted. CI mode was run locally on Windows.

## Phase 2C verification

The Phase 2C closeout repeated the established Windows Python 3.12.16 checks. The full offline suite passed 30 tests including the retained request log test, CI mode passed 29, six manifest replay and three failure-reporting tests passed, and `pip check`, Ruff lint and formatting, and Git whitespace checks passed. The 34-file readable research fingerprint matched the baseline below.

```powershell
& .\.conda\python.exe -B -m unittest discover -s compatibility/local -p "test_*.py"
& .\.conda\python.exe -m ruff check compatibility/local
& .\.conda\python.exe -m ruff format --check compatibility/local
wsl -d Ubuntu -- python3 compatibility/local/run_gate.py
```

The owner command ran the compatibility gate inside Docker. It passed 29 Linux CI-mode tests in an isolated container checkout with its own index, plus 9 Linux compatibility tests. The Windows CI-mode run used this repository's index. Both owner runs and their reports remain ignored under `artifacts/local-compatibility/`. Hosted GitHub Actions remains pending. [Compatibility gate and cleanup](local-compatibility.md)

## Contract scope

`config/pilot.toml` carries the ten audited series IDs, roster evidence digest and phase-approved request defaults. The runtime still defaults to offline. Config loading performs no I/O beyond reading the settings file. The standalone client injects an optional runtime key in the request header and applies execution and process-local rolling limits. Durable cross-process quota and concurrency belong to the warehouse and orchestration assignments. [Acquisition guide](source-acquisition.md)

The application validates closed source intervals and assigns observations to half-open UTC windows. Offset-less or over-precision continuous timestamps raise a validation error. Zone-less series metadata retains original text. Keep exact source value text and parse finite values as Decimal. Malformed or non-numeric text raises a validation error for the future caller to quarantine with the raw record. PostgreSQL representability and unit mapping belong in the bounded loading phase. A value that is absent, null or zero has distinct hash semantics. Equivalent decimal text and offset-equivalent event times represent the same normalized value/key. Qualifier text and order remain opaque. Hash input excludes source UUID and event time, which are identity/lineage fields, as well as source refresh and acquisition times. The version prefix allows future canonicalization changes to be explicit.

The research probes remain frozen. The standalone application reuses the established pure request guards and contracts. It implements bounded HTTP, raw persistence, completed-manifest verification, batch-local deduplication/quarantine and staging replay. PostgreSQL will own cross-batch reconciliation, receipt commits and operational checkpoints.

The owner reported 50 application and research tests and nine compatibility tests passing in Linux after the Phase 3A repair, with one private archive-dependent test skipped. Phase 3 closeout on Windows passed 51 full offline, 50 CI-mode, 21 acquisition-only and nine compatibility tests, with zero failures and zero skips. The original request-log check requires the retained Phase 1A logs. CI mode omits that check. Archive regressions run when their respective private evidence is available. The closeout replayed both pilot manifests and all 20 roster observation manifests from the private exports. [Limits and evidence](source-acquisition.md)

The offline suite now includes warehouse tests for configuration, migration inventory, exact decimals, admission and artifact verification. The separate PostgreSQL gate runs migrations, typed COPY, genuine and synthetic database loads, concurrency, rollback and persistence before exporting private evidence. Warehouse users can install the optional `warehouse` package extra. The offline suite and acquisition retain their dependency footprint. [Warehouse gate](warehouse.md#owner-verification-gate)

Phase 4 closeout verified the retained owner Linux gate with ten passing steps and project cleanup. Windows Python 3.12.16 passed 61 full offline tests, 60 local CI-mode tests, 10 warehouse and 21 acquisition tests as subsets, and 9 separate compatibility tests. Every invocation had zero failures and skips. Git Bash passed all nine Docker-stub prerequisite tests and five Bash syntax checks. Dependency integrity, Ruff lint/format, in-memory compilation and Git whitespace checks passed. The closeout ran no new database gate or hosted CI job. [Phase 4 verification](warehouse-verification.md)

Phase 5C audited the retained owner Linux gate and verified the repaired recreation comparison. The closeout used Windows Python 3.12.16 and Git Bash. It changed documentation and the private evidence inventory. There was no executable change requiring a new integration run. The owner had executed `wsl -d Ubuntu -- bash scripts/warehouse.sh verify-analytics` before the audit. Hosted CI, fresh hash-locked installation, and Phase 6 scheduling were unexecuted. [Phase 5C evidence](analytics-verification.md)

| Check executed from the repository root | Result |
| --- | --- |
| `.\.conda\python.exe -B scripts/check_offline.py` | 78 passed, zero failed or skipped (62 application and 16 research) |
| `.\.conda\python.exe -B scripts/check_offline.py --ci` | 77 passed, zero failed or skipped (62 application and 15 research). CI mode excludes the private retained-log check by selection. |
| With `PYTHONPATH=src`, `.\.conda\python.exe -B -m unittest discover -s tests/unit -p PATTERN` for `test_analytics*.py`, `test_analytics_fingerprints.py`, `test_warehouse.py` and `test_acquisition.py` | 17 analytical, two fingerprint, 10 warehouse and 21 acquisition passed. Zero failures or skips. These subsets overlap the offline suites, and the fingerprint cases are part of the 17 analytical tests. |
| `.\.conda\python.exe -B -m unittest discover -s compatibility/local -p 'test_*.py'` | Nine passed, zero failed or skipped |
| Git Bash `tests/warehouse_prerequisites.sh` | 12 Docker-stub cases passed, including two fingerprint-routing cases. Zero failures or skips. |
| `.\.conda\python.exe -m pip check` | No broken requirements |
| `.\.conda\python.exe -m ruff check src tests scripts` and `.\.conda\python.exe -m ruff format --check src tests scripts` | Clean lint and 31 formatted files. Both Ruff checks also passed for `compatibility/local` with six formatted files. |
| Python `compile(..., 'exec')` in memory and Git Bash `-n` on the five tracked shell scripts | 41 Python files and five shell files passed |
| `git diff --check 8fc86db` and `git diff --no-index --check -- NUL PATH` for each new path | No whitespace errors |

The audit also used PowerShell and local Python reads to compare regressed files and inventories, archive digests and raw observations, dbt invocation IDs and status counts, release output hashes and persistence results. Archive and runtime commands were read-only apart from creating the private closeout fingerprint inventory.

## Phase 6 implementation verification

The authoritative Phase 5 checkpoint is `2a21939` and follows Phase 4 checkpoint `8fc86db`. Windows Python 3.12.16 passed 98 full offline tests and 97 local CI-mode tests. The targeted subsets passed 20 orchestration, 21 acquisition, 10 warehouse and 17 analytical tests, including two fingerprint tests. The separate compatibility suite passed nine tests. All these counts had zero failures and skips. Git Bash passed the existing 12 Docker-stub cases and four new orchestration prerequisite and cleanup cases.

| Command or check | Evidence |
| --- | --- |
| `.\.conda\python.exe -B scripts/check_offline.py` and the same command with `--ci` | Full local and portable-mode test results |
| With `PYTHONPATH=src`, `.\.conda\python.exe -B -m unittest discover -s tests/unit -p PATTERN` for `test_orchestration.py`, `test_acquisition.py`, `test_warehouse.py`, `test_analytics*.py`, and `test_analytics_fingerprints.py` | Offline application subsets |
| `.\.conda\python.exe -B -m unittest discover -s compatibility/local -p 'test_*.py'` | Compatibility regressions |
| Git Bash `tests/warehouse_prerequisites.sh` and `tests/orchestration_prerequisites.sh` | Docker-stub prerequisites, routing and cleanup scope |
| `.\.conda\python.exe -m pip check` and Ruff lint and format check on `src tests scripts orchestration compatibility/local` | Dependency integrity, clean lint and 50 formatted files |
| In-memory Python compilation, Bash syntax and Git whitespace | 54 Python files and 10 shell scripts. Tracked and untracked whitespace reviewed. |
| Local Python archive intake and evidence SHA-256 reads | Two digest-pinned manifests and eight provisional observations replayed offline. The means were 299.5 and 650 ft?/s. Verified 34 research, 272 compatibility and 920 analytical evidence files against retained inventories. All three acquisition archive digests and the accepted warehouse inventory matched. All 18 warehouse evidence files were present and hashed. |

The managed `wsl -d Ubuntu -- docker version` probe returned `Wsl/E_ACCESSDENIED`. Native PostgreSQL 18 initialization also failed under the managed Windows restricted token before a server started. The later owner Linux runs verified Compose startup, Airflow serialization, LocalExecutor, PostgreSQL request contention and focused recreation. The full runner timed out during dbt evidence export after the scenario and persistence assertions completed. The export repair passed Windows Git Bash Docker-stub tests. Owner-runtime export validation remains outstanding. Hosted CI and a fresh pinned dependency-lock rebuild remain unexecuted. [Owner gate and bounds](orchestration.md#owner-verification-envelope-and-scenarios)

Phase 6 closeout retained the startup, archive-only and full-run evidence. The latest regressions passed 101 Windows offline tests, 100 local CI-mode tests and 15 orchestration Docker-stub cases. [Acceptance and export limitation](orchestration.md)

## Version control and preservation

The baseline before edits was AGENTS plus seven Phase 1B architecture files, ten Phase 1A feasibility files, and seventeen readable external review files (summary, request log and fifteen bodies). The review bodies contain 47,247 bytes. For the 34 readable research files, the SHA-256 of sorted UTF-8 `relative-path<TAB>size<TAB>sha256<LF>` lines with slash-separated paths is `ec92d664f950b5696c8d9e6f85307ce66fff84d44dcf014d54f6b84d0116da24`. The original run is kept separately and directory enumeration is ACL-denied in the managed workspace. The baseline covers its readable review copy and preserves the original in place.

The files reviewed for the local baseline include foundation source, synthetic fixtures, governance, development documentation, and the four unchanged research scripts and tests needed by the offline regressions. Feasibility and architecture reports remain local references pending publication review. Shared ignore rules exclude them alongside raw bodies, request logs, local environments, secrets, Terraform state and generated data. The historical reports retain their links to private evidence. CI checks for tracked paths matching the shared ignore rules and omits only the local log integrity test. Review staged changes for secrets and unapproved data before committing. Publishing or pushing requires explicit owner approval.
