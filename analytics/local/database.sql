\set ON_ERROR_STOP on
BEGIN;
SELECT format('GRANT CONNECT ON DATABASE %I TO water_freeze, water_dbt, water_publish, water_reader',
    current_database()) \gexec
SELECT format('GRANT CREATE ON DATABASE %I TO water_freeze', current_database()) \gexec
ALTER DEFAULT PRIVILEGES FOR ROLE water_dbt GRANT SELECT ON TABLES TO water_publish;
COMMIT;
