"""Deterministic visual contact sheets and structured identity appearance reports."""

from __future__ import annotations

import csv
import io
import json
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps


def render_contact_sheet(
    appearances: list[dict],
    crop_paths: dict[str, Path],
    output: Path,
    *,
    identity_name: str,
    project_name: str,
    maximum_items: int = 100,
) -> dict:
    """Render bounded visual/audio appearance cards without reading unlisted paths."""
    if not 1 <= maximum_items <= 200:
        raise ValueError("contact-sheet maximum items must be between 1 and 200")
    shown = appearances[:maximum_items]
    columns = 4
    tile_width, tile_height = 300, 245
    header_height = 110
    rows = max(1, (len(shown) + columns - 1) // columns)
    canvas = Image.new(
        "RGB",
        (columns * tile_width, header_height + rows * tile_height),
        (18, 18, 22),
    )
    draw = ImageDraw.Draw(canvas)
    title_font = ImageFont.load_default(size=24)
    body_font = ImageFont.load_default(size=15)
    small_font = ImageFont.load_default(size=12)
    draw.text((18, 16), identity_name[:100], font=title_font, fill=(250, 250, 250))
    draw.text(
        (18, 50),
        f"Identity appearance contact sheet - {project_name}"[:180],
        font=body_font,
        fill=(180, 180, 190),
    )
    draw.text(
        (18, 76),
        f"Showing {len(shown)} of {len(appearances)} appearances",
        font=small_font,
        fill=(130, 130, 145),
    )
    for index, appearance in enumerate(shown):
        column = index % columns
        row = index // columns
        left = column * tile_width
        top = header_height + row * tile_height
        draw.rectangle(
            (left + 7, top + 7, left + tile_width - 7, top + tile_height - 7),
            fill=(28, 28, 34),
            outline=(66, 66, 78),
            width=1,
        )
        image_bounds = (left + 16, top + 16, left + tile_width - 16, top + 172)
        crop_path = crop_paths.get(appearance["observation_id"])
        rendered_crop = False
        if crop_path is not None:
            try:
                with Image.open(crop_path) as opened:
                    crop = ImageOps.exif_transpose(opened).convert("RGB")
                    crop = ImageOps.fit(
                        crop,
                        (
                            image_bounds[2] - image_bounds[0],
                            image_bounds[3] - image_bounds[1],
                        ),
                        method=Image.Resampling.LANCZOS,
                    )
                canvas.paste(crop, image_bounds[:2])
                rendered_crop = True
            except (OSError, ValueError):
                rendered_crop = False
        if not rendered_crop:
            draw.rectangle(image_bounds, fill=(38, 38, 46))
            modality = str(appearance["modality"]).replace("_", " ").upper()
            text_box = draw.textbbox((0, 0), modality, font=body_font)
            draw.text(
                (
                    image_bounds[0]
                    + (image_bounds[2] - image_bounds[0] - (text_box[2] - text_box[0])) // 2,
                    image_bounds[1]
                    + (image_bounds[3] - image_bounds[1] - (text_box[3] - text_box[1]))
                    // 2,
                ),
                modality,
                font=body_font,
                fill=(175, 165, 220),
            )
        media_name = str(appearance.get("media_name") or "Unlinked media")
        draw.text(
            (left + 16, top + 182),
            media_name[:36],
            font=body_font,
            fill=(238, 238, 242),
        )
        timing = appearance.get("timecode") or "still / untimed"
        detail = (
            f"{str(appearance['modality']).replace('_', ' ')} | {timing} | "
            f"quality {appearance.get('quality_score') if appearance.get('quality_score') is not None else '-'}"
        )
        draw.text(
            (left + 16, top + 210),
            detail[:54],
            font=small_font,
            fill=(145, 145, 158),
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output, "JPEG", quality=88, optimize=True, progressive=True)
    return {
        "width": canvas.width,
        "height": canvas.height,
        "columns": columns,
        "appearance_count": len(appearances),
        "shown_count": len(shown),
        "truncated": len(shown) < len(appearances),
        "metadata_stripped": True,
    }


def _csv_bytes(appearances: list[dict]) -> bytes:
    fields = [
        "observation_id",
        "modality",
        "project_id",
        "media_file_id",
        "media_name",
        "media_kind",
        "start_ms",
        "end_ms",
        "timecode",
        "quality_score",
        "engine_id",
        "engine_version",
        "evidence_asset_id",
        "created_at",
    ]
    text = io.StringIO(newline="")
    writer = csv.DictWriter(text, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(appearances)
    return text.getvalue().encode("utf-8-sig")


def package_appearance_report(
    destination: Path,
    *,
    contact_sheet: Path,
    appearances: list[dict],
    identity: dict,
    project: dict,
    manifest: dict,
) -> dict:
    """Create a portable ZIP with visual, JSON, CSV, and signed-manifest evidence."""
    appearance_json = json.dumps(
        {
            "schema": "identity-media-studio.identity-appearances.v1",
            "identity": identity,
            "project": project,
            "appearances": appearances,
        },
        indent=2,
        sort_keys=True,
        ensure_ascii=False,
    ).encode("utf-8")
    csv_bytes = _csv_bytes(appearances)
    manifest_bytes = json.dumps(
        manifest,
        indent=2,
        sort_keys=True,
        ensure_ascii=False,
    ).encode("utf-8")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(
        destination,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=9,
    ) as archive:
        archive.write(contact_sheet, "contact-sheet.jpg")
        archive.writestr("appearances.json", appearance_json)
        archive.writestr("appearances.csv", csv_bytes)
        archive.writestr("manifest.json", manifest_bytes)
    return {
        "entry_count": 4,
        "appearance_count": len(appearances),
        "files": [
            "contact-sheet.jpg",
            "appearances.json",
            "appearances.csv",
            "manifest.json",
        ],
    }
