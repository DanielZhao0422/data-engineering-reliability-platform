#!/bin/bash
(
set -euo pipefail
psql -v ON_ERROR_STOP=1 --username postgres --dbname postgres <<'SQL'
\getenv airflow_password GATE_AIRFLOW_PASSWORD
\getenv warehouse_password GATE_WAREHOUSE_PASSWORD
CREATE ROLE airflow LOGIN PASSWORD :'airflow_password';
CREATE ROLE warehouse LOGIN PASSWORD :'warehouse_password';
CREATE DATABASE airflow OWNER airflow;
CREATE DATABASE warehouse OWNER warehouse;
CREATE DATABASE warehouse_restore OWNER warehouse;
REVOKE CONNECT ON DATABASE airflow, warehouse, warehouse_restore FROM PUBLIC;
SQL
)
