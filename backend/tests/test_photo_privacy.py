from pathlib import Path

import pytest
from PIL import Image

from studio.services.media_catalog import render_photo_redaction


def _region(x: float, y: float, width: float, height: float) -> dict:
    return {
        "normalized": {
            "x": x,
            "y": y,
            "width": width,
            "height": height,
        }
    }


def test_crop_to_selected_identity_regions_with_context(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    output = tmp_path / "cropped.jpg"
    Image.new("RGB", (200, 100), (30, 60, 90)).save(source)

    result = render_photo_redaction(
        source,
        [_region(0.25, 0.2, 0.5, 0.4)],
        output,
        mode="crop",
    )

    assert result["source_width"] == 200
    assert result["source_height"] == 100
    assert result["width"] == 140
    assert result["height"] == 56
    assert result["crop_bounds"] == {
        "x": 30,
        "y": 12,
        "width": 140,
        "height": 56,
        "context_padding_ratio": 0.2,
    }
    assert result["metadata_stripped"] is True
    with Image.open(output) as rendered:
        assert rendered.size == (140, 56)
        assert not rendered.getexif()


def test_remove_uses_opaque_non_generative_surrounding_fill(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    output = tmp_path / "removed.jpg"
    image = Image.new("RGB", (100, 100), (20, 80, 160))
    for x in range(30, 70):
        for y in range(30, 70):
            image.putpixel((x, y), (230, 30, 20))
    image.save(source)

    result = render_photo_redaction(
        source,
        [_region(0.3, 0.3, 0.4, 0.4)],
        output,
        mode="remove",
    )

    applied = result["applied_regions"][0]
    assert applied["method"] == "surrounding-color-opaque-fill"
    assert applied["fill_rgb"] == [20, 80, 160]
    assert result["crop_bounds"] is None
    with Image.open(output).convert("RGB") as rendered:
        center = rendered.getpixel((50, 50))
        assert center == pytest.approx((20, 80, 160), abs=4)
        assert rendered.size == (100, 100)


def test_privacy_treatment_fails_closed_without_a_usable_region(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.png"
    Image.new("RGB", (100, 100), (20, 80, 160)).save(source)

    with pytest.raises(ValueError, match="no usable identity regions"):
        render_photo_redaction(
            source,
            [_region(0.5, 0.5, 0, 0)],
            tmp_path / "not-created.jpg",
            mode="remove",
        )
