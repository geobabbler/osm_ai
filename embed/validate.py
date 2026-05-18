"""Human-readable embedding validation helpers."""

# ruff: noqa: I001

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
import sys
from typing import Any

import asyncpg

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config import get_settings  # noqa: E402

from embed.generate_geom import encode_geometry, vector_literal  # noqa: E402
from embed.generate_text import load_model  # noqa: E402

LOGGER = logging.getLogger(__name__)


async def validate_embeddings() -> dict[str, Any]:
    """Run spot-check embedding queries and return printable results.

    Returns:
        Dictionary containing text, geometry, and hybrid preview rows.
    """

    settings = get_settings()
    model = load_model()
    connection = await asyncpg.connect(settings.database_dsn)
    try:
        text_results: dict[str, list[dict[str, Any]]] = {}
        for query in (
            "coffee shop near Capitol Hill",
            "national monument",
            "pediatric hospital",
        ):
            query_vector = model.encode(
                [f"search_query: {query}"],
                normalize_embeddings=True,
            )[0]
            rows = await connection.fetch(
                """
                SELECT osm_id, osm_type, norm_fields->>'name' AS name,
                       1 - (text_embedding <=> $1::vector) AS score
                FROM osm_entities
                WHERE text_embedding IS NOT NULL
                ORDER BY text_embedding <=> $1::vector
                LIMIT 5
                """,
                vector_literal([float(value) for value in query_vector]),
            )
            text_results[query] = [dict(row) for row in rows]

        geom_vector = vector_literal(encode_geometry(38.8893, -77.0502))
        geom_rows = await connection.fetch(
            """
            SELECT osm_id, osm_type, norm_fields->>'name' AS name,
                   1 - (geom_embedding <=> $1::vector) AS score
            FROM osm_entities
            WHERE geom_embedding IS NOT NULL
            ORDER BY geom_embedding <=> $1::vector
            LIMIT 10
            """,
            geom_vector,
        )
    finally:
        await connection.close()
    return {"text": text_results, "geometry": [dict(row) for row in geom_rows]}


def main() -> None:
    """Run validation from the command line."""

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    results = asyncio.run(validate_embeddings())
    for section, payload in results.items():
        LOGGER.info("%s: %s", section, payload)


if __name__ == "__main__":
    main()
