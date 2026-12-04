#!/usr/bin/env bash
set -euo pipefail
psql -X -v ON_ERROR_STOP=1 --username postgres --dbname postgres <<'SQL'
\getenv airflow_password WATER_AIRFLOW_PASSWORD
\getenv orchestrate_password WATER_ORCHESTRATE_PASSWORD
CREATE ROLE water_airflow LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION
    PASSWORD :'airflow_password';
CREATE ROLE water_orchestrate LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION
    PASSWORD :'orchestrate_password';
CREATE DATABASE water_airflow OWNER water_airflow;
REVOKE ALL ON DATABASE water_airflow FROM PUBLIC;
SQL
psql -X --username postgres --dbname postgres --file /opt/water-setup/analytical-roles.sql
databases=(water_warehouse)
if [[ "${WATER_VALIDATION:-0}" == 1 ]]; then databases+=(water_synthetic); fi
for database in "${databases[@]}"; do
    psql -X --username postgres --dbname "$database" --file /opt/water-setup/analytical-database.sql
    psql -X -v ON_ERROR_STOP=1 --username postgres --dbname postgres \
        --set database="$database" <<'SQL'
GRANT CONNECT ON DATABASE :"database" TO water_orchestrate;
SQL
done
