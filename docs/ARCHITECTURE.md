# OSM AI Mirror Architecture

## Overview

This prototype mirrors Maryland and Washington DC OpenStreetMap data into a local PostgreSQL/PostGIS/pgvector database, adds normalized tags, computes local semantic and spatial embeddings, and exposes attributed query tools through a REST-first FastAPI gateway wrapped by FastMCP.

## Phases

1. **Database:** `db/migrate.py` creates the target database when needed, enables `postgis` and `vector`, and applies `db/schema.sql` idempotently.
2. **Ingest:** `ingest/download.sh` downloads Geofabrik extracts, `ingest/merge.sh` merges them with osmium, and `ingest/load_raw.py` calls osm2pgsql flex output to populate raw tags and geometry.
3. **Normalization:** `normalize/run.py` processes covered tags into additive normalized fields. Raw tags remain unchanged.
4. **Embeddings:** `embed/generate_text.py` creates semantic vectors for named covered entities, and `embed/generate_geom.py` creates deterministic 256d H3 spatial vectors for all geometries.
5. **Gateway:** `gateway/server.py` exposes `search_places`, `search_places_by_geometry`, `get_entity`, `get_admin_hierarchy`, and `get_freshness` with OSM attribution on every response.

## Design Notes

- Vector HNSW indexes are intentionally created by separate scripts after embeddings exist, matching pgvector best practice and the PRD.
- The gateway is REST-first through FastAPI endpoints, then wrapped with FastMCP tools for Claude Desktop and other MCP clients.
- Geometry embeddings fall back to deterministic quantized cell ids if `h3` is unavailable in lightweight test environments. Production runs should install `h3`.
- Opening-hours parsing preserves the raw value in all cases. If the optional parser cannot parse a value, the record is marked `unparsed` instead of silently dropping the field.

## Known Limitations

- The repository provides scripts for real ingest, but tests use pure functions and mocked database boundaries; they do not download the Maryland/DC extract.
- `get_admin_hierarchy` depends on administrative boundary completeness in the imported OSM relations.
- `PROJECT.md` requests Python 3.12 while `AGENTS.md` requires Python 3.13.7. This implementation follows `AGENTS.md` for tooling and Docker.
- The text model downloads to a local sentence-transformers cache on first use; subsequent runs are offline if the cache is present.
