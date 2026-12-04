#!/usr/bin/env bash
set -euo pipefail
airflow db migrate
/opt/airflow/gate-venv/bin/python -B -m water_reliability.orchestration.cli migrate
if [[ "${WATER_VALIDATION:-0}" == 1 ]]; then
    WATER_DB_NAME=water_synthetic /opt/airflow/gate-venv/bin/python -B -m water_reliability.orchestration.cli migrate
fi
