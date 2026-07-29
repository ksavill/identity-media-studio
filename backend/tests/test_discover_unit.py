"""Content-disclosure boundaries for cross-modal discovery."""

from studio.api.routes.discover import _searchable_metadata_matches


def test_searchable_metadata_only_returns_allowlisted_enrichment_values():
    metadata = {
        "enrichment": {
            "ocr_text": "Archive placard number seven",
            "objects": [{"label": "red bicycle", "confidence": 0.99}],
            "events": [{"name": "finish line crossing"}],
            "location": {"name": "Riverside trail"},
            "private_note": "do not disclose@example.test",
        },
        "private_note": "top-level-secret@example.test",
    }

    assert _searchable_metadata_matches(metadata, "placard") == [
        ("ocr", "Archive placard number seven")
    ]
    assert _searchable_metadata_matches(metadata, "bicycle") == [
        ("object", "red bicycle")
    ]
    assert _searchable_metadata_matches(metadata, "finish line") == [
        ("event", "finish line crossing")
    ]
    assert _searchable_metadata_matches(metadata, "riverside") == [
        ("location", "Riverside trail")
    ]
    assert _searchable_metadata_matches(metadata, "disclose@example") == []
    assert _searchable_metadata_matches(metadata, "top-level-secret") == []


def test_searchable_metadata_ignores_unsupported_nested_fields_and_bounds_results():
    metadata = {
        "analysis": {
            "description": {
                "text": "A public description",
                "email": "private@example.test",
            },
            "arbitrary": {"text": "hidden analysis value"},
            "ocr_text": ["match phrase"] * 30,
        }
    }

    assert _searchable_metadata_matches(metadata, "public description") == [
        ("description", "A public description")
    ]
    assert _searchable_metadata_matches(metadata, "private@example") == []
    assert _searchable_metadata_matches(metadata, "hidden analysis") == []
    matches = _searchable_metadata_matches(metadata, "match phrase")
    assert len(matches) == 1
    assert matches[0][0] == "ocr"
    assert len(matches[0][1]) <= 4000
