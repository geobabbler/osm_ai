"""Batch normalization runner."""

# ruff: noqa: I001

from __future__ import annotations

import asyncio
import json
import logging
import sys
from collections import Counter
from pathlib import Path
from typing import Any, cast

import asyncpg

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config import get_settings  # noqa: E402

from normalize.schema import SCHEMA_VERSION, normalize_tags  # noqa: E402

LOGGER = logging.getLogger(__name__)
BATCH_SIZE = 1000
CATEGORY_TAG_KEYS = ["amenity", "shop", "office", "tourism", "historic", "leisure"]


def _coerce_tags(value: Any) -> dict[str, Any]:
    """Coerce JSONB values from asyncpg into a dictionary."""

    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            return parsed
    raise TypeError(
        f"Expected raw_tags to be a dict-like JSON object, got {type(value)!r}"
    )


async def _fetch_batch(
    connection: asyncpg.Connection,
    last_osm_type: str | None,
    last_osm_id: int | None,
    batch_size: int,
) -> list[asyncpg.Record]:
    """Fetch one batch of entities with at least one covered tag.

    Args:
        connection: Database connection.
        last_osm_type: Last processed OSM type cursor.
        last_osm_id: Last processed OSM id cursor.
        batch_size: Number of rows to fetch.

    Returns:
        Database records for normalization.
    """

    cursor_type = last_osm_type or ""
    cursor_id = last_osm_id or 0
    rows = await connection.fetch(
        """
        SELECT osm_id, osm_type, raw_tags
        FROM osm_entities
        WHERE raw_tags ?| $1
          AND (
                $2 = ''
             OR osm_type > $2
             OR (osm_type = $2 AND osm_id > $3)
          )
        ORDER BY osm_type, osm_id
        LIMIT $4
        """,
        CATEGORY_TAG_KEYS,
        cursor_type,
        cursor_id,
        batch_size,
    )
    return cast(list[asyncpg.Record], rows)


async def run_normalization(batch_size: int = BATCH_SIZE) -> dict[str, Any]:
    """Normalize all covered OSM entities.

    Args:
        batch_size: Number of rows per database batch.

    Returns:
        Summary with processed row count and category counts.
    """

    settings = get_settings()
    connection = await asyncpg.connect(settings.database_dsn)
    processed = 0
    last_osm_type: str | None = None
    last_osm_id: int | None = None
    categories: Counter[str] = Counter()
    try:
        while True:
            rows = await _fetch_batch(
                connection, last_osm_type, last_osm_id, batch_size
            )
            if not rows:
                break
            async with connection.transaction():
                for row in rows:
                    tags = _coerce_tags(row["raw_tags"])
                    last_osm_type = cast(str, row["osm_type"])
                    last_osm_id = cast(int, row["osm_id"])
                    category, fields, confidence, covered, uncovered = normalize_tags(
                        tags
                    )
                    if category is None:
                        continue
                    categories[category] += 1
                    await connection.execute(
                        """
                        UPDATE osm_entities
                        SET norm_category = $1,
                            norm_fields = $2::jsonb,
                            norm_confidence = $3,
                            covered_tags = $4,
                            uncovered_tags = $5,
                            schema_version = $6,
                            updated_at = now()
                        WHERE osm_id = $7 AND osm_type = $8
                        """,
                        category,
                        json.dumps(fields),
                        confidence,
                        covered,
                        uncovered,
                        SCHEMA_VERSION,
                        row["osm_id"],
                        row["osm_type"],
                    )
                    processed += 1
            LOGGER.info("Normalized %s rows", processed)
    finally:
        await connection.close()
    summary = {"processed": processed, "categories": dict(categories)}
    LOGGER.info("Normalization summary: %s", summary)
    return summary


def main() -> None:
    """Run normalization from the command line."""

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    asyncio.run(run_normalization())


if __name__ == "__main__":
    main()
