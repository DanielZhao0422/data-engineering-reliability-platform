\set ON_ERROR_STOP on
\getenv freeze_password WATER_FREEZE_PASSWORD
\getenv dbt_password WATER_DBT_PASSWORD
\getenv publish_password WATER_PUBLISH_PASSWORD
\getenv reader_password WATER_READER_PASSWORD

BEGIN;
CREATE ROLE water_freeze LOGIN PASSWORD :'freeze_password';
CREATE ROLE water_dbt LOGIN PASSWORD :'dbt_password';
CREATE ROLE water_publish LOGIN PASSWORD :'publish_password';
CREATE ROLE water_reader LOGIN PASSWORD :'reader_password';
COMMIT;
