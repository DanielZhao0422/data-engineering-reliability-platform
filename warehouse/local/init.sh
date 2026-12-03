#!/usr/bin/env bash
set -euo pipefail
: "${WATER_OWNER_PASSWORD:?}" "${WATER_INGEST_PASSWORD:?}" "${WATER_ANALYST_PASSWORD:?}"

psql -X --username "$POSTGRES_USER" --dbname postgres --file /opt/water-setup/roles.sql
psql -X --username "$POSTGRES_USER" --dbname postgres --file /opt/water-setup/database.sql \
    --set warehouse_database=water_warehouse
if [[ "${WATER_VALIDATION:-}" == 1 ]]; then
    psql -X --username "$POSTGRES_USER" --dbname postgres --file /opt/water-setup/database.sql \
        --set warehouse_database=water_synthetic
fi
