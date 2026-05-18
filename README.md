# OSM AI Mirror

Maryland/Washington DC OpenStreetMap mirror prototype with PostGIS, pgvector, local embeddings, and a FastMCP gateway.

The project builds a local, attributable mirror of a bounded OSM extract and exposes it through both REST and MCP so AI clients can query the data without repeatedly hitting live community infrastructure.

## Prerequisites

- Python 3.13.7, following `AGENTS.md`. `PROJECT.md` mentions Python 3.12; this repo uses 3.13.7 for local tooling.
- PostgreSQL 18 with PostGIS 3.6.2 and pgvector 0.8.1 available.
- `osm2pgsql`, `osmium-tool`, and `curl` for data ingest.
- Enough local disk for the Maryland/DC import and indexes.

Dockerfiles are provided for deployment documentation only. Local development expects native PostgreSQL.

## Setup

```bash
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
cp .env.example .env
```

Edit `.env` with local PostgreSQL credentials. The application user must be able to connect to the target database. `DB_ADMIN_USER` is used by `db/migrate.py` to create the database if it is missing.

Blank PostgreSQL passwords are supported during local development. Leave `DB_PASSWORD=` or `DB_ADMIN_PASSWORD=` empty in `.env` if your local Postgres user has no password.

## Database

```bash
python db/migrate.py
python db/migrate.py
```

The second run verifies idempotency. Confirm versions manually:

```sql
SELECT PostGIS_Full_Version();
SELECT pgvector_version();
\d osm_entities
```

## Ingest

```bash
DATA_DIR=data bash ingest/download.sh
DATA_DIR=data bash ingest/merge.sh
python ingest/load_raw.py
```

The raw loader preserves original tags in `osm_entities.raw_tags` and leaves normalization and embedding columns empty.

If you rerun `python ingest/load_raw.py` after the initial build, treat it as a raw-data refresh. You should rerun normalization and embedding generation afterward to repopulate the derived columns.

## Normalize

```bash
python normalize/run.py
python normalize/audit.py
```

Audit output is written to `normalize/audit_output.json`.

## Embeddings

The semantic model downloads to the local sentence-transformers cache on first use. After that, runs are local.

```bash
python embed/generate_text.py
python embed/create_text_index.py
python embed/generate_geom.py
python embed/create_geom_index.py
python embed/validate.py
```

Text embeddings are generated only for named, normalized entities. Geometry embeddings are generated for every row with geometry.

`search_mode="spatial_similarity"` depends on geometry embeddings being populated. The standard `semantic`, `spatial`, and `hybrid` search modes do not require a complete geometry-vector backfill.

## Gateway

```bash
make -C gateway dev
```

Equivalent direct command:

```bash
python -m gateway.server
```

REST endpoints are available on the configured host and port. FastMCP runs with streamable HTTP transport.

Notable tools:
- `search_places`: point-radius search with `semantic`, `spatial`, `hybrid`, and `spatial_similarity` modes
- `search_places_by_geometry`: use one mirrored OSM geometry as the spatial frame for querying the rest of the mirror with `within`, `intersects`, `near`, or `contains`
- `get_entity`: fetch the full mirrored record for one OSM object
- `get_admin_hierarchy`: find containing administrative boundaries for a point
- `get_freshness`: report schema versions, embedding versions, counts, `data_timestamp`, and server time

REST endpoints:

- `POST /search_places`
- `POST /search_places_by_geometry`
- `POST /get_entity`
- `POST /get_admin_hierarchy`
- `GET /get_freshness`

Print Claude Desktop MCP config:

```bash
make -C gateway claude
```

The same MCP endpoint also works well with OpenClaw and other streamable HTTP MCP clients. By default the MCP app is mounted at `http://127.0.0.1:8000/mcp/`.

## Verification

```bash
black --check .
ruff check .
mypy
pytest tests/
```

The tests cover normalization, deterministic geometry embeddings, text serialization, and gateway response behavior with mocked database/model boundaries. Full ingest and query acceptance requires a live PostgreSQL/PostGIS/pgvector instance and imported Maryland/DC data.

For a live smoke test after the gateway is running:

```bash
curl -s http://127.0.0.1:8000/get_freshness
curl -s -X POST http://127.0.0.1:8000/search_places \
  -H 'content-type: application/json' \
  -d '{"query":"coffee shop","lat":38.2918,"lon":-76.6358,"radius_m":25000,"limit":5,"search_mode":"hybrid"}'
curl -s -X POST http://127.0.0.1:8000/search_places_by_geometry \
  -H 'content-type: application/json' \
  -d '{"reference_osm_id":936331,"reference_osm_type":"relation","spatial_relation":"within","query":"coffee shop","search_mode":"hybrid","limit":10}'
```

## Environment Reference

See `.env.example` for all variables. Required groups:

- Database: `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_ADMIN_USER`
- Versions: `SCHEMA_VERSION`, `TEXT_EMBED_VERSION`, `GEOM_EMBED_VERSION`
- Embeddings: `TEXT_EMBED_MODEL`, `TEXT_EMBED_DIMENSIONS`, `GEOM_EMBED_DIMENSIONS`, `GEOM_EMBED_H3_RESOLUTIONS`
- Gateway: `GATEWAY_HOST`, `GATEWAY_PORT`, `GATEWAY_ENV`
- Data: `DATA_DIR`, `DATA_TIMESTAMP`

OpenStreetMap data is © OpenStreetMap contributors and available under the Open Database License (ODbL 1.0).
