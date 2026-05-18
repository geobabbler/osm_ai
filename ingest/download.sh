#!/usr/bin/env bash
set -euo pipefail

DATA_DIR="${DATA_DIR:-data}"
BASE_URL="https://download.geofabrik.de/north-america/us"

mkdir -p "${DATA_DIR}"

for region in maryland district-of-columbia; do
  file="${region}-latest.osm.pbf"
  checksum="${file}.md5"
  curl -fsSL "${BASE_URL}/${file}" -o "${DATA_DIR}/${file}"
  curl -fsSL "${BASE_URL}/${checksum}" -o "${DATA_DIR}/${checksum}"
  (
    cd "${DATA_DIR}"
    md5sum -c "${checksum}"
  )
done

