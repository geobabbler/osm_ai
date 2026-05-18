"""Tests for normalization behavior."""

from __future__ import annotations

from normalize.normalizers import (
    normalize_address,
    normalize_amenity,
    normalize_category_tag,
    normalize_name,
    normalize_opening_hours,
    normalize_shop,
)
from normalize.schema import normalize_tags


def test_normalize_amenity_cafe() -> None:
    """Amenity values produce category and subcategory."""

    fields, confidence = normalize_amenity("cafe")
    assert fields == {"category": "amenity", "subcategory": "cafe"}
    assert confidence == 1.0


def test_normalize_amenity_missing_value() -> None:
    """Missing amenity values fail loudly through low confidence."""

    fields, confidence = normalize_amenity(None)
    assert fields == {"category": "amenity", "subcategory": None}
    assert confidence == 0.0


def test_normalize_shop_keeps_retail_category() -> None:
    """Known shops retain a useful retail grouping."""

    fields, confidence = normalize_shop("supermarket")
    assert fields["category"] == "shop"
    assert fields["subcategory"] == "supermarket"
    assert fields["shop_category"] == "grocery"
    assert confidence == 1.0


def test_normalize_simple_category_missing_value() -> None:
    """Simple category tags keep category even when value is missing."""

    fields, confidence = normalize_category_tag("tourism", None)
    assert fields == {"category": "tourism", "subcategory": None}
    assert confidence == 0.0


def test_normalize_address_partial_confidence() -> None:
    """Partial address data is retained with proportional confidence."""

    result = normalize_address({"addr:city": "Bethesda", "addr:state": "MD"})
    assert result is not None
    assert result.fields["address"] == {"city": "Bethesda", "state": "MD"}
    assert 0.0 < result.confidence < 1.0


def test_normalize_address_absent() -> None:
    """Address normalizer skips entities with no address fields."""

    assert normalize_address({"name": "No Address"}) is None


def test_normalize_name_language_map() -> None:
    """Canonical and language-specific names are normalized together."""

    result = normalize_name(
        {"name": "Lincoln Memorial", "name:es": "Monumento a Lincoln"}
    )
    assert result is not None
    assert result.fields["name"] == "Lincoln Memorial"
    assert result.fields["names"]["es"] == "Monumento a Lincoln"


def test_normalize_name_absent() -> None:
    """Name normalizer skips entities without name fields."""

    assert normalize_name({"amenity": "cafe"}) is None


def test_opening_hours_unparsed_preserves_raw() -> None:
    """Malformed opening hours remain inspectable even when parsing fails."""

    result = normalize_opening_hours("not a real opening hours expression")
    assert result is not None
    assert result.fields["opening_hours_raw"] == "not a real opening hours expression"
    assert result.confidence in {0.0, 1.0}


def test_opening_hours_absent() -> None:
    """Opening-hours normalizer skips missing values."""

    assert normalize_opening_hours(None) is None


def test_normalize_tags_tracks_uncovered_tags() -> None:
    """Covered and uncovered tags are separated without mutating raw tags."""

    tags = {
        "amenity": "cafe",
        "name": "Example Coffee",
        "addr:city": "Bethesda",
        "wifi": "yes",
    }
    category, fields, confidence, covered, uncovered = normalize_tags(tags)
    assert category == "amenity"
    assert fields["name"] == "Example Coffee"
    assert "amenity" in covered
    assert "wifi" in uncovered
    assert 0.0 <= confidence <= 1.0
