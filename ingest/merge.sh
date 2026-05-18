#!/usr/bin/env bash
set -euo pipefail

DATA_DIR="${DATA_DIR:-data}"

if ! command -v osmium >/dev/null 2>&1; then
  echo "Missing required command: osmium" >&2
  echo "Install osmium-tool first. On macOS with Homebrew: brew install osmium-tool" >&2
  exit 1
fi

osmium merge \
  "${DATA_DIR}/maryland-latest.osm.pbf" \
  "${DATA_DIR}/district-of-columbia-latest.osm.pbf" \
  -o "${DATA_DIR}/maryland-dc.osm.pbf" \
  --overwrite
