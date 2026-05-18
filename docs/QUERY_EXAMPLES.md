# Query Examples

All tool responses include:

```json
{
  "attribution": {
    "source": "OpenStreetMap contributors",
    "license": "ODbL 1.0",
    "license_url": "https://opendatacommons.org/licenses/odbl/",
    "schema_version": "v0.1",
    "text_embed_version": "nomic-embed-text-v1.5-schema-v0.1",
    "geom_embed_version": "h3-multires-r3-r8-256d-schema-v0.1"
  }
}
```

## Tool Calls

```python
await search_places("good coffee", 38.8977, -77.0366, radius_m=500)
```

Returns nearby named covered entities with distance, text score, geometry score, combined score, raw tags, normalized fields, and attribution.

```python
await search_places("national monument", 38.8893, -77.0502, radius_m=1500, search_mode="semantic")
```

Ranks text embeddings within the spatial filter.

```python
await search_places("", 38.8893, -77.0502, radius_m=250, search_mode="spatial")
```

Ranks by true PostGIS distance and ignores the text query.

```python
await search_places("pediatric hospital", 39.2904, -76.6122, radius_m=5000, limit=5)
```

Uses hybrid rank with a hard spatial filter.

```python
await search_places_by_geometry(
    reference_osm_id=936331,
    reference_osm_type="relation",
    spatial_relation="within",
    query="coffee shop",
    search_mode="hybrid",
    limit=10,
)
```

Uses the mirrored geometry for St. Mary's County as the spatial frame and returns coffee shops contained by that county polygon.

```python
await get_entity(357753460, "way")
```

Returns a single entity, including raw tags, normalized fields, GeoJSON geometry, embedded text, version strings, and attribution.

```python
await get_admin_hierarchy(38.8977, -77.0366)
```

Returns containing administrative relations ordered by `admin_level`.

```python
await get_freshness()
```

Returns entity counts, embedding counts, schema/version strings, extract timestamp, server timestamp, and attribution.

```python
await search_places("place of worship", 38.9072, -77.0369, radius_m=3000, search_mode="semantic")
```

Expected shape: churches and other worship-related entities should rank above unrelated retail entities when embeddings are populated.

```python
await search_places("emergency room", 39.2904, -76.6122, radius_m=8000, search_mode="hybrid")
```

Expected shape: hospitals and clinics should rank above coffee shops inside the radius.

```python
await search_places("anything", 0.0, 0.0, radius_m=1000)
```

Expected shape: empty result list for coordinates outside the imported region.
