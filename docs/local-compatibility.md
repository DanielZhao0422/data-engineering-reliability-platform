# Synthetic local infrastructure compatibility gate

**Phase 2C accepted on 2026-12-03.** Owner run `water-compat-20261203t093146z-8322c1f1` ran from 09:31:46 to 09:36:15 UTC. Its report, command outputs, dbt artifacts and backups support all nine passing stages and project cleanup. The execution used real Docker, PostgreSQL, dbt and Airflow services with synthetic inputs. Phase 3 durable source acquisition is ready to scope.

## Execute and inspect

With Docker Desktop running, execute from the project root in ordinary PowerShell. The same entry point works with `python3 compatibility/local/run_gate.py` from Ubuntu.

```powershell
wsl -d Ubuntu -- python3 compatibility/local/run_gate.py
```

The [runner](../compatibility/local/run_gate.py) uses a unique `water-compat-<timestamp>-<suffix>` project per invocation. It saves `report.json`, `summary.md`, command output, package resolution, dbt artifacts and synthetic backups under ignored `artifacts/local-compatibility/<run-id>/`. Each command and scenario is timestamped and unfinished scenarios are recorded as unexecuted. The first run needs access to anonymous public Docker Hub pulls and PyPI. The runtime network is internal. The runner scopes cleanup to the project's containers, network and named volumes. Pulled images and the run-specific image tag are retained, with logical image sizes in the report and Docker disk summaries where available.

The first owner run is retained locally as `water-compat-20261203t090711z-1837c436`. Its `command-009.txt` shows that the wheel-only install could not obtain `dbt-core-experimental-parser>=2.0.11,<3` from PyPI. The harness now uses the official Linux amd64 2.0.11 wheel listed in the publisher's source archive manifest and checks the manifest's SHA-256 through pip. The build therefore needs access to the publisher's GitHub release asset as well as PyPI and Docker Hub. Compose configuration is validated before the build, and failures report the operation, exit status or exception, and a sanitized diagnostic. The retry uses Docker's normal image and build caches.

The Windows cross-target dry run selected 63 distributions under host dependency markers. The successful Linux container installation selected 62. Use its `package-resolution.json` and installed inventory for the Linux baseline. Both owner runs are preserved under `artifacts/local-compatibility/`. The audit also recorded file hashes there for the 11 failed-run files and 261 successful-run files.

If a run was interrupted before cleanup, use its exact recorded ID. To remove the local build's tag separately, use the tag in that run's `images.gate.tag`.

```powershell
wsl -d Ubuntu -- python3 compatibility/local/run_gate.py --cleanup <run-id>
wsl -d Ubuntu -- docker image rm <run-id>:gate
```

The scratch Compose stack provides PostgreSQL, an Airflow API server, DAG processor and scheduler with LocalExecutor. Compose sets 5 GiB aggregate memory and 3.75 CPU equivalents for the four services. Docker build and pulled layers are outside those service limits. The runner checks for 15 GiB free on the project filesystem as a starting budget and records Docker usage. Docker's storage may reside elsewhere. That starting budget is a planning ceiling without an engine-enforced disk quota. The execution ceiling is 45 minutes after image preparation, plus separate bounded cleanup. Individual pulls, builds, service startup, database operations and tasks also have timeouts.

The [Compose file](../compatibility/local/compose.yaml) defines four Linux-backed named volumes for PostgreSQL, raw attempts, Airflow task logs and scratch evidence. PostgreSQL stores warehouse and Airflow metadata in separate databases with separate login roles. The restore uses a third database in the same scratch cluster. Credentials are random disposable values held by the runner and the containers while services are running. No host ports are published. The read-only Windows fixture mount carries tiny synthetic inputs. The runner copies portable evidence and backups back to Windows. PostgreSQL and raw create-only writes operate on Docker volumes throughout.

## Verified runtime and resources

The run recorded Docker Desktop 4.101.0, Docker Engine 29.10.1, Compose v5.8.1 and Linux amd64. The package report records kernel `6.18.58.1-microsoft-standard-WSL2` and Linux CPython 3.12.16. WSL application version 3.0.5.0 is owner-reported. See [the infrastructure baseline](local-infrastructure.md#phase-2c-runtime-baseline) for image digests and package inventories.

| Service | Configured limit | Highest recorded cgroup memory peak | Highest sampled CPU |
| --- | --- | --- | --- |
| PostgreSQL | 768 MiB, 0.75 CPU | 235.0 MiB | 7.64% |
| Airflow API | 1 GiB, 0.75 CPU | 293.0 MiB | 0.14% |
| Airflow DAG processor | 1 GiB, 0.75 CPU | 322.0 MiB | 75.03% |
| Airflow scheduler | 2.25 GiB, 1.5 CPU | 512.8 MiB | 4.85% |

The full run took 4 min 29 s. CPU values are three point-in-time Docker samples and memory peaks are per container lifetime at the time of sampling. Engine-wide `docker system df` reported images growing from 3.900 to 4.378 GB and build cache from 665.3 MB to 1.144 GB. Those totals can share layers. The individual logical image sizes were 646 MB for PostgreSQL, 3.248 GB for Airflow and 3.726 GB for the scratch build. The Airflow images and cache are the principal local disk burden observed here. Use this Compose setup as a reference for service separation, health checks, private networking, persistent volumes and scoped cleanup. Production capacity and operation need their own measurements and configuration.

[Official PostgreSQL image tags](https://github.com/docker-library/official-images/blob/master/library/postgres) · [Airflow images](https://airflow.apache.org/docs/docker-stack/index.html) · [Airflow Python 3.12 release constraints](https://raw.githubusercontent.com/apache/airflow/constraints-3.4.0/constraints-3.12.txt) · [dbt Core release](https://pypi.org/project/dbt-core/1.12.8/) · [dbt parser source distribution](https://pypi.org/project/dbt-core-experimental-parser/2.0.11/#files) · [dbt adapter release](https://pypi.org/project/dbt-postgres/1.11.0/) · [Psycopg wheels](https://pypi.org/project/psycopg-binary/3.3.9/)

## Audited outcomes

The runner uses the synthetic [seed](../tests/fixtures/synthetic_cloud_seed.ndjson) and [revision](../tests/fixtures/synthetic_cloud_revision.ndjson) with null, zero, duplicate, invalid and stale cases. Paths and command numbers below refer to the accepted run directory. Commands with empty output are recorded in `report.json`.

| Stage | Input and expected behavior | Observed result and evidence |
| --- | --- | --- |
| Runtime | Resolve and inspect both public images, validate Compose, then build the isolated Python environment. | Pass. Image pulls and digest inspection, Compose configuration validation and image build exited 0. The build completed both dependency checks. Commands 1–12 and `package-resolution.json`. |
| Database | Initialize private warehouse and Airflow metadata databases with separate logins. Load typed fixtures and exercise constraints and transactions during bootstrap. | Pass. PostgreSQL, API, processor and scheduler came up healthy, migrations completed and the DAG registered with zero import errors. SQL probes confirmed role separation, UUID preservation, UTC normalization, exact `NUMERIC`, distinct null and zero, primary/foreign key and required-field enforcement. Commands 13–37 and 55. |
| Linux regressions | Run the CI-mode application/research suite and compatibility unit tests in Linux. | Pass. 29 application/research tests (14 application and 15 research) and 9 compatibility tests (6 manifest and 3 reporting). Commands 53–54. The local retained-log test ran on Windows. |
| Bootstrap | Write ordered pages and an immutable completion marker. Challenge storage with duplicate writes, missing/corrupt pages, a partial attempt and an empty acquisition. Apply and replay seed/revision fixtures. | Pass. Create-only behavior survived duplicate and conflicting writes. Replay preserved order and checksums, corruption and missing files were rejected, partial data remained incomplete and empty completion replayed. The Linux unit suite also rejected a reordered manifest. SQL recorded rollback with R1 and the prior receipt/checkpoint intact, one exact revision from `.123456789` to `.123456788`, an idempotent receipt after a simulated lost acknowledgment, and no business revision from refresh or reversion from stale input. Command 55 and R1 dbt build artifacts. |
| Scheduler busy | Hold warehouse admission in an independent PostgreSQL session and trigger the DAG. | Pass. Direct lock probes used independent sessions and confirmed lock release on rollback and disconnect. The scheduler reached reconciliation and received the busy rejection. Candidate count stayed zero, publication was blocked and R1 remained published. Commands 55–66 and `container-evidence/task-checks.log`. |
| Scheduler quality | Materialize the intentionally bad candidate and run dbt quality tests. | Pass. Both models built. `fixture_quality` was the sole failed test, publication was `upstream_failed`, the candidate remained ineligible and R1 remained available. Commands 67–73 and `container-evidence/bad/test/run_results.json`. |
| Scheduler recovery | Trigger a fresh run against the committed receipt, validate R2 and promote it. Exercise stale candidate refusal and publication rollback. | Pass. All seven Airflow tasks succeeded in dependency order. Both R2 outputs shared the R2 pin, prior R1 remained readable by its pin and an independent reader saw R1 during the rolled-back promotion. The stale candidate was rejected during bootstrap. Commands 55 and 74–83 and R2 dbt results. |
| Restart | Stop and force-recreate all four containers while keeping named volumes. | Pass. All four IDs changed and services returned healthy. Three current facts, one revision, four receipts, acquisition checkpoint 4, R2 publication, R1 pin, raw manifest/checksum checks and the three Airflow runs and task states survived. Commands 93–106. |
| Backup and restore | Restore `warehouse` into the distinct `warehouse_restore` database in the same scratch cluster and restore five completed synthetic acquisitions from the raw archive. | Pass. The 16 compared tables contained 44 rows in total and their logical contents matched, including dbt outputs, receipts and release state. The five raw manifests and referenced pages matched. The audit independently compared the 13 archived files with the restored export and checked manifest digests. Commands 107–111, `warehouse.dump` and `container-evidence/raw.tar`. |
| Cleanup | Export evidence, stop the services and remove only this Compose project's resources. | Pass. Stop and down exited 0. Separate label-filtered checks found zero project containers, volumes and networks. Both base images and the scratch image were retained. Commands 112–121. |

The scratch warehouse uses one row per synthetic key and observation time, one transition per changed key and applied batch, one digest-bound receipt per batch and one live acquisition checkpoint for the highest applied synthetic capture. Candidate rows freeze one committed warehouse generation. The two dbt outputs retain that candidate's identifier. Promotion updates a single pointer and records the release in the same transaction. Consumers read the pointer once and use that identifier for both queries. An injected promotion failure reads the pointer independently before rollback. Airflow submits manual runs with separate identifiers for admission failure, quality failure and recovery. Recovery uses a fresh run against durable input and receipt state. SQL defaults protect task dependency ordering. The admission test probes session conflict and release with independent sessions plus a scheduler-executed contender.

The raw probe exercised file sync, atomic create-only linking and directory sync. Power-loss durability, OS reboot and disk failure are outside the test. The backup covers warehouse schema and data plus the completed synthetic raw attempts. Airflow metadata was verified across container recreation. Airflow metadata backup, global roles, diagnostic partials and damaged attempts are outside the restore scope. The declared synthetic assertions ran. Production acquisition, sustained operation, uptime, throughput, production backfills, exactly-once delivery, hosted CI and full disaster recovery still require implementation or evidence.
