from studio.services.media_authenticity import metadata_manipulation_indicators


def test_editing_metadata_is_advisory_review_evidence():
    evidence = metadata_manipulation_indicators(
        {
            "image": {"format": "JPEG", "width": 1200, "height": 800},
            "exif": {"Software": "Adobe Photoshop 27.0"},
            "xmp": {"xmp:CreatorTool": "Adobe Lightroom"},
        },
        original_filename="portrait.jpg",
    )
    assert evidence["status"] == "review_recommended"
    assert evidence["signal_count"] == 2
    assert {row["code"] for row in evidence["signals"]} == {"editing_metadata"}
    assert all(row["severity"] == "review" for row in evidence["signals"])
    assert "does not prove manipulation" in evidence["limitations"][2]


def test_container_extension_mismatch_is_bounded_and_nonconclusive():
    evidence = metadata_manipulation_indicators(
        {"image": {"format": "PNG", "width": 10, "height": 10}},
        original_filename="renamed.jpg",
    )
    assert evidence["status"] == "review_recommended"
    assert evidence["signals"][0]["code"] == "container_extension_mismatch"
    assert "Renaming is common" in evidence["signals"][0]["explanation"]


def test_clean_or_absent_metadata_never_claims_authenticity():
    clean = metadata_manipulation_indicators(
        {"image": {"format": "JPEG", "width": 10, "height": 10}},
        original_filename="camera.jpg",
    )
    absent = metadata_manipulation_indicators({}, original_filename=None)
    assert clean["status"] == "no_metadata_indicators"
    assert absent["status"] == "inconclusive"
    for evidence in (clean, absent):
        assert evidence["signal_count"] == 0
        assert "compare source custody" in evidence["disposition"]
