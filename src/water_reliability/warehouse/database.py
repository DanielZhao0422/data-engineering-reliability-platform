"""Connection settings, advisory admission and PostgreSQL migration history."""

import os
import re
from dataclasses import dataclass
from pathlib import Path

from ..raw_storage import read_bounded, sha256
from .artifacts import WarehouseError

LOCK_KEY = 7824501703934
MIGRATION_NAME = re.compile(r"([0-9]{4})_[a-z][a-z0-9_]+\.sql")


@dataclass(frozen=True)
class Database:
    host: str
    port: int
    name: str

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        host = env.get("WATER_DB_HOST", "localhost")
        name = env.get("WATER_DB_NAME", "water_warehouse")
        port = env.get("WATER_DB_PORT", "5432")
        if (
            not re.fullmatch(r"[a-zA-Z0-9.:-]{1,253}", host)
            or not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", name)
            or not re.fullmatch(r"[0-9]{1,5}", port)
            or not 0 < int(port) < 65536
        ):
            raise WarehouseError("invalid_database_settings")
        return cls(host, int(port), name)

    def connect(self, role):
        if role not in {
            "water_owner",
            "water_ingest",
            "water_analyst",
            "water_freeze",
            "water_dbt",
            "water_publish",
            "water_reader",
            "water_orchestrate",
        }:
            raise WarehouseError("invalid_database_role")
        try:
            import psycopg
        except ImportError:
            raise WarehouseError("warehouse_dependency_unavailable") from None
        try:
            return psycopg.connect(
                host=self.host,
                port=self.port,
                dbname=self.name,
                user=role,
                connect_timeout=5,
                application_name="water-reliability",
                options="-c timezone=UTC -c statement_timeout=30000 -c lock_timeout=3000 "
                "-c idle_in_transaction_session_timeout=60000 -c search_path=pg_catalog",
                autocommit=True,
            )
        except psycopg.Error:
            raise WarehouseError("database_connection_failed") from None


def admit(conn):
    if not conn.execute("SELECT pg_try_advisory_xact_lock(%s)", (LOCK_KEY,)).fetchone()[0]:
        raise WarehouseError("warehouse_busy")


@dataclass(frozen=True)
class Migration:
    number: int
    name: str
    digest: str
    sql: str


def migrations(folder: Path):
    result = []
    for path in sorted(folder.glob("*.sql")):
        match = MIGRATION_NAME.fullmatch(path.name)
        if not match or int(match[1]) != len(result) + 1:
            raise WarehouseError("invalid_migration_order")
        raw = read_bounded(path, 256 * 1024)
        result.append(Migration(int(match[1]), path.name, sha256(raw), raw.decode("utf-8")))
    if not result:
        raise WarehouseError("no_migrations")
    return result


def pending_migrations(available, applied):
    if len(applied) > len(available) or any(
        row != (m.number, m.name, m.digest) for row, m in zip(applied, available)
    ):
        raise WarehouseError("migration_history_mismatch")
    return available[len(applied) :]


def migrate(conn, folder, *, schema="water_ops"):
    if schema not in {"water_ops", "analytics_ops", "orchestration_ops"}:
        raise WarehouseError("invalid_migration_schema")
    available = migrations(folder)
    with conn.transaction():
        admit(conn)
        conn.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {schema}.schema_migration (
                version integer PRIMARY KEY CHECK (version > 0),
                name text NOT NULL UNIQUE,
                sha256 text NOT NULL CHECK (sha256 ~ '^[a-f0-9]{{64}}$'),
                applied_at timestamptz NOT NULL DEFAULT clock_timestamp()
            )
        """)
        applied = conn.execute(
            f"SELECT version, name, sha256 FROM {schema}.schema_migration ORDER BY version"
        ).fetchall()
        pending = pending_migrations(available, applied)
        for m in pending:
            conn.execute(m.sql, prepare=False)
            conn.execute(
                f"INSERT INTO {schema}.schema_migration (version, name, sha256) VALUES (%s, %s, %s)",
                (m.number, m.name, m.digest),
            )
    return [m.name for m in pending]
