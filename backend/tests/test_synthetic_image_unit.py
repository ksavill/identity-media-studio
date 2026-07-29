import numpy as np
import pytest
from PIL import Image

from studio.services import synthetic_image as si

_SECRET = "unit-test-synthetic-image-secret"
_CONTEXT = {"render_id": "abc", "target_identity": "person-1"}


def _content_image(size: int = 512, seed: int = 7) -> np.ndarray:
    """Deterministic non-trivial content: gradient + smooth structure + noise."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:size, 0:size]
    base = ((x + y) / (2 * size) * 200 + 20).astype(np.float64)
    content = np.stack([base, base * 0.8 + 20, base * 0.6 + 40], axis=2)
    content += rng.normal(0, 6, content.shape)
    return np.clip(content, 0, 255).astype(np.uint8)


def test_embed_detect_roundtrip_png(tmp_path):
    source = tmp_path / "src.png"
    Image.fromarray(_content_image(), "RGB").save(source, "PNG")
    out = tmp_path / "marked.png"
    claim = si.embed(source, out, secret=_SECRET, context=_CONTEXT)
    assert claim["schema"] == si.SCHEMA
    result = si.detect(out, secret=_SECRET, claim=claim)
    assert result["signal_detected"] is True
    assert result["status"] == "verified"
    assert result["claim_valid"] is True
    assert result["z_score"] >= si.DETECTION_Z_THRESHOLD


def test_marker_survives_jpeg_recompression(tmp_path):
    # Mirrors the restricted-preview path, which saves JPEG at quality 78.
    marked = si.embed_array(_content_image(), secret=_SECRET)
    jpeg = tmp_path / "marked.jpg"
    Image.fromarray(marked, "RGB").save(jpeg, "JPEG", quality=78, optimize=True)
    result = si.detect(jpeg, secret=_SECRET)
    assert result["signal_detected"] is True
    assert result["status"] == "signal_detected_unclaimed"


def test_unwatermarked_image_has_no_marker(tmp_path):
    plain = tmp_path / "plain.png"
    Image.fromarray(_content_image(seed=11), "RGB").save(plain, "PNG")
    result = si.detect(plain, secret=_SECRET)
    assert result["signal_detected"] is False
    assert result["status"] == "no_marker"
    assert abs(result["z_score"]) < si.DETECTION_Z_THRESHOLD


def test_wrong_secret_does_not_detect(tmp_path):
    source = tmp_path / "src.png"
    Image.fromarray(_content_image(), "RGB").save(source, "PNG")
    out = tmp_path / "marked.png"
    si.embed(source, out, secret=_SECRET, context=_CONTEXT)
    result = si.detect(out, secret="a-different-secret")
    assert result["signal_detected"] is False


def test_claim_signature_is_tamper_evident():
    claim = si._signed_claim(
        secret=_SECRET,
        disclosure=si.DEFAULT_DISCLOSURE,
        context=_CONTEXT,
        signal={"embedded": True},
    )
    assert si.verify_claim(claim, _SECRET) is True
    assert si.verify_claim(claim, "wrong-secret") is False
    tampered = {**claim, "disclosure": "This image is totally authentic and human made."}
    assert si.verify_claim(tampered, _SECRET) is False


def test_detect_reports_invalid_claim_when_signal_present_but_claim_forged(tmp_path):
    source = tmp_path / "src.png"
    Image.fromarray(_content_image(), "RGB").save(source, "PNG")
    out = tmp_path / "marked.png"
    claim = si.embed(source, out, secret=_SECRET, context=_CONTEXT)
    forged = {**claim, "signature": "0" * 64}
    result = si.detect(out, secret=_SECRET, claim=forged)
    assert result["signal_detected"] is True
    assert result["claim_valid"] is False
    assert result["status"] == "signal_detected_invalid_claim"


def test_small_image_is_rejected():
    with pytest.raises(si.SyntheticImageError, match="too small"):
        si.embed_array(np.zeros((64, 64, 3), dtype=np.uint8), secret=_SECRET)


def test_restricted_preview_embeds_visible_and_invisible_disclosure(tmp_path):
    from studio.services import synthetic_media

    source = tmp_path / "output.png"
    Image.fromarray(_content_image(size=640), "RGB").save(source, "PNG")
    preview = tmp_path / "preview.jpg"
    details = synthetic_media.generate_restricted_preview(
        source,
        preview,
        disclosure=si.DEFAULT_DISCLOSURE,
        secret=_SECRET,
        context={"request_id": "r-1"},
    )
    # Visible disclosure metadata present.
    assert details["visible_disclosure"] is True
    # Invisible claim present and its marker survives the JPEG the preview writes.
    claim = details["invisible_disclosure"]
    assert claim is not None and claim["schema"] == si.SCHEMA
    result = si.detect(preview, secret=_SECRET, claim=claim)
    assert result["status"] == "verified"
    assert result["signal_detected"] is True


def test_restricted_preview_without_secret_skips_invisible_marker(tmp_path):
    from studio.services import synthetic_media

    source = tmp_path / "output.png"
    Image.fromarray(_content_image(size=640), "RGB").save(source, "PNG")
    preview = tmp_path / "preview.jpg"
    details = synthetic_media.generate_restricted_preview(
        source, preview, disclosure=si.DEFAULT_DISCLOSURE
    )
    assert details["invisible_disclosure"] is None
