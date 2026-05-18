"""Load merged Maryland/DC OSM PBF into the prototype database."""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
from pathlib import Path
import sys

import asyncpg

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config import get_settings

LOGGER = logging.getLogger(__name__)
SCHEMA_PATH = ROOT_DIR / "db" / "schema.sql"


def _require_binary(name: str) -> str:
    """Resolve a required external binary.

    Args:
        name: Executable name.

    Returns:
        Absolute path found on PATH.

    Raises:
        RuntimeError: If the executable is unavailable.
    """

    resolved = shutil.which(name)
    if resolved is None:
        if name == "osm2pgsql":
            raise RuntimeError(
                "Required executable not found on PATH: osm2pgsql. "
                "Install it first. On macOS with Homebrew: brew install osm2pgsql"
            )
        raise RuntimeError(f"Required executable not found on PATH: {name}")
    return resolved


def run_osm2pgsql(pbf_path: Path) -> None:
    """Run osm2pgsql in flex mode.

    Args:
        pbf_path: Merged Maryland/DC PBF path.

    Raises:
        RuntimeError: If the input file is missing.
        subprocess.CalledProcessError: If osm2pgsql exits non-zero.
    """

    if not pbf_path.exists():
        raise RuntimeError(f"PBF file does not exist: {pbf_path}")
    settings = get_settings()
    osm2pgsql = _require_binary("osm2pgsql")
    lua_path = Path(__file__).with_name("osm2pgsql.lua")
    command = [
        osm2pgsql,
        "--create",
        "--slim",
        "--output=flex",
        f"--style={lua_path}",
        f"--database={settings.database_dsn}",
        str(pbf_path),
    ]
    LOGGER.info("Running osm2pgsql for %s", pbf_path)
    subprocess.run(command, check=True)


async def _table_exists(connection: asyncpg.Connection, table_name: str) -> bool:
    """Return whether a table exists in the public schema."""

    result = await connection.fetchval(
        """
        SELECT EXISTS (
            SELECT 1
            FROM information_schema.tables
            WHERE table_schema = 'public' AND table_name = $1
        )
        """,
        table_name,
    )
    return bool(result)


async def _table_columns(
    connection: asyncpg.Connection,
    table_name: str,
) -> list[tuple[str, str]]:
    """Return ordered column name/type pairs for a table."""

    rows = await connection.fetch(
        """
        SELECT column_name, udt_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = $1
        ORDER BY ordinal_position
        """,
        table_name,
    )
    return [(row["column_name"], row["udt_name"]) for row in rows]


async def _ensure_staging_table_name(connection: asyncpg.Connection) -> None:
    """Rename a mistakenly recreated osm_entities table into staging form."""

    columns = await _table_columns(connection, "osm_entities")
    if columns == [
        ("osm_type", "bpchar"),
        ("osm_id", "int8"),
        ("raw_tags", "jsonb"),
        ("geometry", "geometry"),
    ]:
        await connection.execute("DROP TABLE IF EXISTS osm_entities_import")
        await connection.execute("ALTER TABLE osm_entities RENAME TO osm_entities_import")
        LOGGER.info("Renamed staging-shaped osm_entities table to osm_entities_import")


async def _ensure_canonical_table(connection: asyncpg.Connection) -> None:
    """Create the canonical osm_entities schema if it is missing."""

    if await _table_exists(connection, "osm_entities"):
        columns = await _table_columns(connection, "osm_entities")
        if ("norm_category", "text") in columns:
            return
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    await connection.execute(sql)
    LOGGER.info("Ensured canonical osm_entities schema")


async def _promote_import_rows(connection: asyncpg.Connection) -> None:
    """Copy raw import rows from staging into the canonical table."""

    if not await _table_exists(connection, "osm_entities_import"):
        return
    await connection.execute("TRUNCATE TABLE osm_entities")
    await connection.execute(
        """
        INSERT INTO osm_entities (osm_id, osm_type, raw_tags, geometry, updated_at)
        SELECT osm_id,
               CASE osm_type
                   WHEN 'N' THEN 'node'
                   WHEN 'W' THEN 'way'
                   WHEN 'R' THEN 'relation'
                   ELSE NULL
               END AS osm_type,
               raw_tags,
               geometry,
               now()
        FROM osm_entities_import
        """
    )
    LOGGER.info("Promoted raw import rows into canonical osm_entities")


async def repair_and_promote_import() -> None:
    """Repair staging/canonical table layout and promote imported rows."""

    settings = get_settings()
    connection = await asyncpg.connect(settings.database_dsn)
    try:
        async with connection.transaction():
            await _ensure_staging_table_name(connection)
            await _ensure_canonical_table(connection)
            await _promote_import_rows(connection)
    finally:
        await connection.close()


async def count_entities() -> dict[str, int]:
    """Count loaded entities by OSM type.

    Returns:
        Mapping of OSM type to row count.
    """

    settings = get_settings()
    connection = await asyncpg.connect(settings.database_dsn)
    try:
        rows = await connection.fetch(
            """
            SELECT osm_type, COUNT(*) AS count
            FROM osm_entities
            GROUP BY osm_type
            ORDER BY osm_type
            """
        )
    finally:
        await connection.close()
    return {row["osm_type"]: row["count"] for row in rows}


async def load_raw(pbf_path: Path | None = None) -> dict[str, int]:
    """Load raw OSM entities and return counts.

    Args:
        pbf_path: Optional merged PBF path. Defaults to `DATA_DIR/maryland-dc.osm.pbf`.

    Returns:
        Entity counts by type.
    """

    settings = get_settings()
    target = pbf_path or settings.data_dir / "maryland-dc.osm.pbf"
    run_osm2pgsql(target)
    await repair_and_promote_import()
    counts = await count_entities()
    LOGGER.info("Loaded entity counts: %s", counts)
    return counts


def main() -> None:
    """Run raw ingest from the command line."""

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    asyncio.run(load_raw())


if __name__ == "__main__":
    main()
