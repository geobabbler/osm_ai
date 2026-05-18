"""Idempotent PostgreSQL migration runner for OSM AI Mirror."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from pathlib import Path
import sys
from typing import cast

import asyncpg

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config import get_settings

LOGGER = logging.getLogger(__name__)
SCHEMA_PATH = Path(__file__).with_name("schema.sql")
MIGRATION_ID = "001_initial_schema"


async def _database_exists(connection: asyncpg.Connection, name: str) -> bool:
    """Return whether the target database exists.

    Args:
        connection: Maintenance database connection.
        name: Target database name.

    Returns:
        True when the database is present.
    """

    result = await connection.fetchval(
        "SELECT 1 FROM pg_database WHERE datname = $1",
        name,
    )
    return cast(bool, result == 1)


async def _ensure_database() -> None:
    """Create the target database if it is absent.

    Raises:
        asyncpg.PostgresError: If PostgreSQL rejects the operation.
    """

    settings = get_settings()
    connection = await asyncpg.connect(settings.maintenance_dsn)
    try:
        if not await _database_exists(connection, settings.db_name):
            await connection.execute(f'CREATE DATABASE "{settings.db_name}"')
            LOGGER.info("Created database %s", settings.db_name)
        else:
            LOGGER.info("Database %s already exists", settings.db_name)
    finally:
        await connection.close()


async def _ensure_migration_table(connection: asyncpg.Connection) -> None:
    """Create migration bookkeeping table."""

    await connection.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            migration_id TEXT PRIMARY KEY,
            checksum TEXT NOT NULL,
            applied_at TIMESTAMPTZ DEFAULT now()
        )
        """
    )


async def _apply_schema(connection: asyncpg.Connection) -> None:
    """Apply schema SQL once, tracked by checksum.

    Args:
        connection: Application database connection.

    Raises:
        RuntimeError: If an applied migration checksum differs from the file.
    """

    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
    await _ensure_migration_table(connection)
    applied = await connection.fetchrow(
        "SELECT checksum FROM schema_migrations WHERE migration_id = $1",
        MIGRATION_ID,
    )
    if applied:
        if applied["checksum"] != checksum:
            raise RuntimeError(f"Migration {MIGRATION_ID} checksum changed.")
        LOGGER.info("Migration %s already applied", MIGRATION_ID)
        return

    async with connection.transaction():
        await connection.execute(sql)
        await connection.execute(
            """
            INSERT INTO schema_migrations (migration_id, checksum)
            VALUES ($1, $2)
            """,
            MIGRATION_ID,
            checksum,
        )
    LOGGER.info("Applied migration %s", MIGRATION_ID)


async def migrate() -> None:
    """Create database, enable extensions, and apply schema."""

    await _ensure_database()
    settings = get_settings()
    connection = await asyncpg.connect(settings.database_dsn)
    try:
        await _apply_schema(connection)
    finally:
        await connection.close()


def main() -> None:
    """Run migrations from the command line."""

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    asyncio.run(migrate())


if __name__ == "__main__":
    main()
