\set ON_ERROR_STOP on
CREATE DATABASE :"warehouse_database" OWNER water_owner;
REVOKE ALL ON DATABASE :"warehouse_database" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"warehouse_database" TO water_ingest, water_analyst;
GRANT TEMPORARY ON DATABASE :"warehouse_database" TO water_ingest;
\connect :warehouse_database
REVOKE ALL ON SCHEMA public FROM PUBLIC;
