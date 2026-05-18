# OSM AI Mirror — Prototype PRD
**Scope:** Maryland / Washington DC  
**Target:** Codex implementation  
**Status:** Draft 
**Last updated:** May 2026

---

## Overview

This document is a phased product requirements document (PRD) for building the OSM AI Mirror prototype scoped to Maryland and Washington DC. It is structured for use with Claude Code and describes what to build, in what order, with enough technical specificity that each phase can be implemented and tested independently before the next begins.

The prototype validates the full stack — data ingest, normalization, embedding, and MCP gateway — against real OSM data at a manageable scale. It does **not** implement continuous change feed ingestion; data is loaded from a static Geofabrik point-in-time extract.

---

## Guiding Principles

- **Each phase must be independently testable.** A phase is not complete until its outputs can be verified without running the next phase.
- **Raw data is never mutated.** Normalization is additive. Original OSM tag values are always preserved.
- **Attribution is non-negotiable.** Every query response at every layer must carry OSM attribution and license metadata.
- **Schema versioning from day one.** Normalization schema and embedding model versions are tracked explicitly from the first data load.
- **Fail loudly.** Prefer explicit errors over silent degradation. Stale embeddings, uncovered tags, and low-confidence normalizations must be surfaced, not hidden.

---

## Technical Stack

| Component | Choice | Rationale |
|---|---|---|
| Language | Python 3.12 | FastMCP ecosystem; asyncpg; strong OSM tooling |
| Database | PostgreSQL 18 | PostGIS + pgvector extensions; single instance for prototype |
| Spatial extension | PostGIS 3.6.2 | ST_DWithin, GIST indexes, geometry storage |
| Vector extension | pgvector 0.8.1 | HNSW indexes, cosine similarity search |
| OSM ingest | osm2pgsql | Standard, well-tested PBF import tool |
| MCP gateway | FastMCP | Streamable HTTP transport; built-in dev server |
| Semantic embedding | `nomic-embed-text` via `sentence-transformers` (768d) | Open-source; runs locally; no external API dependency |
| Geometry embedding | H3 multi-resolution spatial encoding (256d) | Deterministic; no model required; captures spatial context at multiple scales |
| Infra | Local machine (dev) | PostgreSQL 18 installed natively; no containers required for development |
| Containerization | Docker (deployment only) | Dockerfiles provided for future deployment; not used during local development |

---

## Data Source

- **Extract:** Geofabrik Maryland + DC combined PBF  
- **URL:** `https://download.geofabrik.de/north-america/us/`  
- **Files:** `maryland-latest.osm.pbf` + `district-of-columbia-latest.osm.pbf`  
- **Expected size:** ~200–300 MB combined  
- **Expected PostGIS footprint:** ~15–20 GB including indexes  

---

## Entity Model

The core database table holds both tracks (raw and normalized) for every OSM entity:

```sql
CREATE TABLE osm_entities (
    osm_id          BIGINT,
    osm_type        TEXT,           -- 'node' | 'way' | 'relation'
    raw_tags        JSONB,          -- full original OSM tags, never modified
    norm_category   TEXT,           -- canonical category if covered by schema
    norm_fields     JSONB,          -- normalized field values
    norm_confidence FLOAT,          -- confidence score (0.0–1.0), NULL if uncovered
    covered_tags    TEXT[],         -- which tags were normalized
    uncovered_tags  TEXT[],         -- tags passed through as raw
    schema_version  TEXT,           -- normalization schema version at write time
    geometry            GEOMETRY(Geometry, 4326),
    text_embedding      VECTOR(768),    -- NULL until text embedding phase runs
    text_embed_version  TEXT,           -- model name + schema version string
    embed_text          TEXT,           -- serialized text that was embedded (for inspection)
    geom_embedding      VECTOR(256),    -- NULL until geometry embedding phase runs
    geom_embed_version  TEXT,           -- encoding method + schema version string
    updated_at          TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (osm_id, osm_type)
);

-- Spatial index
CREATE INDEX idx_osm_entities_geometry ON osm_entities USING GIST (geometry);

-- Text HNSW index (created after text embeddings are populated)
CREATE INDEX idx_osm_entities_text_embedding ON osm_entities
    USING hnsw (text_embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

-- Geometry HNSW index (created after geometry embeddings are populated)
CREATE INDEX idx_osm_entities_geom_embedding ON osm_entities
    USING hnsw (geom_embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

-- Category filter index
CREATE INDEX idx_osm_entities_category ON osm_entities (norm_category);
```

---

## Normalization Schema v0.1

The initial schema targets the tag categories most relevant to AI use cases in this region. All other tags pass through as raw.

**Schema version string:** `v0.1`

| OSM Tag | Normalized Fields | Notes |
|---|---|---|
| `amenity` | `category`, `subcategory` | Highest-value single tag |
| `shop` | `category`, `subcategory` | Dense in Maryland suburbs |
| `office` | `category` | Important for DC |
| `tourism` | `category` | Well-represented in DC |
| `historic` | `category` | DC-specific value |
| `leisure` | `category` | Parks throughout |
| `addr:housenumber`, `addr:street`, `addr:city`, `addr:state`, `addr:postcode` | `address` (composite object) | Address grounding |
| `name` | `name` | Canonical name |
| `name:*` | `names` (language map) | Multilingual variants |
| `opening_hours` | `opening_hours_parsed` | Raw string + structured parse attempt |

**Entity selection criteria for text embedding:** An entity is eligible for text embedding if it has at least one covered tag AND a non-null `name` field. Unnamed geometry nodes are excluded.

**Entity selection criteria for geometry embedding:** Any entity with a non-null geometry is eligible, including unnamed nodes. Geometry embeddings are computed from the entity's representative point (actual coordinates for nodes; ST_Centroid for ways and relations).

---

## Phases

---

### Phase 1 — Infrastructure and Database Setup

**Goal:** A locally running PostgreSQL 18 instance with PostGIS and pgvector installed, schema applied, and connection verified. Dockerfiles are produced for future deployment but are not used during development.

**Deliverables:**

1. `db/schema.sql` — complete DDL for the `osm_entities` table and all indexes except the HNSW vector index (deferred until embeddings are populated in Phase 4)

2. `db/migrate.py` — setup and migration runner that:
   - Reads connection details from `.env` (via `python-dotenv`)
   - Connects to the PostgreSQL server using the `postgres` maintenance database if the target database does not yet exist
   - Creates the target database if absent, then enables `postgis` and `vector` extensions
   - Applies `schema.sql` and records applied migrations in a `schema_migrations` table
   - Safe to re-run: skips already-applied migrations and skips database/extension creation if already present

3. `config.py` — central configuration module reading from environment variables:
   - DB connection string
   - Embedding model name and version
   - Schema version string
   - API key for embedding provider

4. `.env.example` — documented template of all required environment variables with placeholder values

5. `docker/Dockerfile` — Dockerfile for the application (gateway + pipeline scripts), for deployment use only

6. `docker/Dockerfile.db` — Dockerfile for PostgreSQL 18 with PostGIS 3.6.2 and pgvector 0.8.1 pre-installed, for deployment use only. Not used in local development but documents the exact extension versions required.

7. `README.md` — setup instructions covering:
   - Local PostgreSQL 18 installation (extensions are created automatically by `migrate.py`)
   - Copying `.env.example` to `.env` and filling in localhost connection details
   - Running `python db/migrate.py` to create the database, enable extensions, and apply schema

**Acceptance criteria:**
- Running `python db/migrate.py` against a fresh PostgreSQL 18 server with no pre-existing database creates the database, enables extensions, and applies the schema without errors
- Re-running `python db/migrate.py` on an already-configured instance completes without errors or duplicate side effects
- `psql` connection succeeds and `\d osm_entities` shows the correct table structure
- `SELECT PostGIS_Full_Version()` confirms PostGIS 3.6.2 and `SELECT pgvector_version()` confirms 0.8.1
- Both Dockerfiles build successfully (`docker build`) even though they are not run during development

---

### Phase 2 — OSM Data Ingest

**Goal:** Maryland + DC PBF data loaded into PostGIS, with raw tags preserved in the `raw_tags` JSONB column.

**Deliverables:**

1. `ingest/download.sh` — shell script to download Maryland and DC PBFs from Geofabrik with checksum verification

2. `ingest/merge.sh` — shell script to merge the two PBF files using `osmium merge` (or equivalent) into a single `maryland-dc.osm.pbf`

3. `ingest/load_raw.py` — Python script that:
   - Runs `osm2pgsql` in flex output mode against the merged PBF
   - Uses a Lua flex config (`ingest/osm2pgsql.lua`) that writes all tagged entities (nodes, ways, relations with at least one non-geometric tag) into the `osm_entities` table
   - Populates: `osm_id`, `osm_type`, `raw_tags`, `geometry`, `updated_at`
   - Leaves normalization columns (`norm_*`, `covered_tags`, `uncovered_tags`, `schema_version`) NULL at this stage
   - Logs entity counts by type on completion

4. `ingest/osm2pgsql.lua` — flex output config targeting the `osm_entities` table

**Acceptance criteria:**
- Load completes without errors on the Maryland + DC extract
- `SELECT COUNT(*) FROM osm_entities` returns a non-zero count
- `SELECT COUNT(*) FROM osm_entities WHERE raw_tags ? 'name'` returns entities with names
- Spot-check: query for the Lincoln Memorial by `osm_id` returns correct raw tags
- `raw_tags` column contains valid JSONB for sampled rows

---

### Phase 3 — Normalization

**Goal:** All entities with covered tags are normalized and written back to the normalization columns. Schema version is recorded on every row.

**Deliverables:**

1. `normalize/schema.py` — defines the normalization schema as a Python data structure:
   - Maps covered tag keys to normalizer functions
   - Exports `SCHEMA_VERSION = "v0.1"`
   - Each normalizer returns `(normalized_value, confidence_score)` tuple

2. `normalize/normalizers.py` — normalizer implementations for each covered tag category:
   - `normalize_amenity(value)` → canonical category/subcategory
   - `normalize_shop(value)` → canonical category
   - `normalize_address(tags)` → composite address object
   - `normalize_opening_hours(value)` → uses the `osm-opening-hours` Python library to parse OSM opening hours strings into structured intervals. Graceful fallback strategy:
     - **Full parse success**: structured intervals stored in `norm_fields.opening_hours_parsed`; confidence 1.0
     - **Partial parse** (library raises a recoverable error): store whatever intervals were parsed before the error; flag `norm_fields.opening_hours_parse_status` as `partial`; confidence 0.5
     - **Full parse failure**: raw string preserved in `norm_fields.opening_hours_raw` only; flag status as `unparsed`; confidence 0.0
     - In all cases the original raw string is always preserved alongside any parsed output
   - `normalize_name(tags)` → canonical name + multilingual map from `name:*` keys

3. `normalize/run.py` — batch normalization runner:
   - Processes all entities with at least one covered tag
   - Updates `norm_category`, `norm_fields`, `norm_confidence`, `covered_tags`, `uncovered_tags`, `schema_version`
   - Runs in batches of 1,000 rows using asyncpg
   - Logs progress, row counts, and per-category coverage statistics on completion
   - Idempotent: safe to re-run; re-normalizes all rows regardless of prior state

4. `normalize/audit.py` — post-normalization audit report:
   - Entities by `norm_category`
   - Confidence score distribution
   - Tags appearing in `uncovered_tags` most frequently (top 20) — informs future schema expansion
   - Outputs a JSON summary to `normalize/audit_output.json`

**Acceptance criteria:**
- `python normalize/run.py` completes without errors
- `SELECT COUNT(*) FROM osm_entities WHERE schema_version = 'v0.1'` matches expected count of covered entities
- `SELECT COUNT(*) FROM osm_entities WHERE norm_category IS NULL AND schema_version IS NOT NULL` returns 0
- Audit report shows Lincoln Memorial normalized to `tourism/attraction` with confidence 1.0
- Spot-check: a coffee shop in Bethesda shows `amenity/cafe` with correct address components

---

### Phase 4 — Embeddings

**Goal:** All eligible entities have both a text (semantic) embedding and a geometry (spatial) embedding generated, stored, and indexed. Both HNSW indexes are created. All embedding computation runs locally with no external API dependency.

#### Text Embeddings

**Model:** `nomic-embed-text` via the `sentence-transformers` library (768-dimensional output).  
**Version string format:** `nomic-embed-text-v1.5-schema-v0.1`

**Deliverables:**

1. `embed/build_text.py` — entity-to-text serializer:
   - Produces a natural-language string for each eligible entity (must have `name` + at least one covered tag)
   - Format: `"{name}. {norm_category}. {address if available}. {opening_hours_parsed or opening_hours_raw if available}. {top 5 uncovered tags as key: value pairs}."`
   - Stores the serialized string in `embed_text` for inspection and reproducibility
   - Entities without a `name` tag are excluded

2. `embed/generate_text.py` — text embedding pipeline:
   - Loads `nomic-embed-text` model via `sentence-transformers` at startup (downloaded to local cache on first run)
   - Reads eligible entities in batches of 64
   - Encodes batches using `model.encode()` with `normalize_embeddings=True`
   - Writes `text_embedding` (vector), `text_embed_version`, and `embed_text`
   - Logs batch progress and total elapsed time on completion
   - Idempotent: skips entities where `text_embed_version` already matches current version

3. `embed/create_text_index.py` — creates the text HNSW index after text embeddings are fully populated (index DDL is in `schema.sql`; this script executes it if not already present)

#### Geometry Embeddings

**Approach:** Multi-resolution H3 spatial encoding. For each entity, the representative point (node coordinate, or ST_Centroid for ways/relations) is encoded as H3 cell IDs at resolutions 3 through 8 (six levels of spatial granularity). Each cell ID is hashed and projected via sinusoidal functions into a sub-vector; sub-vectors are concatenated and L2-normalized to produce a 256-dimensional dense vector. The encoding is fully deterministic — no model weights, no external API.  
**Version string format:** `h3-multires-r3-r8-256d-schema-v0.1`

**Deliverables:**

4. `embed/generate_geom.py` — geometry embedding pipeline:
   - For each entity with a non-null geometry, computes the representative point via PostGIS (passed through as (lat, lon))
   - Applies H3 multi-resolution encoding using the `h3` Python library
   - At each resolution `r` in [3, 4, 5, 6, 7, 8]: gets H3 cell ID → hashes to a 32-bit integer seed → generates a 42-dimensional sinusoidal sub-vector (sin and cos components at multiple frequencies)
   - Concatenates six 42-dim sub-vectors + 4-dim normalized (lat, lon) pair → 256d total; L2-normalize
   - Writes `geom_embedding` (vector) and `geom_embed_version`
   - Runs in batches of 1,000; logs progress and elapsed time
   - Idempotent: skips entities where `geom_embed_version` already matches current version

5. `embed/create_geom_index.py` — creates the geometry HNSW index after geometry embeddings are fully populated

#### Validation

6. `embed/validate.py` — spot-check validator covering both embedding types:
   - **Text search:** encode test queries ("coffee shop near Capitol Hill", "national monument", "pediatric hospital") and run cosine similarity search on `text_embedding`; print top 5 results with scores
   - **Geometry search:** pick a known coordinate (e.g. Lincoln Memorial centroid); encode as geometry vector; run cosine similarity search on `geom_embedding`; verify that spatially proximate entities score higher than distant ones
   - **Hybrid preview:** combine both scores with equal weighting; print top 5 combined results for one test query
   - No pass/fail threshold — output is for human review

**Acceptance criteria:**
- `SELECT COUNT(*) FROM osm_entities WHERE text_embedding IS NOT NULL` returns expected count of named, covered entities
- `SELECT COUNT(*) FROM osm_entities WHERE geom_embedding IS NOT NULL` returns expected count of entities with geometry
- Both HNSW indexes present in `\d osm_entities`
- Text validate results are semantically plausible for all three test queries
- Geometry validate results show that the 10 nearest entities by `geom_embedding` cosine similarity are all within a small geographic radius of the query point
- No external API calls required; both pipelines run fully offline after initial model download

---

### Phase 5 — MCP Gateway

**Goal:** A working FastMCP server exposing all four tools, serving real queries against the PostGIS + pgvector database, with attribution metadata on every response.

**Deliverables:**

1. `gateway/server.py` — FastMCP server definition:
   - Streamable HTTP transport
   - asyncpg connection pool (5–10 connections)
   - All four tools implemented (see below)
   - Attribution envelope injected on every response

2. **Tool: `search_places`**
   ```python
   async def search_places(
       query: str,
       lat: float,
       lon: float,
       radius_m: int = 1000,
       limit: int = 10,
       search_mode: str = "hybrid"   # "semantic" | "spatial" | "hybrid"
   ) -> list[dict]
   ```
   - **`semantic` mode:** encodes `query` with `nomic-embed-text`; ranks by cosine similarity on `text_embedding`; uses `ST_DWithin` as a hard spatial filter only
   - **`spatial` mode:** encodes `(lat, lon)` as a geometry vector; ranks by cosine similarity on `geom_embedding`; ignores the text query
   - **`hybrid` mode (default):** computes both scores and ranks by a weighted sum (`0.7 × text_score + 0.3 × geom_score`); both the `ST_DWithin` spatial filter and text query are active
   - Returns list of entities with: `osm_id`, `osm_type`, `name`, `norm_category`, `norm_fields`, `address`, `distance_m`, `text_score`, `geom_score`, `combined_score`, `raw_tags`, `attribution`

3. **Tool: `get_entity`**
   ```python
   async def get_entity(osm_id: int, osm_type: str) -> dict
   ```
   - Returns full structured detail for a single entity
   - Includes: all norm fields, all raw tags, geometry as GeoJSON, embed_text, schema_version, embed_version, attribution

4. **Tool: `get_admin_hierarchy`**
   ```python
   async def get_admin_hierarchy(lat: float, lon: float) -> dict
   ```
   - Uses `ST_Contains` against OSM relation boundaries with `boundary=administrative` tag
   - Returns hierarchy from country → state → county → city/municipality
   - Each level includes OSM ID, name, and admin_level value

5. **Tool: `get_freshness`**
   ```python
   async def get_freshness() -> dict
   ```
   - Returns: `schema_version`, `text_embed_version`, `geom_embed_version`, `entity_count`, `text_embedded_count`, `geom_embedded_count`, `data_timestamp` (extract date), `server_timestamp`

6. **Attribution envelope** — injected into every tool response:
   ```json
   {
     "attribution": {
       "source": "OpenStreetMap contributors",
       "license": "ODbL 1.0",
       "license_url": "https://opendatacommons.org/licenses/odbl/",
       "schema_version": "v0.1",
       "text_embed_version": "<model>-schema-v0.1",
       "geom_embed_version": "h3-multires-r3-r8-256d-schema-v0.1"
     }
   }
   ```

7. `gateway/Makefile` — convenience targets:
   - `make dev` — starts FastMCP dev server on localhost:8000
   - `make test` — runs tool integration tests
   - `make claude` — prints Claude Desktop MCP config JSON for connecting to local instance

**Acceptance criteria:**
- `make dev` starts cleanly; FastMCP dev server is reachable
- All four tools are discoverable via MCP tool listing
- `search_places("good coffee", 38.8977, -77.0366, radius_m=500)` returns plausible results near the White House
- `get_entity` for Lincoln Memorial returns complete structured data with attribution
- `get_admin_hierarchy(38.8977, -77.0366)` returns correct DC administrative hierarchy
- `get_freshness` returns correct version strings
- Every response contains the attribution envelope
- Gateway connects successfully to Claude Desktop using the output of `make claude`

---

### Phase 6 — Integration Testing and Documentation

**Goal:** End-to-end validation, a documented test suite, and a complete README enabling a new developer to stand up the full stack from scratch.

**Deliverables:**

1. `tests/test_gateway.py` — pytest suite covering:
   - Each tool with valid inputs
   - Edge cases: unknown `osm_id`, coordinates outside the region, empty result sets, zero-radius search
   - Attribution presence on all responses
   - Schema/embed version consistency across responses

2. `tests/test_normalization.py` — pytest suite covering:
   - Each normalizer function with representative inputs including malformed/missing values
   - Confidence score ranges
   - Uncovered tag pass-through

3. `tests/test_embeddings.py` — embedding quality spot checks:
   - **Text:** "place of worship" should rank a church higher than a supermarket in semantic similarity
   - **Text:** "emergency room" should rank a hospital higher than a coffee shop
   - **Geometry:** two entities within 100m of each other should have higher `geom_embedding` cosine similarity than two entities 10km apart
   - **Spatial filter:** results outside `radius_m` should not appear in any search mode

4. `docs/ARCHITECTURE.md` — prose description of the implemented architecture, deviations from the proposal, and known limitations of the prototype

5. `docs/QUERY_EXAMPLES.md` — 10 example tool calls with expected output shapes, suitable for use in Claude Desktop testing

6. `README.md` (updated) — complete setup guide:
   - Prerequisites (Python 3.12, PostgreSQL 18 with PostGIS 3.6.2 and pgvector 0.8.1, osmium-tool; no external API keys required)
   - Step-by-step from `git clone` to first MCP query
   - Environment variable reference
   - Phase-by-phase run order
   - How to connect Claude Desktop to the local gateway

**Acceptance criteria:**
- `pytest tests/` passes with no failures
- A developer following `README.md` cold can stand up the full stack in under 2 hours
- At least 3 qualitatively different natural-language queries return useful, attributed results when issued from Claude Desktop

---

## Repository Structure

```
osm-ai-mirror/
├── README.md
├── .env.example
├── config.py
├── docker/
│   ├── Dockerfile
│   └── Dockerfile.db
├── db/
│   ├── schema.sql
│   └── migrate.py
├── ingest/
│   ├── download.sh
│   ├── merge.sh
│   ├── load_raw.py
│   └── osm2pgsql.lua
├── normalize/
│   ├── schema.py
│   ├── normalizers.py
│   ├── run.py
│   └── audit.py
├── embed/
│   ├── build_text.py
│   ├── generate_text.py
│   ├── generate_geom.py
│   ├── create_text_index.py
│   ├── create_geom_index.py
│   └── validate.py
├── gateway/
│   ├── server.py
│   └── Makefile
├── tests/
│   ├── test_gateway.py
│   ├── test_normalization.py
│   └── test_embeddings.py
└── docs/
    ├── ARCHITECTURE.md
    └── QUERY_EXAMPLES.md
```

---

## Environment Variables

All variables are stored in a `.env` file at the project root (copied from `.env.example`). `config.py` loads them via `python-dotenv`. The `.env` file is gitignored.

```env
# Database
DB_HOST=localhost
DB_PORT=5432
DB_NAME=osm_mirror
DB_USER=osm
DB_PASSWORD=<secret>
DB_ADMIN_USER=postgres   # superuser used only by migrate.py to create the database if absent

# Text embedding (runs locally via sentence-transformers)
TEXT_EMBED_MODEL=nomic-embed-text-v1.5
TEXT_EMBED_DIMENSIONS=768

# Geometry embedding (deterministic H3 encoding, no model required)
GEOM_EMBED_DIMENSIONS=256
GEOM_EMBED_H3_RESOLUTIONS=3,4,5,6,7,8

# Schema and embedding version strings
SCHEMA_VERSION=v0.1
TEXT_EMBED_VERSION=nomic-embed-text-v1.5-schema-v0.1
GEOM_EMBED_VERSION=h3-multires-r3-r8-256d-schema-v0.1

# Gateway
GATEWAY_PORT=8000
GATEWAY_ENV=development   # development | production
```

---

## Out of Scope for Prototype

The following are explicitly excluded and noted for the full production specification:

- Continuous OSM diff ingestion and incremental updates
- API key authentication and rate limiting
- Redis query caching layer
- S3 bulk export and PBF distribution
- Multi-instance deployment and high availability
- Full normalization schema beyond v0.1 tag subset
- Commercial tier access controls and metering
- Any write path or contribution workflow

---

## Decisions Log

The following questions have been resolved and are recorded here for traceability.

1. **OSM ingest tool:** osm2pgsql in flex mode. *(Decided.)*

2. **Embedding approach:** Two separate embeddings per entity — `nomic-embed-text` (768d) for semantic attribute search, H3 multi-resolution spatial encoding (256d) for geometry. Both run locally with no external API dependency. *(Decided.)*

3. **Opening hours parsing:** `osm-opening-hours` Python library as the primary parser, with a three-tier graceful fallback: full parse → partial parse → raw string only. Confidence scores reflect parse quality. *(Decided.)*

4. **Admin hierarchy coverage:** Noted. Working group to validate boundary completeness for Maryland/DC before Phase 5 begins. *(Acknowledged.)*

5. **Embed text format:** The serialization format specified in Phase 4 is the starting point. Systematic evaluation against alternatives is deferred to the full planet specification. *(Acknowledged.)*

---

*OpenStreetMap data is © OpenStreetMap contributors, available under the Open Database License (ODbL 1.0). This PRD is illustrative and intended to guide prototype implementation.*