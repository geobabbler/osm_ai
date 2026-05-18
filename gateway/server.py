"""FastAPI and FastMCP gateway for OSM AI Mirror."""

# ruff: noqa: I001

from __future__ import annotations

from contextlib import AsyncExitStack, asynccontextmanager
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
import sys
from typing import Any, Literal

import asyncpg

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config import Settings, get_settings  # noqa: E402
from embed.generate_geom import encode_geometry, vector_literal  # noqa: E402
from embed.generate_text import load_model  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
from pydantic import BaseModel, Field, field_validator, model_validator  # noqa: E402

LOGGER = logging.getLogger(__name__)
SearchMode = Literal["semantic", "spatial", "hybrid", "spatial_similarity"]
SpatialRelation = Literal["within", "intersects", "near", "contains"]


def _coerce_json_object(value: Any) -> dict[str, Any]:
    """Coerce JSON-like values returned by asyncpg into dictionaries."""

    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            return parsed
    return {}


class SearchRequest(BaseModel):
    """REST request body for place search."""

    query: str = Field(min_length=0)
    lat: float = Field(ge=-90.0, le=90.0)
    lon: float = Field(ge=-180.0, le=180.0)
    radius_m: int = Field(default=1000, ge=0, le=100_000)
    limit: int = Field(default=10, ge=1, le=100)
    search_mode: SearchMode = "hybrid"


class EntityRequest(BaseModel):
    """REST request body for entity lookup."""

    osm_id: int
    osm_type: str

    @field_validator("osm_type")
    @classmethod
    def validate_osm_type(cls, value: str) -> str:
        """Validate supported OSM entity types."""

        if value not in {"node", "way", "relation"}:
            raise ValueError("osm_type must be node, way, or relation")
        return value


class PointRequest(BaseModel):
    """REST request body for coordinate tools."""

    lat: float = Field(ge=-90.0, le=90.0)
    lon: float = Field(ge=-180.0, le=180.0)


class GeometrySearchRequest(BaseModel):
    """REST request body for geometry-referenced search."""

    reference_osm_id: int
    reference_osm_type: str
    spatial_relation: SpatialRelation = "within"
    query: str = Field(default="", min_length=0)
    distance_m: int | None = Field(default=None, ge=0, le=100_000)
    limit: int = Field(default=10, ge=1, le=100)
    search_mode: SearchMode = "hybrid"

    @field_validator("reference_osm_type")
    @classmethod
    def validate_reference_osm_type(cls, value: str) -> str:
        """Validate supported OSM entity types."""

        if value not in {"node", "way", "relation"}:
            raise ValueError("reference_osm_type must be node, way, or relation")
        return value

    @model_validator(mode="after")
    def validate_distance_requirement(self) -> GeometrySearchRequest:
        """Require distance when using the `near` relation."""

        if self.spatial_relation == "near" and self.distance_m is None:
            raise ValueError("distance_m is required when spatial_relation is near")
        return self


class GatewayService:
    """Database-backed gateway service.

    Attributes:
        settings: Application configuration.
        pool: asyncpg connection pool.
        text_model: Lazy-loaded sentence-transformers model.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        """Initialize the gateway service.

        Args:
            settings: Optional settings override for tests.
        """

        self.settings = settings or get_settings()
        self.pool: asyncpg.Pool | None = None
        self.text_model: Any | None = None

    async def connect(self) -> None:
        """Create the database connection pool."""

        if self.pool is None:
            self.pool = await asyncpg.create_pool(
                self.settings.database_dsn,
                min_size=1,
                max_size=10,
            )

    async def close(self) -> None:
        """Close the database connection pool."""

        if self.pool is not None:
            await self.pool.close()
            self.pool = None

    def attribution(self) -> dict[str, str]:
        """Build the OSM attribution envelope.

        Returns:
            Attribution metadata required on every response.
        """

        return {
            "source": "OpenStreetMap contributors",
            "license": "ODbL 1.0",
            "license_url": "https://opendatacommons.org/licenses/odbl/",
            "schema_version": self.settings.schema_version,
            "text_embed_version": self.settings.text_embed_version,
            "geom_embed_version": self.settings.geom_embed_version,
        }

    def _encode_query(self, query: str) -> str:
        """Encode a semantic query for pgvector.

        Args:
            query: Search query text.

        Returns:
            pgvector literal.
        """

        if self.text_model is None:
            self.text_model = load_model()
        embedding = self.text_model.encode(
            [f"search_query: {query}"],
            normalize_embeddings=True,
        )[0]
        return vector_literal([float(value) for value in embedding])

    def _normalized_query(self, query: str) -> str:
        """Normalize a query string for lightweight lexical intent checks."""

        return " ".join(query.lower().split())

    def _validate_search_mode(self, search_mode: str) -> SearchMode:
        """Validate and narrow the configured search mode."""

        if search_mode not in {"semantic", "spatial", "hybrid", "spatial_similarity"}:
            raise ValueError(
                "search_mode must be semantic, spatial, hybrid, or spatial_similarity"
            )
        return search_mode

    async def search_places(
        self,
        query: str,
        lat: float,
        lon: float,
        radius_m: int = 1000,
        limit: int = 10,
        search_mode: SearchMode = "hybrid",
    ) -> list[dict[str, Any]]:
        """Search places by semantic, spatial, hybrid, or spatial-similarity ranking.

        Args:
            query: Natural language place query.
            lat: Search latitude.
            lon: Search longitude.
            radius_m: Hard spatial filter radius in meters.
            limit: Maximum result count.
            search_mode: Ranking mode.

        Returns:
            Attributed result dictionaries.
        """

        search_mode = self._validate_search_mode(search_mode)

        if self.pool is None:
            await self.connect()
        assert self.pool is not None

        geom_vector = (
            vector_literal(
                encode_geometry(lat, lon, self.settings.geom_embed_h3_resolutions)
            )
            if search_mode == "spatial_similarity"
            else None
        )
        normalized_query = self._normalized_query(query)
        query_vector = (
            self._encode_query(query) if search_mode in {"semantic", "hybrid"} else None
        )

        if search_mode == "semantic":
            sql = """
                WITH candidates AS (
                    SELECT *,
                           ST_Distance(
                               geometry::geography,
                               ST_SetSRID(ST_Point($2, $1), 4326)::geography
                           ) AS distance_m,
                           1 - (text_embedding <=> $4::vector) AS text_score
                    FROM osm_entities
                    WHERE text_embedding IS NOT NULL
                      AND ST_DWithin(
                          geometry::geography,
                          ST_SetSRID(ST_Point($2, $1), 4326)::geography,
                          $3
                      )
                )
                SELECT *,
                       NULL::double precision AS geom_score,
                       text_score AS combined_score
                FROM candidates
                ORDER BY text_score DESC, distance_m ASC
                LIMIT $5
            """
            args: tuple[Any, ...] = (lat, lon, radius_m, query_vector, limit)
        elif search_mode == "spatial":
            sql = """
                SELECT *,
                       ST_Distance(
                           geometry::geography,
                           ST_SetSRID(ST_Point($2, $1), 4326)::geography
                       ) AS distance_m,
                       NULL::double precision AS text_score,
                       NULL::double precision AS geom_score,
                       NULL::double precision AS combined_score
                FROM osm_entities
                WHERE geometry IS NOT NULL
                  AND ST_DWithin(
                      geometry::geography,
                      ST_SetSRID(ST_Point($2, $1), 4326)::geography,
                      $3
                  )
                ORDER BY distance_m ASC
                LIMIT $4
            """
            args = (lat, lon, radius_m, limit)
        elif search_mode == "hybrid":
            sql = """
                WITH candidates AS (
                    SELECT *,
                           ST_Distance(
                               geometry::geography,
                               ST_SetSRID(ST_Point($2, $1), 4326)::geography
                           ) AS distance_m,
                           1 - (text_embedding <=> $4::vector) AS text_score,
                           CASE
                               WHEN $5 LIKE '%coffee%'
                                 OR $5 LIKE '%cafe%'
                                 OR $5 LIKE '%espresso%'
                                 OR $5 LIKE '%latte%'
                                 OR $5 LIKE '%mocha%'
                                 OR $5 LIKE '%tea%'
                               THEN CASE
                                   WHEN raw_tags->>'amenity' = 'cafe' THEN 0.20
                                   WHEN raw_tags->>'cuisine' IN (
                                       'coffee_shop',
                                       'coffee shop'
                                   ) THEN 0.20
                                   WHEN norm_fields->>'subcategory' = 'cafe' THEN 0.20
                                   WHEN raw_tags->>'shop' IN (
                                       'convenience',
                                       'supermarket',
                                       'grocery'
                                   ) THEN -0.12
                                   WHEN raw_tags->>'amenity' = 'fuel' THEN -0.12
                                   ELSE 0.0
                               END
                               ELSE 0.0
                           END AS intent_score
                    FROM osm_entities
                    WHERE text_embedding IS NOT NULL
                      AND ST_DWithin(
                          geometry::geography,
                          ST_SetSRID(ST_Point($2, $1), 4326)::geography,
                          $3
                      )
                )
                SELECT *,
                       NULL::double precision AS geom_score,
                       (
                           0.75 * text_score
                           + 0.15 * CASE
                               WHEN $3 > 0
                                   THEN GREATEST(
                                       0.0,
                                       1.0 - (distance_m / $3::double precision)
                                   )
                               ELSE 1.0
                           END
                           + intent_score
                       ) AS combined_score
                FROM candidates
                ORDER BY combined_score DESC, distance_m ASC
                LIMIT $6
            """
            args = (lat, lon, radius_m, query_vector, normalized_query, limit)
        else:
            sql = """
                SELECT *,
                       ST_Distance(
                           geometry::geography,
                           ST_SetSRID(ST_Point($2, $1), 4326)::geography
                       ) AS distance_m,
                       NULL::double precision AS text_score,
                       1 - (geom_embedding <=> $4::vector) AS geom_score,
                       1 - (geom_embedding <=> $4::vector) AS combined_score
                FROM osm_entities
                WHERE geom_embedding IS NOT NULL
                  AND ST_DWithin(
                      geometry::geography,
                      ST_SetSRID(ST_Point($2, $1), 4326)::geography,
                      $3
                  )
                ORDER BY geom_embedding <=> $4::vector, distance_m ASC
                LIMIT $5
            """
            args = (lat, lon, radius_m, geom_vector, limit)

        rows = await self.pool.fetch(sql, *args)
        return [self._format_search_row(row) for row in rows]

    async def search_places_by_geometry(
        self,
        reference_osm_id: int,
        reference_osm_type: str,
        spatial_relation: SpatialRelation = "within",
        query: str = "",
        distance_m: int | None = None,
        limit: int = 10,
        search_mode: SearchMode = "hybrid",
    ) -> dict[str, Any]:
        """Search places using one mirrored geometry as the spatial frame.

        Args:
            reference_osm_id: OSM id of the reference feature.
            reference_osm_type: OSM type of the reference feature.
            spatial_relation: Spatial relation between results and reference geometry.
            query: Optional semantic query.
            distance_m: Required for `near`; ignored otherwise.
            limit: Maximum result count.
            search_mode: Ranking mode.

        Returns:
            Dictionary containing reference metadata and attributed results.

        Raises:
            KeyError: If the reference entity does not exist or has no geometry.
            ValueError: If the relation/mode combination is invalid.
        """

        search_mode = self._validate_search_mode(search_mode)
        if spatial_relation == "near" and distance_m is None:
            raise ValueError("distance_m is required when spatial_relation is near")

        if self.pool is None:
            await self.connect()
        assert self.pool is not None

        reference = await self.pool.fetchrow(
            """
            SELECT osm_id,
                   osm_type,
                   COALESCE(norm_fields->>'name', raw_tags->>'name') AS name,
                   ST_Y(ST_Centroid(geometry)) AS lat,
                   ST_X(ST_Centroid(geometry)) AS lon
            FROM osm_entities
            WHERE osm_id = $1
              AND osm_type = $2
              AND geometry IS NOT NULL
            """,
            reference_osm_id,
            reference_osm_type,
        )
        if reference is None:
            raise KeyError(
                f"Reference geometry not found: {reference_osm_type}/{reference_osm_id}"
            )

        normalized_query = self._normalized_query(query)
        query_vector = (
            self._encode_query(query) if search_mode in {"semantic", "hybrid"} else None
        )
        geom_vector = (
            vector_literal(
                encode_geometry(
                    float(reference["lat"]),
                    float(reference["lon"]),
                    self.settings.geom_embed_h3_resolutions,
                )
            )
            if search_mode == "spatial_similarity"
            else None
        )
        distance_literal = str(int(distance_m or 0))
        distance_score_sql = (
            "GREATEST("
            "0.0, "
            f"1.0 - (distance_m / {distance_literal}::double precision)"
            ")"
            if distance_m and distance_m > 0
            else "1.0"
        )

        predicate_sql = {
            "within": "ST_Within(e.geometry, r.geometry)",
            "intersects": "ST_Intersects(e.geometry, r.geometry)",
            "near": (
                "ST_DWithin("
                "e.geometry::geography, "
                "r.geometry::geography, "
                f"{distance_literal}"
                ")"
            ),
            "contains": "ST_Contains(e.geometry, r.geometry)",
        }[spatial_relation]

        if search_mode == "semantic":
            sql = f"""
                WITH reference AS (
                    SELECT geometry
                    FROM osm_entities
                    WHERE osm_id = $1 AND osm_type = $2
                ),
                candidates AS (
                    SELECT e.*,
                           ST_Distance(e.geometry::geography, r.geometry::geography)
                               AS distance_m,
                           1 - (text_embedding <=> $3::vector) AS text_score
                    FROM osm_entities e
                    CROSS JOIN reference r
                    WHERE e.geometry IS NOT NULL
                      AND text_embedding IS NOT NULL
                      AND NOT (e.osm_id = $1 AND e.osm_type = $2)
                      AND {predicate_sql}
                )
                SELECT *,
                       NULL::double precision AS geom_score,
                       text_score AS combined_score
                FROM candidates
                ORDER BY text_score DESC, distance_m ASC
                LIMIT $4
            """
            args: tuple[Any, ...] = (
                reference_osm_id,
                reference_osm_type,
                query_vector,
                limit,
            )
        elif search_mode == "spatial":
            sql = f"""
                WITH reference AS (
                    SELECT geometry
                    FROM osm_entities
                    WHERE osm_id = $1 AND osm_type = $2
                )
                SELECT e.*,
                       ST_Distance(e.geometry::geography, r.geometry::geography)
                           AS distance_m,
                       NULL::double precision AS text_score,
                       NULL::double precision AS geom_score,
                       NULL::double precision AS combined_score
                FROM osm_entities e
                CROSS JOIN reference r
                WHERE e.geometry IS NOT NULL
                  AND NOT (e.osm_id = $1 AND e.osm_type = $2)
                  AND {predicate_sql}
                ORDER BY distance_m ASC,
                         COALESCE(e.norm_fields->>'name', e.raw_tags->>'name', '') ASC
                LIMIT $3
            """
            args = (
                reference_osm_id,
                reference_osm_type,
                limit,
            )
        elif search_mode == "hybrid":
            sql = f"""
                WITH reference AS (
                    SELECT geometry
                    FROM osm_entities
                    WHERE osm_id = $1 AND osm_type = $2
                ),
                candidates AS (
                    SELECT e.*,
                           ST_Distance(e.geometry::geography, r.geometry::geography)
                               AS distance_m,
                           1 - (text_embedding <=> $3::vector) AS text_score,
                           CASE
                               WHEN $4 LIKE '%coffee%'
                                 OR $4 LIKE '%cafe%'
                                 OR $4 LIKE '%espresso%'
                                 OR $4 LIKE '%latte%'
                                 OR $4 LIKE '%mocha%'
                                 OR $4 LIKE '%tea%'
                               THEN CASE
                                   WHEN raw_tags->>'amenity' = 'cafe' THEN 0.20
                                   WHEN raw_tags->>'cuisine' IN (
                                       'coffee_shop',
                                       'coffee shop'
                                   ) THEN 0.20
                                   WHEN norm_fields->>'subcategory' = 'cafe' THEN 0.20
                                   WHEN raw_tags->>'shop' IN (
                                       'convenience',
                                       'supermarket',
                                       'grocery'
                                   ) THEN -0.12
                                   WHEN raw_tags->>'amenity' = 'fuel' THEN -0.12
                                   ELSE 0.0
                               END
                               ELSE 0.0
                           END AS intent_score
                    FROM osm_entities e
                    CROSS JOIN reference r
                    WHERE e.geometry IS NOT NULL
                      AND text_embedding IS NOT NULL
                      AND NOT (e.osm_id = $1 AND e.osm_type = $2)
                      AND {predicate_sql}
                )
                SELECT *,
                       NULL::double precision AS geom_score,
                       (
                           0.75 * text_score
                           + 0.15 * {distance_score_sql}
                           + intent_score
                       ) AS combined_score
                FROM candidates
                ORDER BY combined_score DESC, distance_m ASC
                LIMIT $5
            """
            args = (
                reference_osm_id,
                reference_osm_type,
                query_vector,
                normalized_query,
                limit,
            )
        else:
            sql = f"""
                WITH reference AS (
                    SELECT geometry
                    FROM osm_entities
                    WHERE osm_id = $1 AND osm_type = $2
                )
                SELECT e.*,
                       ST_Distance(e.geometry::geography, r.geometry::geography)
                           AS distance_m,
                       NULL::double precision AS text_score,
                       1 - (geom_embedding <=> $3::vector) AS geom_score,
                       1 - (geom_embedding <=> $3::vector) AS combined_score
                FROM osm_entities e
                CROSS JOIN reference r
                WHERE e.geometry IS NOT NULL
                  AND geom_embedding IS NOT NULL
                  AND NOT (e.osm_id = $1 AND e.osm_type = $2)
                  AND {predicate_sql}
                ORDER BY geom_embedding <=> $3::vector, distance_m ASC
                LIMIT $4
            """
            args = (
                reference_osm_id,
                reference_osm_type,
                geom_vector,
                limit,
            )

        rows = await self.pool.fetch(sql, *args)
        return {
            "reference": {
                "osm_id": reference["osm_id"],
                "osm_type": reference["osm_type"],
                "name": reference["name"],
            },
            "spatial_relation": spatial_relation,
            "search_mode": search_mode,
            "query": query,
            "distance_m": distance_m,
            "results": [self._format_search_row(row) for row in rows],
            "attribution": self.attribution(),
        }

    def _format_search_row(
        self, row: asyncpg.Record | dict[str, Any]
    ) -> dict[str, Any]:
        """Format a database row for search output."""

        data = dict(row)
        norm_fields = _coerce_json_object(data.get("norm_fields"))
        raw_tags = _coerce_json_object(data.get("raw_tags"))
        return {
            "osm_id": data["osm_id"],
            "osm_type": data["osm_type"],
            "name": norm_fields.get("name") or raw_tags.get("name"),
            "norm_category": data.get("norm_category"),
            "norm_fields": norm_fields,
            "address": norm_fields.get("address"),
            "distance_m": data.get("distance_m"),
            "text_score": data.get("text_score"),
            "geom_score": data.get("geom_score"),
            "combined_score": data.get("combined_score"),
            "raw_tags": raw_tags,
            "attribution": self.attribution(),
        }

    async def get_entity(self, osm_id: int, osm_type: str) -> dict[str, Any]:
        """Return full structured detail for one OSM entity."""

        if self.pool is None:
            await self.connect()
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            SELECT osm_id, osm_type, raw_tags, norm_category, norm_fields,
                   norm_confidence, covered_tags, uncovered_tags, schema_version,
                   ST_AsGeoJSON(geometry)::json AS geometry, embed_text,
                   text_embed_version, geom_embed_version, updated_at
            FROM osm_entities
            WHERE osm_id = $1 AND osm_type = $2
            """,
            osm_id,
            osm_type,
        )
        if row is None:
            raise KeyError(f"OSM entity not found: {osm_type}/{osm_id}")
        data = dict(row)
        data["raw_tags"] = _coerce_json_object(data.get("raw_tags"))
        data["norm_fields"] = _coerce_json_object(data.get("norm_fields"))
        data["attribution"] = self.attribution()
        return data

    async def get_admin_hierarchy(self, lat: float, lon: float) -> dict[str, Any]:
        """Return containing administrative boundaries for a point."""

        if self.pool is None:
            await self.connect()
        assert self.pool is not None
        rows = await self.pool.fetch(
            """
            SELECT osm_id,
                   raw_tags->>'name' AS name,
                   raw_tags->>'admin_level' AS admin_level
            FROM osm_entities
            WHERE osm_type = 'relation'
              AND raw_tags->>'boundary' = 'administrative'
              AND ST_Contains(geometry, ST_SetSRID(ST_Point($2, $1), 4326))
            ORDER BY NULLIF(raw_tags->>'admin_level', '')::int NULLS LAST
            """,
            lat,
            lon,
        )
        return {
            "hierarchy": [dict(row) for row in rows],
            "attribution": self.attribution(),
        }

    async def get_freshness(self) -> dict[str, Any]:
        """Return data and embedding freshness metadata."""

        if self.pool is None:
            await self.connect()
        assert self.pool is not None
        row = await self.pool.fetchrow(
            """
            SELECT COUNT(*) AS entity_count,
                   COUNT(text_embedding) AS text_embedded_count,
                   COUNT(geom_embedding) AS geom_embedded_count
            FROM osm_entities
            """
        )
        return {
            "schema_version": self.settings.schema_version,
            "text_embed_version": self.settings.text_embed_version,
            "geom_embed_version": self.settings.geom_embed_version,
            "entity_count": row["entity_count"],
            "text_embedded_count": row["text_embedded_count"],
            "geom_embedded_count": row["geom_embedded_count"],
            "data_timestamp": self.settings.data_timestamp,
            "server_timestamp": datetime.now(UTC).isoformat(),
            "attribution": self.attribution(),
        }


service = GatewayService()


def build_mcp() -> Any:
    """Build the FastMCP wrapper around the REST-first service.

    Returns:
        Configured FastMCP server.

    Raises:
        ImportError: If FastMCP is not installed.
    """

    from fastmcp import FastMCP

    mcp = FastMCP("OSM AI Mirror")

    @mcp.tool
    async def search_places(
        query: str,
        lat: float,
        lon: float,
        radius_m: int = 1000,
        limit: int = 10,
        search_mode: str = "hybrid",
    ) -> list[dict[str, Any]]:
        """Search OSM places with semantic, spatial, hybrid, or similarity ranking."""

        return await service.search_places(
            query,
            lat,
            lon,
            radius_m,
            limit,
            search_mode,  # type: ignore[arg-type]
        )

    @mcp.tool
    async def search_places_by_geometry(
        reference_osm_id: int,
        reference_osm_type: str,
        spatial_relation: str = "within",
        query: str = "",
        distance_m: int | None = None,
        limit: int = 10,
        search_mode: str = "hybrid",
    ) -> dict[str, Any]:
        """Search OSM places using one mirrored geometry as the spatial frame."""

        if spatial_relation not in {"within", "intersects", "near", "contains"}:
            raise ValueError(
                "spatial_relation must be within, intersects, near, or contains"
            )
        return await service.search_places_by_geometry(
            reference_osm_id=reference_osm_id,
            reference_osm_type=reference_osm_type,
            spatial_relation=spatial_relation,  # type: ignore[arg-type]
            query=query,
            distance_m=distance_m,
            limit=limit,
            search_mode=search_mode,  # type: ignore[arg-type]
        )

    @mcp.tool
    async def get_entity(osm_id: int, osm_type: str) -> dict[str, Any]:
        """Fetch full OSM entity details."""

        return await service.get_entity(osm_id, osm_type)

    @mcp.tool
    async def get_admin_hierarchy(lat: float, lon: float) -> dict[str, Any]:
        """Fetch containing administrative hierarchy."""

        return await service.get_admin_hierarchy(lat, lon)

    @mcp.tool
    async def get_freshness() -> dict[str, Any]:
        """Fetch data and embedding freshness metadata."""

        return await service.get_freshness()

    return mcp


mcp_app = build_mcp().http_app(path="/", transport="streamable-http")


@asynccontextmanager
async def app_lifespan(_: FastAPI) -> Any:
    """Run the FastAPI and mounted FastMCP lifespans together."""

    async with AsyncExitStack() as stack:
        await service.connect()
        stack.push_async_callback(service.close)
        await stack.enter_async_context(mcp_app.lifespan(None))
        yield


app = FastAPI(
    title="OSM AI Mirror Gateway",
    version="0.1.0",
    lifespan=app_lifespan,
)


@app.post("/search_places")
async def search_places_endpoint(request: SearchRequest) -> list[dict[str, Any]]:
    """REST endpoint for `search_places`."""

    return await service.search_places(**request.model_dump())


@app.post("/search_places_by_geometry")
async def search_places_by_geometry_endpoint(
    request: GeometrySearchRequest,
) -> dict[str, Any]:
    """REST endpoint for `search_places_by_geometry`."""

    try:
        return await service.search_places_by_geometry(**request.model_dump())
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/get_entity")
async def get_entity_endpoint(request: EntityRequest) -> dict[str, Any]:
    """REST endpoint for `get_entity`."""

    try:
        return await service.get_entity(request.osm_id, request.osm_type)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/get_admin_hierarchy")
async def get_admin_hierarchy_endpoint(request: PointRequest) -> dict[str, Any]:
    """REST endpoint for `get_admin_hierarchy`."""

    return await service.get_admin_hierarchy(request.lat, request.lon)


@app.get("/get_freshness")
async def get_freshness_endpoint() -> dict[str, Any]:
    """REST endpoint for `get_freshness`."""

    return await service.get_freshness()


app.mount("/mcp", mcp_app)


def main() -> None:
    """Run the REST API and mounted FastMCP streamable HTTP server."""

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings = get_settings()
    import uvicorn

    uvicorn.run(
        app,
        host=settings.gateway_host,
        port=settings.gateway_port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
