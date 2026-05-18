"""Tests for gateway response formatting and service behavior."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import gateway.server as gateway_server
import pytest
from gateway.server import GatewayService


class FakePool:
    """Small asyncpg-like fake for gateway tests."""

    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        """Store rows returned by fetch/fetchrow."""

        self.rows = rows or []
        self.last_sql = ""
        self.last_args: tuple[Any, ...] = ()
        self.closed = False

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        """Return preconfigured rows while recording the query."""

        self.last_sql = sql
        self.last_args = args
        return self.rows

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        """Return the first preconfigured row."""

        self.last_sql = sql
        self.last_args = args
        return self.rows[0] if self.rows else None

    async def close(self) -> None:
        """Record that the fake pool was closed."""

        self.closed = True


def make_service(rows: list[dict[str, Any]] | None = None) -> Any:
    """Create a service with a fake pool and lightweight settings."""

    service: Any = GatewayService.__new__(GatewayService)
    service.settings = SimpleNamespace(
        schema_version="v0.1",
        text_embed_version="nomic-embed-text-v1.5-schema-v0.1",
        geom_embed_version="h3-multires-r3-r8-256d-schema-v0.1",
        geom_embed_h3_resolutions=(3, 4, 5, 6, 7, 8),
        data_timestamp="2026-05-01",
    )
    service.pool = FakePool(rows)
    service.text_model = None
    return service


def test_attribution_contains_required_metadata() -> None:
    """Attribution envelope is complete."""

    attribution = make_service().attribution()
    assert attribution["source"] == "OpenStreetMap contributors"
    assert attribution["license"] == "ODbL 1.0"
    assert attribution["schema_version"] == "v0.1"


def test_entity_request_rejects_bad_osm_type() -> None:
    """Bad OSM types fail validation before database access."""

    with pytest.raises(ValueError):
        gateway_server.EntityRequest(osm_id=1, osm_type="building")


def test_geometry_search_request_requires_distance_for_near() -> None:
    """Near geometry searches must include an explicit distance."""

    with pytest.raises(ValueError):
        gateway_server.GeometrySearchRequest(
            reference_osm_id=1,
            reference_osm_type="relation",
            spatial_relation="near",
        )


def test_encode_query_uses_cached_model() -> None:
    """Semantic query encoding is converted to a pgvector literal."""

    class DummyModel:
        """Small sentence-transformers stand-in."""

        def encode(
            self,
            sentences: list[str],
            normalize_embeddings: bool,
        ) -> list[list[float]]:
            """Return a deterministic embedding."""

            assert sentences == ["search_query: coffee"]
            assert normalize_embeddings is True
            return [[0.1, 0.2]]

    service = make_service()
    service.text_model = DummyModel()
    assert service._encode_query("coffee") == "[0.10000000,0.20000000]"


@pytest.mark.asyncio
async def test_connect_and_close_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    """Connection lifecycle delegates to asyncpg."""

    pool = FakePool([])

    async def fake_create_pool(*args: Any, **kwargs: Any) -> FakePool:
        """Return a fake pool."""

        assert kwargs["min_size"] == 1
        assert kwargs["max_size"] == 10
        return pool

    service = make_service()
    service.pool = None
    service.settings.database_dsn = "postgresql://example"
    monkeypatch.setattr(
        cast(Any, gateway_server).asyncpg, "create_pool", fake_create_pool
    )
    await service.connect()
    await service.close()
    assert pool.closed is True
    assert service.pool is None


@pytest.mark.asyncio
async def test_get_entity_adds_attribution() -> None:
    """Entity detail responses include attribution."""

    service = make_service(
        [
            {
                "osm_id": 1,
                "osm_type": "node",
                "raw_tags": {"name": "Example"},
                "norm_fields": {"name": "Example"},
            }
        ]
    )
    result = await service.get_entity(1, "node")
    assert result["attribution"]["license"] == "ODbL 1.0"


@pytest.mark.asyncio
async def test_get_entity_unknown_raises_key_error() -> None:
    """Unknown entities fail loudly."""

    service = make_service([])
    with pytest.raises(KeyError):
        await service.get_entity(999, "node")


@pytest.mark.asyncio
async def test_search_spatial_mode_ignores_text_query() -> None:
    """Spatial search uses true distance ordering without vector ranking."""

    rows = [
        {
            "osm_id": 1,
            "osm_type": "node",
            "raw_tags": {"name": "Example"},
            "norm_fields": {"name": "Example"},
            "distance_m": 5.0,
            "text_score": None,
            "geom_score": 0.9,
            "combined_score": 0.9,
        }
    ]
    service = make_service(rows)
    result = await service.search_places("ignored", 38.9, -77.0, search_mode="spatial")
    pool = cast(FakePool, service.pool)
    assert result[0]["name"] == "Example"
    assert result[0]["attribution"]["source"] == "OpenStreetMap contributors"
    assert "ORDER BY distance_m ASC" in pool.last_sql
    assert "geom_embedding" not in pool.last_sql


@pytest.mark.asyncio
async def test_search_semantic_mode_uses_text_ranking() -> None:
    """Semantic search applies text vector ranking."""

    service = make_service([])
    service._encode_query = lambda query: "[0.1,0.2]"
    await service.search_places("coffee", 38.9, -77.0, search_mode="semantic")
    pool = cast(FakePool, service.pool)
    assert "text_embedding" in pool.last_sql
    assert pool.last_args[3] == "[0.1,0.2]"


@pytest.mark.asyncio
async def test_search_hybrid_mode_combines_scores() -> None:
    """Hybrid search blends semantic score, distance, and tag-aware intent."""

    service = make_service([])
    service._encode_query = lambda query: "[0.1,0.2]"
    await service.search_places("coffee", 38.9, -77.0, search_mode="hybrid")
    pool = cast(FakePool, service.pool)
    assert "0.75" in pool.last_sql
    assert "distance_m / $3::double precision" in pool.last_sql
    assert "raw_tags->>'amenity' = 'cafe'" in pool.last_sql
    assert pool.last_args[4] == "coffee"
    assert "geom_embedding" not in pool.last_sql


@pytest.mark.asyncio
async def test_search_spatial_similarity_mode_uses_geometry_vectors() -> None:
    """Spatial-similarity search uses geometry embeddings explicitly."""

    service = make_service([])
    await service.search_places(
        "ignored",
        38.9,
        -77.0,
        search_mode="spatial_similarity",
    )
    pool = cast(FakePool, service.pool)
    assert "geom_embedding" in pool.last_sql


@pytest.mark.asyncio
async def test_search_places_by_geometry_within_uses_reference_geometry() -> None:
    """Geometry-referenced search uses the selected mirror geometry as a frame."""

    rows = [
        {
            "osm_id": 2,
            "osm_type": "node",
            "raw_tags": {"name": "Cafe Example"},
            "norm_fields": {"name": "Cafe Example"},
            "distance_m": 0.0,
            "text_score": 0.9,
            "geom_score": None,
            "combined_score": 0.95,
        }
    ]
    service = make_service(rows)

    async def fake_fetchrow(sql: str, *args: Any) -> dict[str, Any] | None:
        pool = cast(FakePool, service.pool)
        pool.last_sql = sql
        pool.last_args = args
        return {
            "osm_id": 936331,
            "osm_type": "relation",
            "name": "Saint Mary's County",
            "lat": 38.2918,
            "lon": -76.6358,
        }

    cast(FakePool, service.pool).fetchrow = fake_fetchrow  # type: ignore[method-assign]
    service._encode_query = lambda query: "[0.1,0.2]"
    result = await service.search_places_by_geometry(
        reference_osm_id=936331,
        reference_osm_type="relation",
        spatial_relation="within",
        query="coffee shop",
        search_mode="hybrid",
    )
    pool = cast(FakePool, service.pool)
    assert result["reference"]["name"] == "Saint Mary's County"
    assert result["results"][0]["name"] == "Cafe Example"
    assert "ST_Within(e.geometry, r.geometry)" in pool.last_sql
    assert pool.last_args[0] == 936331
    assert pool.last_args[1] == "relation"
    assert pool.last_args[3] == "coffee shop"


@pytest.mark.asyncio
async def test_search_places_by_geometry_near_uses_distance_predicate() -> None:
    """Near geometry searches compile to ST_DWithin against the reference geometry."""

    service = make_service([])

    async def fake_fetchrow(sql: str, *args: Any) -> dict[str, Any] | None:
        return {
            "osm_id": 1,
            "osm_type": "way",
            "name": "Reference",
            "lat": 38.9,
            "lon": -77.0,
        }

    cast(FakePool, service.pool).fetchrow = fake_fetchrow  # type: ignore[method-assign]
    await service.search_places_by_geometry(
        reference_osm_id=1,
        reference_osm_type="way",
        spatial_relation="near",
        distance_m=500,
        search_mode="spatial",
    )
    pool = cast(FakePool, service.pool)
    assert (
        "ST_DWithin(e.geometry::geography, r.geometry::geography, 500)" in pool.last_sql
    )


@pytest.mark.asyncio
async def test_search_places_by_geometry_missing_reference_raises_key_error() -> None:
    """Missing reference geometries fail loudly."""

    service = make_service([])

    async def fake_fetchrow(sql: str, *args: Any) -> dict[str, Any] | None:
        return None

    cast(FakePool, service.pool).fetchrow = fake_fetchrow  # type: ignore[method-assign]
    with pytest.raises(KeyError):
        await service.search_places_by_geometry(
            reference_osm_id=1,
            reference_osm_type="relation",
        )


@pytest.mark.asyncio
async def test_get_admin_hierarchy_adds_attribution() -> None:
    """Admin hierarchy responses include attribution."""

    service = make_service(
        [{"osm_id": 1, "name": "District of Columbia", "admin_level": "4"}]
    )
    result = await service.get_admin_hierarchy(38.9, -77.0)
    assert result["hierarchy"][0]["name"] == "District of Columbia"
    assert result["attribution"]["license"] == "ODbL 1.0"


@pytest.mark.asyncio
async def test_get_freshness_counts_and_versions() -> None:
    """Freshness response includes counts and version strings."""

    service = make_service(
        [{"entity_count": 10, "text_embedded_count": 4, "geom_embedded_count": 9}]
    )
    result = await service.get_freshness()
    assert result["entity_count"] == 10
    assert result["text_embed_version"] == "nomic-embed-text-v1.5-schema-v0.1"
    assert result["attribution"]["geom_embed_version"] == result["geom_embed_version"]
