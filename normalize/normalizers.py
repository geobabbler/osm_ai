"""OSM tag normalization helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

ConfidenceResult = tuple[dict[str, Any], float]


@dataclass(frozen=True)
class TagNormalization:
    """Normalized tag output.

    Attributes:
        fields: Normalized fields to merge into `norm_fields`.
        confidence: Confidence score from 0.0 to 1.0.
        covered_tags: Raw OSM tags consumed by the normalizer.
    """

    fields: dict[str, Any]
    confidence: float
    covered_tags: tuple[str, ...]


_AMENITY_SUBCATEGORIES = {
    "cafe": "cafe",
    "restaurant": "restaurant",
    "bar": "bar",
    "pub": "pub",
    "hospital": "hospital",
    "clinic": "clinic",
    "doctors": "medical",
    "pharmacy": "pharmacy",
    "school": "school",
    "university": "university",
    "place_of_worship": "place_of_worship",
    "parking": "parking",
}

_SHOP_CATEGORIES = {
    "coffee": "food_and_drink",
    "bakery": "food_and_drink",
    "convenience": "convenience",
    "supermarket": "grocery",
    "clothes": "retail",
    "books": "retail",
}


def _clean(value: str | None) -> str | None:
    """Normalize a scalar OSM tag value.

    Args:
        value: Raw tag value.

    Returns:
        Lowercase stripped value or `None` when blank.
    """

    if value is None:
        return None
    cleaned = value.strip().lower()
    return cleaned or None


def normalize_amenity(value: str | None) -> ConfidenceResult:
    """Normalize an `amenity` value.

    Args:
        value: Raw amenity tag value.

    Returns:
        Normalized category/subcategory fields and confidence.
    """

    cleaned = _clean(value)
    if cleaned is None:
        return {"category": "amenity", "subcategory": None}, 0.0
    return {
        "category": "amenity",
        "subcategory": _AMENITY_SUBCATEGORIES.get(cleaned, cleaned),
    }, 1.0


def normalize_shop(value: str | None) -> ConfidenceResult:
    """Normalize a `shop` value.

    Args:
        value: Raw shop tag value.

    Returns:
        Normalized category/subcategory fields and confidence.
    """

    cleaned = _clean(value)
    if cleaned is None:
        return {"category": "shop", "subcategory": None}, 0.0
    return {
        "category": "shop",
        "subcategory": cleaned,
        "shop_category": _SHOP_CATEGORIES.get(cleaned, "retail"),
    }, 1.0


def normalize_category_tag(tag_key: str, value: str | None) -> ConfidenceResult:
    """Normalize simple category-bearing OSM tags.

    Args:
        tag_key: Raw OSM tag key such as `tourism`.
        value: Raw OSM tag value.

    Returns:
        Normalized category/subcategory fields and confidence.
    """

    cleaned = _clean(value)
    if cleaned is None:
        return {"category": tag_key, "subcategory": None}, 0.0
    return {"category": tag_key, "subcategory": cleaned}, 1.0


def normalize_address(tags: dict[str, Any]) -> TagNormalization | None:
    """Normalize OSM address tags into a composite object.

    Args:
        tags: Raw OSM tag mapping.

    Returns:
        TagNormalization when at least one address field exists; otherwise `None`.
    """

    mapping = {
        "addr:housenumber": "housenumber",
        "addr:street": "street",
        "addr:city": "city",
        "addr:state": "state",
        "addr:postcode": "postcode",
    }
    address = {
        target: str(tags[source]).strip()
        for source, target in mapping.items()
        if tags.get(source) not in (None, "")
    }
    if not address:
        return None
    confidence = min(1.0, 0.2 * len(address))
    return TagNormalization(
        {"address": address}, confidence, tuple(mapping.keys() & tags.keys())
    )


def normalize_name(tags: dict[str, Any]) -> TagNormalization | None:
    """Normalize canonical and localized names.

    Args:
        tags: Raw OSM tag mapping.

    Returns:
        TagNormalization when any name tag exists; otherwise `None`.
    """

    fields: dict[str, Any] = {}
    covered: list[str] = []
    name = tags.get("name")
    if name not in (None, ""):
        fields["name"] = str(name).strip()
        covered.append("name")
    names = {
        key.split(":", 1)[1]: str(value).strip()
        for key, value in tags.items()
        if key.startswith("name:") and value not in (None, "")
    }
    if names:
        fields["names"] = names
        covered.extend(f"name:{language}" for language in names)
    if not fields:
        return None
    return TagNormalization(fields, 1.0, tuple(covered))


def normalize_opening_hours(value: str | None) -> TagNormalization | None:
    """Normalize OSM opening hours with graceful fallback.

    Args:
        value: Raw `opening_hours` value.

    Returns:
        TagNormalization containing raw hours and parse status, or `None` if absent.

    Notes:
        The optional parser library is intentionally isolated here. If it is not
        installed or cannot parse a value, raw input is preserved and confidence
        reflects the loss of structure.
    """

    if value in (None, ""):
        return None
    raw = str(value).strip()
    fields: dict[str, Any] = {
        "opening_hours_raw": raw,
        "opening_hours_parse_status": "unparsed",
    }
    try:
        import osm_opening_hours

        parsed = osm_opening_hours.OpeningHours(raw)
        fields["opening_hours_parsed"] = str(parsed)
        fields["opening_hours_parse_status"] = "parsed"
        confidence = 1.0
    except Exception as exc:  # noqa: BLE001 - parser raises several exception types.
        message = str(exc)
        if "partial" in message.lower():
            fields["opening_hours_parse_status"] = "partial"
            fields["opening_hours_parse_error"] = message
            confidence = 0.5
        else:
            fields["opening_hours_parse_error"] = message
            confidence = 0.0
    return TagNormalization(fields, confidence, ("opening_hours",))
