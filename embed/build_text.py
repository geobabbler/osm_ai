"""Serialize normalized OSM entities into reproducible embedding text."""

from __future__ import annotations

from typing import Any


def serialize_entity_for_text(
    raw_tags: dict[str, Any], norm_fields: dict[str, Any]
) -> str | None:
    """Build the semantic embedding input string for one entity.

    Args:
        raw_tags: Original OSM tags.
        norm_fields: Normalized fields produced by the normalization phase.

    Returns:
        Natural-language embedding text, or `None` when the entity has no name.
    """

    name = norm_fields.get("name") or raw_tags.get("name")
    category = norm_fields.get("category")
    if not name or not category:
        return None

    parts = [f"{name}.", f"{category}."]
    address = norm_fields.get("address")
    if isinstance(address, dict) and address:
        ordered = [
            address.get("housenumber"),
            address.get("street"),
            address.get("city"),
            address.get("state"),
            address.get("postcode"),
        ]
        parts.append(f"{' '.join(str(item) for item in ordered if item)}.")
    hours = norm_fields.get("opening_hours_parsed") or norm_fields.get(
        "opening_hours_raw"
    )
    if hours:
        parts.append(f"Opening hours: {hours}.")

    covered = set(norm_fields) | {"name", "opening_hours"}
    uncovered = [
        f"{key}: {value}"
        for key, value in raw_tags.items()
        if key not in covered
        and not key.startswith("addr:")
        and not key.startswith("name:")
    ][:5]
    if uncovered:
        parts.append(f"Additional tags: {', '.join(uncovered)}.")
    return "search_document: " + " ".join(parts)
