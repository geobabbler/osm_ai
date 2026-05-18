"""Create geometry HNSW index after geometry embeddings are populated."""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys

import asyncpg

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config import get_settings


async def create_geometry_index() -> None:
    """Create the pgvector HNSW geometry index if absent."""

    settings = get_settings()
    connection = await asyncpg.connect(settings.database_dsn)
    try:
        await connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_osm_entities_geom_embedding
            ON osm_entities
            USING hnsw (geom_embedding vector_cosine_ops)
            WITH (m = 16, ef_construction = 64)
            """
        )
    finally:
        await connection.close()


if __name__ == "__main__":
    asyncio.run(create_geometry_index())
