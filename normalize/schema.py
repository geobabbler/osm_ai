"""Normalization schema definition."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from normalize.normalizers import (
    ConfidenceResult,
    TagNormalization,
    normalize_address,
    normalize_amenity,
    normalize_category_tag,
    normalize_name,
    normalize_opening_hours,
    normalize_shop,
)

SCHEMA_VERSION = "v0.1"
COVERED_TAGS = {
    "amenity",
    "shop",
    "office",
    "tourism",
    "historic",
    "leisure",
    "addr:housenumber",
    "addr:street",
    "addr:city",
    "addr:state",
    "addr:postcode",
    "name",
    "opening_hours",
}

CategoryNormalizer = Callable[[str | None], ConfidenceResult]


def _simple(tag_key: str) -> CategoryNormalizer:
    """Build a normalizer for simple category tags.

    Args:
        tag_key: OSM tag key to preserve as category.

    Returns:
        Callable normalizer.
    """

    return lambda value: normalize_category_tag(tag_key, value)


CATEGORY_NORMALIZERS: dict[str, CategoryNormalizer] = {
    "amenity": normalize_amenity,
    "shop": normalize_shop,
    "office": _simple("office"),
    "tourism": _simple("tourism"),
    "historic": _simple("historic"),
    "leisure": _simple("leisure"),
}


def covered_tag_keys(tags: dict[str, Any]) -> set[str]:
    """Return covered schema keys present in a raw tag mapping.

    Args:
        tags: Raw OSM tag mapping.

    Returns:
        Covered tag keys, including `name:*` language variants.
    """

    keys = set(tags)
    covered = keys & COVERED_TAGS
    covered.update(key for key in keys if key.startswith("name:"))
    return covered


def normalize_tags(
    tags: dict[str, Any]
) -> tuple[str | None, dict[str, Any], float, list[str], list[str]]:
    """Normalize one raw OSM tag mapping.

    Args:
        tags: Raw OSM tags from `osm_entities.raw_tags`.

    Returns:
        Tuple of norm category, normalized fields, aggregate confidence, covered
        tags, and uncovered tags.
    """

    normalized: dict[str, Any] = {}
    confidences: list[float] = []
    covered: set[str] = set()
    norm_category: str | None = None

    for tag_key, normalizer in CATEGORY_NORMALIZERS.items():
        if tag_key in tags:
            fields, confidence = normalizer(str(tags.get(tag_key)))
            normalized.update(fields)
            confidences.append(confidence)
            covered.add(tag_key)
            if norm_category is None:
                norm_category = str(fields["category"])

    for result in (
        normalize_address(tags),
        normalize_name(tags),
        (
            normalize_opening_hours(str(tags["opening_hours"]))
            if "opening_hours" in tags
            else None
        ),
    ):
        if isinstance(result, TagNormalization):
            normalized.update(result.fields)
            confidences.append(result.confidence)
            covered.update(result.covered_tags)

    schema_covered = covered_tag_keys(tags)
    covered.update(schema_covered & set(tags))
    uncovered = sorted(set(tags) - covered)
    confidence = sum(confidences) / len(confidences) if confidences else 0.0
    return norm_category, normalized, confidence, sorted(covered), uncovered
