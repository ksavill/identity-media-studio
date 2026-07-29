"""Studio-native visible disclosure for restricted synthetic review assets."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from studio.core.logging import get_logger
from studio.services import synthetic_image

log = get_logger("studio.synthetic_media")

# Minimum preview edge for a reliably JPEG-durable invisible marker. Smaller previews
# keep only the visible disclosure.
_INVISIBLE_MIN_DIMENSION = 256


def _draw_disclosure(
    overlay: Image.Image,
    *,
    disclosure: str,
) -> dict:
    width, height = overlay.size
    font_size = max(12, round(min(width, height) / 20))
    font = ImageFont.load_default(size=font_size)
    draw = ImageDraw.Draw(overlay)
    watermark = "AI-GENERATED REVIEW PREVIEW"
    text_box = draw.textbbox((0, 0), watermark, font=font)
    text_width = text_box[2] - text_box[0]
    text_height = text_box[3] - text_box[1]
    step_x = max(text_width + 36, width // 2)
    step_y = max(text_height + 36, height // 4)
    for y in range(-step_y // 2, height + step_y, step_y):
        for x in range(-step_x // 3, width + step_x, step_x):
            draw.text(
                (x, y),
                watermark,
                font=font,
                fill=(255, 255, 255, 105),
                stroke_width=1,
                stroke_fill=(0, 0, 0, 110),
            )
    banner_height = min(
        height,
        max(font_size * 3, round(height * 0.16)),
    )
    draw.rectangle(
        (0, height - banner_height, width, height),
        fill=(0, 0, 0, 215),
    )
    banner = f"SYNTHETIC • {disclosure.strip()}"[:240]
    draw.text(
        (max(6, font_size // 2), height - banner_height + max(4, font_size // 3)),
        banner,
        font=font,
        fill=(255, 255, 255, 255),
    )
    return {
        "width": width,
        "height": height,
        "visible_disclosure": True,
        "watermark": watermark,
        "metadata_stripped": True,
    }


def generate_restricted_preview(
    source: Path,
    destination: Path,
    *,
    disclosure: str,
    maximum_dimension: int = 512,
    secret: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict:
    """Create a low-resolution, metadata-free JPEG with persistent visible disclosure.

    When a signing secret is supplied, a Studio-native invisible watermark is also
    embedded (independent of any provider behavior) and its signed disclosure claim is
    returned, so the preview carries both a visible banner and an in-band marker.
    """
    if not 128 <= maximum_dimension <= 1024:
        raise ValueError("preview maximum dimension must be between 128 and 1024")
    with Image.open(source) as opened:
        image = ImageOps.exif_transpose(opened).convert("RGB")
        image.thumbnail(
            (maximum_dimension, maximum_dimension),
            Image.Resampling.LANCZOS,
        )
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    details = _draw_disclosure(overlay, disclosure=disclosure)
    disclosed = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")

    invisible: dict | None = None
    embed_invisible = secret is not None and min(disclosed.size) >= _INVISIBLE_MIN_DIMENSION
    if embed_invisible:
        marked = synthetic_image.embed_array(np.asarray(disclosed, dtype=np.uint8), secret=secret)
        disclosed = Image.fromarray(marked, "RGB")

    destination.parent.mkdir(parents=True, exist_ok=True)
    disclosed.save(destination, "JPEG", quality=78, optimize=True)

    if embed_invisible:
        with Image.open(destination) as encoded:
            metrics = synthetic_image.detect_array(
                np.asarray(encoded.convert("RGB"), dtype=np.uint8),
                secret=secret,
            )
        if metrics["signal_detected"]:
            invisible = synthetic_image.sign_claim(
                secret=secret,
                disclosure=disclosure,
                context=context or {},
                signal={
                    "embedded": True,
                    "block": synthetic_image.BLOCK,
                    "post_write_correlation": metrics["correlation"],
                    "post_write_z_score": metrics["z_score"],
                },
            )
        else:
            # Defense in depth only; the visible banner and C2PA remain the primary
            # disclosures, so a marginal invisible marker must never fail the render.
            log.warning("invisible_disclosure_unverified_after_encoding")
    return {
        **details,
        "maximum_dimension": maximum_dimension,
        "invisible_disclosure": invisible,
    }


def generate_video_disclosure_overlay(
    destination: Path,
    *,
    width: int,
    height: int,
    disclosure: str,
) -> dict:
    """Create a transparent Studio-owned disclosure layer for every preview frame."""
    if width < 2 or height < 2 or width > 1024 or height > 1024:
        raise ValueError("video disclosure dimensions must be between 2 and 1024")
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    details = _draw_disclosure(overlay, disclosure=disclosure)
    destination.parent.mkdir(parents=True, exist_ok=True)
    overlay.save(destination, "PNG", optimize=True)
    return {**details, "persistent_every_frame": True}


def _draw_external_review_watermark(
    overlay: Image.Image,
    *,
    label: str,
) -> dict:
    width, height = overlay.size
    font_size = max(12, round(min(width, height) / 22))
    font = ImageFont.load_default(size=font_size)
    draw = ImageDraw.Draw(overlay)
    watermark = "IDENTITY MEDIA STUDIO - EXTERNAL REVIEW"
    text_box = draw.textbbox((0, 0), watermark, font=font)
    text_width = text_box[2] - text_box[0]
    text_height = text_box[3] - text_box[1]
    step_x = max(text_width + 32, width // 2)
    step_y = max(text_height + 44, height // 4)
    for y in range(-step_y // 2, height + step_y, step_y):
        for x in range(-step_x // 3, width + step_x, step_x):
            draw.text(
                (x, y),
                watermark,
                font=font,
                fill=(255, 255, 255, 105),
                stroke_width=1,
                stroke_fill=(0, 0, 0, 120),
            )
    banner_height = min(height, max(font_size * 3, round(height * 0.14)))
    draw.rectangle((0, height - banner_height, width, height), fill=(0, 0, 0, 220))
    banner = f"RESTRICTED REVIEW - {label.strip()}"[:240]
    draw.text(
        (max(6, font_size // 2), height - banner_height + max(4, font_size // 3)),
        banner,
        font=font,
        fill=(255, 255, 255, 255),
    )
    return {
        "width": width,
        "height": height,
        "visible_watermark": True,
        "watermark": watermark,
        "watermark_label": label,
        "metadata_stripped": True,
    }


def generate_external_review_image(
    source: Path,
    destination: Path,
    *,
    label: str,
    maximum_dimension: int = 1280,
) -> dict:
    """Create a metadata-free, downscaled image with a persistent review watermark."""
    if not 320 <= maximum_dimension <= 1920:
        raise ValueError("review-image maximum dimension must be between 320 and 1920")
    with Image.open(source) as opened:
        image = ImageOps.exif_transpose(opened).convert("RGB")
        image.thumbnail(
            (maximum_dimension, maximum_dimension),
            Image.Resampling.LANCZOS,
        )
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    details = _draw_external_review_watermark(overlay, label=label)
    disclosed = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
    destination.parent.mkdir(parents=True, exist_ok=True)
    disclosed.save(destination, "JPEG", quality=82, optimize=True, progressive=True)
    return {**details, "maximum_dimension": maximum_dimension}


def generate_external_review_overlay(
    destination: Path,
    *,
    width: int,
    height: int,
    label: str,
) -> dict:
    """Create the Studio-owned watermark layer used by video and audio proxies."""
    if width < 2 or height < 2 or width > 1920 or height > 1920:
        raise ValueError("review overlay dimensions must be between 2 and 1920")
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    details = _draw_external_review_watermark(overlay, label=label)
    destination.parent.mkdir(parents=True, exist_ok=True)
    overlay.save(destination, "PNG", optimize=True)
    return {**details, "persistent_every_frame": True}
