"""Semantic text embedding pipeline."""

# ruff: noqa: I001

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import sys
from typing import Any, Protocol, cast

import asyncpg

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config import get_settings  # noqa: E402

from embed.build_text import serialize_entity_for_text  # noqa: E402
from embed.generate_geom import vector_literal  # noqa: E402

LOGGER = logging.getLogger(__name__)
BATCH_SIZE = 1024
MODEL_BATCH_SIZE = 256


class TextEncoder(Protocol):
    """Protocol for sentence-transformers compatible encoders."""

    def encode(
        self,
        sentences: list[str],
        normalize_embeddings: bool,
    ) -> Any:
        """Encode text into vectors."""


def load_model() -> TextEncoder:
    """Load the configured local sentence-transformers model.

    Returns:
        Loaded encoder.

    Raises:
        ImportError: If `sentence-transformers` is not installed.
    """

    from sentence_transformers import SentenceTransformer

    settings = get_settings()
    return cast(
        TextEncoder,
        SentenceTransformer(settings.text_embed_model, trust_remote_code=True),
    )


def _coerce_json_object(value: Any) -> dict[str, Any]:
    """Coerce JSON values from asyncpg into dictionaries."""

    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            return parsed
    raise TypeError(f"Expected JSON object, got {type(value)!r}")


def _encode_text_batch(
    encoder: TextEncoder,
    texts: list[str],
) -> Any:
    """Encode one text batch with a preferred model batch size.

    Args:
        encoder: Sentence-transformers compatible encoder.
        texts: Documents to encode.

    Returns:
        Encoder output, typically a 2D array-like structure.
    """

    try:
        return cast(
            Any,
            encoder.encode(
                texts,
                normalize_embeddings=True,
                batch_size=MODEL_BATCH_SIZE,
            ),
        )
    except TypeError:
        return cast(
            Any,
            encoder.encode(
                texts,
                normalize_embeddings=True,
            ),
        )


async def generate_text_embeddings(encoder: TextEncoder | None = None) -> int:
    """Generate text embeddings for named normalized entities.

    Args:
        encoder: Optional injectable encoder for tests.

    Returns:
        Number of updated rows.
    """

    settings = get_settings()
    active_encoder = encoder or load_model()
    connection = await asyncpg.connect(settings.database_dsn)
    updated = 0
    last_osm_type: str | None = None
    last_osm_id: int | None = None
    try:
        while True:
            rows = await connection.fetch(
                """
                SELECT osm_id, osm_type, raw_tags, norm_fields
                FROM osm_entities
                WHERE schema_version = $1
                  AND norm_fields ? 'name'
                  AND COALESCE(text_embed_version, '') <> $2
                  AND (
                    $3::text IS NULL
                    OR (osm_type, osm_id) > ($3::text, $4::bigint)
                  )
                ORDER BY osm_type, osm_id
                LIMIT $5
                """,
                settings.schema_version,
                settings.text_embed_version,
                last_osm_type,
                last_osm_id,
                BATCH_SIZE,
            )
            if not rows:
                break
            for row in rows:
                last_osm_type = str(row["osm_type"])
                last_osm_id = int(row["osm_id"])
            texts = [
                serialize_entity_for_text(
                    _coerce_json_object(row["raw_tags"]),
                    _coerce_json_object(row["norm_fields"]),
                )
                for row in rows
            ]
            valid = [(row, text) for row, text in zip(rows, texts, strict=True) if text]
            if not valid:
                break
            embeddings = _encode_text_batch(
                active_encoder,
                [text for _, text in valid],
            )
            updates = [
                (
                    vector_literal([float(value) for value in embedding]),
                    settings.text_embed_version,
                    text,
                    row["osm_id"],
                    row["osm_type"],
                )
                for (row, text), embedding in zip(valid, embeddings, strict=True)
            ]
            async with connection.transaction():
                await connection.executemany(
                    """
                    UPDATE osm_entities
                    SET text_embedding = $1::vector,
                        text_embed_version = $2,
                        embed_text = $3,
                        updated_at = now()
                    WHERE osm_id = $4 AND osm_type = $5
                    """,
                    updates,
                )
            updated += len(updates)
            LOGGER.info("Text embeddings updated: %s", updated)
    finally:
        await connection.close()
    return updated


def main() -> None:
    """Run text embedding generation from the command line."""

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    asyncio.run(generate_text_embeddings())


if __name__ == "__main__":
    main()
