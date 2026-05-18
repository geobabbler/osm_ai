"""Deterministic geometry embedding pipeline."""

# ruff: noqa: I001

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
from pathlib import Path
import sys

import asyncpg

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config import get_settings  # noqa: E402

LOGGER = logging.getLogger(__name__)
BATCH_SIZE = 5000


def _cell_id(lat: float, lon: float, resolution: int) -> str:
    """Return an H3 cell id, falling back to quantized coordinates.

    Args:
        lat: Latitude.
        lon: Longitude.
        resolution: H3 resolution.

    Returns:
        H3 cell id or deterministic fallback id.
    """

    try:
        import h3

        return str(h3.latlng_to_cell(lat, lon, resolution))
    except Exception:  # noqa: BLE001 - fallback keeps local tests dependency-light.
        factor = 10 ** max(0, resolution - 2)
        return f"{resolution}:{round(lat * factor)}:{round(lon * factor)}"


def _subvector(seed_text: str, dimensions: int = 42) -> list[float]:
    """Project a cell id into a sinusoidal sub-vector.

    Args:
        seed_text: H3 cell id or fallback cell id.
        dimensions: Number of output dimensions.

    Returns:
        Dense deterministic vector slice.
    """

    digest = hashlib.sha256(seed_text.encode("utf-8")).digest()
    seed = int.from_bytes(digest[:4], "big") / 2**32
    values: list[float] = []
    for index in range(dimensions // 2):
        frequency = index + 1
        angle = 2.0 * math.pi * frequency * seed
        values.extend([math.sin(angle), math.cos(angle)])
    return values[:dimensions]


def encode_geometry(
    lat: float, lon: float, resolutions: tuple[int, ...] | None = None
) -> list[float]:
    """Encode a representative point as a 256-dimensional vector.

    Args:
        lat: Latitude in WGS84 degrees.
        lon: Longitude in WGS84 degrees.
        resolutions: H3 resolutions. Defaults to 3 through 8.

    Returns:
        L2-normalized dense vector.

    Raises:
        ValueError: If coordinates are outside valid WGS84 bounds.
    """

    if not -90.0 <= lat <= 90.0 or not -180.0 <= lon <= 180.0:
        raise ValueError("Latitude or longitude is outside valid WGS84 bounds.")
    active_resolutions = resolutions or (3, 4, 5, 6, 7, 8)
    vector: list[float] = []
    for resolution in active_resolutions:
        vector.extend(_subvector(_cell_id(lat, lon, resolution), 42))
    vector.extend(
        [
            lat / 90.0,
            lon / 180.0,
            math.sin(math.radians(lat)),
            math.cos(math.radians(lon)),
        ]
    )
    if len(vector) != 256:
        raise ValueError(
            f"Geometry embedding must be 256 dimensions, got {len(vector)}."
        )
    norm = math.sqrt(sum(value * value for value in vector))
    return [value / norm for value in vector]


def vector_literal(values: list[float]) -> str:
    """Format a Python vector for pgvector text input.

    Args:
        values: Numeric vector values.

    Returns:
        pgvector-compatible string.
    """

    return "[" + ",".join(f"{value:.8f}" for value in values) + "]"


async def generate_geometry_embeddings(batch_size: int = BATCH_SIZE) -> int:
    """Generate geometry embeddings for entities with geometry.

    Args:
        batch_size: Number of rows per batch.

    Returns:
        Number of updated rows.
    """

    settings = get_settings()
    connection = await asyncpg.connect(settings.database_dsn)
    updated = 0
    last_osm_type: str | None = None
    last_osm_id: int | None = None
    try:
        while True:
            rows = await connection.fetch(
                """
                SELECT osm_id, osm_type,
                       ST_Y(ST_Centroid(geometry)) AS lat,
                       ST_X(ST_Centroid(geometry)) AS lon
                FROM osm_entities
                WHERE geometry IS NOT NULL
                  AND COALESCE(geom_embed_version, '') <> $1
                  AND (
                    $2::text IS NULL
                    OR (osm_type, osm_id) > ($2::text, $3::bigint)
                  )
                ORDER BY osm_type, osm_id
                LIMIT $4
                """,
                settings.geom_embed_version,
                last_osm_type,
                last_osm_id,
                batch_size,
            )
            if not rows:
                break
            updates: list[tuple[str, str, int, str]] = []
            for row in rows:
                last_osm_type = str(row["osm_type"])
                last_osm_id = int(row["osm_id"])
                embedding = encode_geometry(
                    float(row["lat"]),
                    float(row["lon"]),
                    settings.geom_embed_h3_resolutions,
                )
                updates.append(
                    (
                        vector_literal(embedding),
                        settings.geom_embed_version,
                        row["osm_id"],
                        row["osm_type"],
                    )
                )
            async with connection.transaction():
                if hasattr(connection, "executemany"):
                    await connection.executemany(
                        """
                        UPDATE osm_entities
                        SET geom_embedding = $1::vector,
                            geom_embed_version = $2,
                            updated_at = now()
                        WHERE osm_id = $3 AND osm_type = $4
                        """,
                        updates,
                    )
                else:
                    for update in updates:
                        await connection.execute(
                            """
                            UPDATE osm_entities
                            SET geom_embedding = $1::vector,
                                geom_embed_version = $2,
                                updated_at = now()
                            WHERE osm_id = $3 AND osm_type = $4
                            """,
                            *update,
                        )
            updated += len(updates)
            LOGGER.info("Geometry embeddings updated: %s", updated)
    finally:
        await connection.close()
    return updated


def main() -> None:
    """Run geometry embedding generation from the command line."""

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    asyncio.run(generate_geometry_embeddings())


if __name__ == "__main__":
    main()
