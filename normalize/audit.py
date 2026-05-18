"""Post-normalization audit report."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import sys
from typing import Any

import asyncpg

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config import get_settings

LOGGER = logging.getLogger(__name__)
OUTPUT_PATH = Path(__file__).with_name("audit_output.json")


async def build_audit_report() -> dict[str, Any]:
    """Build normalization coverage and confidence summary.

    Returns:
        JSON-serializable audit summary.
    """

    settings = get_settings()
    connection = await asyncpg.connect(settings.database_dsn)
    try:
        categories = await connection.fetch(
            """
            SELECT norm_category, COUNT(*) AS count
            FROM osm_entities
            WHERE schema_version IS NOT NULL
            GROUP BY norm_category
            ORDER BY count DESC
            """
        )
        confidence = await connection.fetch(
            """
            SELECT width_bucket(norm_confidence, 0.0, 1.0, 10) AS bucket,
                   COUNT(*) AS count
            FROM osm_entities
            WHERE norm_confidence IS NOT NULL
            GROUP BY bucket
            ORDER BY bucket
            """
        )
        uncovered = await connection.fetch(
            """
            SELECT tag, COUNT(*) AS count
            FROM osm_entities, unnest(uncovered_tags) AS tag
            GROUP BY tag
            ORDER BY count DESC
            LIMIT 20
            """
        )
    finally:
        await connection.close()
    return {
        "entities_by_norm_category": {
            row["norm_category"]: row["count"] for row in categories
        },
        "confidence_distribution": {
            str(row["bucket"]): row["count"] for row in confidence
        },
        "top_uncovered_tags": {row["tag"]: row["count"] for row in uncovered},
    }


async def write_audit_report() -> dict[str, Any]:
    """Write audit output to `normalize/audit_output.json`.

    Returns:
        Report that was written.
    """

    report = await build_audit_report()
    OUTPUT_PATH.write_text(
        json.dumps(report, indent=2, sort_keys=True), encoding="utf-8"
    )
    LOGGER.info("Wrote %s", OUTPUT_PATH)
    return report


def main() -> None:
    """Run audit report generation from the command line."""

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    asyncio.run(write_audit_report())


if __name__ == "__main__":
    main()
