local osm2pgsql = osm2pgsql

local entities = osm2pgsql.define_table({
  name = 'osm_entities_import',
  ids = { type = 'any', id_column = 'osm_id', type_column = 'osm_type' },
  columns = {
    { column = 'raw_tags', type = 'jsonb', not_null = true },
    { column = 'geometry', type = 'geometry', projection = 4326 },
  },
})

local function has_non_geometric_tags(tags)
  for key, _ in pairs(tags) do
    if key ~= 'source' and key ~= 'created_by' then
      return true
    end
  end
  return false
end

local function tag_copy(tags)
  local copy = {}
  for key, value in pairs(tags) do
    copy[key] = value
  end
  return copy
end

function osm2pgsql.process_node(object)
  if has_non_geometric_tags(object.tags) then
    entities:insert({
      raw_tags = tag_copy(object.tags),
      geometry = object:as_point(),
    })
  end
end

function osm2pgsql.process_way(object)
  if has_non_geometric_tags(object.tags) then
    local geom = object:as_polygon()
    if geom:is_null() then
      geom = object:as_linestring()
    end
    entities:insert({
      raw_tags = tag_copy(object.tags),
      geometry = geom,
    })
  end
end

function osm2pgsql.process_relation(object)
  if has_non_geometric_tags(object.tags) then
    local geom = object:as_multipolygon()
    entities:insert({
      raw_tags = tag_copy(object.tags),
      geometry = geom,
    })
  end
end
