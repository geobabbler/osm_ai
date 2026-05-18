"""Tests for embedding helpers."""

from __future__ import annotations

import math
from typing import Any, cast

import embed.generate_geom as generate_geom
import pytest
from embed.build_text import serialize_entity_for_text
from embed.generate_geom import encode_geometry


def cosine(a_values: list[float], b_values: list[float]) -> float:
    """Compute cosine similarity for tests."""

    return sum(a * b for a, b in zip(a_values, b_values, strict=True))


def test_serialize_entity_requires_name() -> None:
    """Unnamed entities are excluded from text embeddings."""

    assert (
        serialize_entity_for_text({"amenity": "cafe"}, {"category": "amenity"}) is None
    )


def test_serialize_entity_includes_address_and_uncovered_tags() -> None:
    """Embedding text includes core normalized fields and top uncovered tags."""

    text = serialize_entity_for_text(
        {"name": "Example Coffee", "amenity": "cafe", "wifi": "yes"},
        {
            "name": "Example Coffee",
            "category": "amenity",
            "address": {"city": "Bethesda", "state": "MD"},
        },
    )
    assert text is not None
    assert "Example Coffee" in text
    assert "Bethesda MD" in text
    assert "wifi: yes" in text


def test_geometry_embedding_shape_and_normalization() -> None:
    """Geometry embeddings are 256-dimensional and L2-normalized."""

    embedding = encode_geometry(38.8893, -77.0502)
    assert len(embedding) == 256
    assert math.isclose(math.sqrt(sum(value * value for value in embedding)), 1.0)


def test_geometry_embedding_rejects_invalid_coordinate() -> None:
    """Invalid WGS84 coordinates raise an explicit error."""

    with pytest.raises(ValueError):
        encode_geometry(100.0, -77.0502)


def test_geometry_embedding_rejects_wrong_dimension() -> None:
    """Unexpected resolution counts raise an explicit dimension error."""

    with pytest.raises(ValueError):
        encode_geometry(38.8893, -77.0502, resolutions=(3,))


def test_vector_literal_formats_pgvector_input() -> None:
    """Vector literals are formatted for pgvector."""

    assert generate_geom.vector_literal([0.1, 0.2]) == "[0.10000000,0.20000000]"


def test_geometry_embedding_is_deterministic() -> None:
    """The same coordinate produces the same embedding."""

    first = encode_geometry(38.8893, -77.0502)
    second = encode_geometry(38.8893, -77.0502)
    assert first == second


def test_geometry_embedding_proximity_signal() -> None:
    """Nearby coordinates are more similar than distant coordinates."""

    origin = encode_geometry(38.8893, -77.0502)
    nearby = encode_geometry(38.8894, -77.0503)
    distant = encode_geometry(39.2904, -76.6122)
    assert cosine(origin, nearby) > cosine(origin, distant)


@pytest.mark.asyncio
async def test_generate_geometry_embeddings_updates_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Geometry embedding runner writes versioned vectors in batches."""

    class FakeTransaction:
        """Async context manager for fake transactions."""

        async def __aenter__(self) -> None:
            """Enter transaction."""

        async def __aexit__(self, *args: object) -> None:
            """Exit transaction."""

    class FakeConnection:
        """Small asyncpg connection stand-in."""

        def __init__(self) -> None:
            """Initialize fake query state."""

            self.fetches = 0
            self.executed: list[tuple[object, ...]] = []
            self.closed = False

        async def fetch(self, *args: object) -> list[dict[str, object]]:
            """Return one row, then stop."""

            self.fetches += 1
            if self.fetches == 1:
                return [{"osm_id": 1, "osm_type": "node", "lat": 38.9, "lon": -77.0}]
            return []

        def transaction(self) -> FakeTransaction:
            """Return fake transaction manager."""

            return FakeTransaction()

        async def execute(self, *args: object) -> None:
            """Record update arguments."""

            self.executed.append(args)

        async def close(self) -> None:
            """Record close."""

            self.closed = True

    connection = FakeConnection()
    settings = type(
        "Settings",
        (),
        {
            "database_dsn": "postgresql://example",
            "geom_embed_version": "geom-v1",
            "geom_embed_h3_resolutions": (3, 4, 5, 6, 7, 8),
        },
    )()

    async def fake_connect(dsn: str) -> FakeConnection:
        """Return the fake connection."""

        assert dsn == "postgresql://example"
        return connection

    monkeypatch.setattr(generate_geom, "get_settings", lambda: settings)
    monkeypatch.setattr(cast(Any, generate_geom).asyncpg, "connect", fake_connect)
    updated = await generate_geom.generate_geometry_embeddings()
    assert updated == 1
    assert connection.closed is True
    assert connection.executed[0][3] == 1
