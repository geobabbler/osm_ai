CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS osm_entities (
    osm_id BIGINT NOT NULL,
    osm_type TEXT NOT NULL CHECK (osm_type IN ('node', 'way', 'relation')),
    raw_tags JSONB NOT NULL DEFAULT '{}'::jsonb,
    norm_category TEXT,
    norm_fields JSONB,
    norm_confidence DOUBLE PRECISION,
    covered_tags TEXT[],
    uncovered_tags TEXT[],
    schema_version TEXT,
    geometry GEOMETRY(Geometry, 4326),
    text_embedding VECTOR(768),
    text_embed_version TEXT,
    embed_text TEXT,
    geom_embedding VECTOR(256),
    geom_embed_version TEXT,
    updated_at TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (osm_id, osm_type)
);

CREATE INDEX IF NOT EXISTS idx_osm_entities_geometry
    ON osm_entities USING GIST (geometry);

CREATE INDEX IF NOT EXISTS idx_osm_entities_category
    ON osm_entities (norm_category);

CREATE INDEX IF NOT EXISTS idx_osm_entities_raw_tags_gin
    ON osm_entities USING GIN (raw_tags);

CREATE TABLE IF NOT EXISTS osm_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT now()
);

