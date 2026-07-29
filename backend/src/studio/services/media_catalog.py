"""General media classification, metadata policy, and stream catalog helpers."""

import copy
import uuid
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import (
    Asset,
    MediaFile,
    MediaKind,
    MediaStream,
    MediaStreamType,
    PrivacyMode,
)

_IMAGE_EXTENSIONS = {
    ".avif",
    ".bmp",
    ".gif",
    ".heic",
    ".heif",
    ".jpeg",
    ".jpg",
    ".png",
    ".tif",
    ".tiff",
    ".webp",
}
_SENSITIVE_TAG_TERMS = {
    "address",
    "artist",
    "author",
    "comment",
    "copyright",
    "device",
    "gps",
    "location",
    "owner",
    "serial",
}


def classify_media(probe: dict, *, mime_type: str | None, filename: str) -> MediaKind:
    mime = (mime_type or "").lower()
    suffix = Path(filename).suffix.lower()
    streams = probe.get("streams", [])
    has_audio = any(stream.get("codec_type") == "audio" for stream in streams)
    has_video = any(stream.get("codec_type") == "video" for stream in streams)
    if mime.startswith("image/") or suffix in _IMAGE_EXTENSIONS:
        return MediaKind.IMAGE
    if has_audio and has_video:
        return MediaKind.COMPOUND
    if has_video:
        return MediaKind.VIDEO
    if has_audio:
        return MediaKind.AUDIO
    return MediaKind.UNKNOWN


def _safe_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _fraction(value) -> tuple[int | None, int | None]:
    try:
        numerator, denominator = str(value).split("/", 1)
        denominator_int = int(denominator)
        if denominator_int == 0:
            return None, None
        return int(numerator), denominator_int
    except (AttributeError, TypeError, ValueError):
        return None, None


def _duration_ms(value) -> int | None:
    try:
        return round(float(value) * 1000)
    except (TypeError, ValueError):
        return None


def _sanitize_tags(tags: dict, mode: PrivacyMode) -> dict:
    if mode == PrivacyMode.PRESERVE:
        return dict(tags)
    if mode == PrivacyMode.STRIP_ALL:
        return {}
    return {
        key: value
        for key, value in tags.items()
        if not any(term in key.casefold() for term in _SENSITIVE_TAG_TERMS)
    }


def sanitize_metadata(value, mode: PrivacyMode):
    """Apply the media privacy policy recursively to imported sidecar metadata."""
    if mode == PrivacyMode.STRIP_ALL:
        return {} if isinstance(value, dict) else []
    if isinstance(value, dict):
        return {
            str(key): sanitize_metadata(item, mode)
            for key, item in value.items()
            if mode == PrivacyMode.PRESERVE
            or not any(term in str(key).casefold() for term in _SENSITIVE_TAG_TERMS)
        }
    if isinstance(value, list):
        return [sanitize_metadata(item, mode) for item in value]
    return value


def _json_value(value):
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, bytes):
        return {"byte_length": len(value)}
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    try:
        return float(value)
    except (TypeError, ValueError):
        return str(value)


def image_metadata(path: Path, mode: PrivacyMode) -> dict:
    """Extract common EXIF/IPTC/XMP fields without requiring external binaries."""
    from PIL import ExifTags, Image, IptcImagePlugin

    with Image.open(path) as image:
        raw_exif = image.getexif()
        exif = {
            ExifTags.TAGS.get(key, str(key)): _json_value(value) for key, value in raw_exif.items()
        }
        try:
            gps_ifd = raw_exif.get_ifd(ExifTags.IFD.GPSInfo)
            if gps_ifd:
                exif["GPSInfo"] = {
                    ExifTags.GPSTAGS.get(key, str(key)): _json_value(value)
                    for key, value in gps_ifd.items()
                }
        except (AttributeError, KeyError, TypeError, ValueError):
            pass
        try:
            iptc_raw = IptcImagePlugin.getiptcinfo(image) or {}
            iptc = {
                ":".join(str(part) for part in key): _json_value(value)
                for key, value in iptc_raw.items()
            }
        except (OSError, SyntaxError, TypeError, ValueError):
            iptc = {}
        try:
            xmp = _json_value(image.getxmp())
        except (AttributeError, OSError, SyntaxError, TypeError, ValueError):
            xmp = {}
        icc = image.info.get("icc_profile")
        details = {
            "image": {
                "format": image.format,
                "mode": image.mode,
                "width": image.width,
                "height": image.height,
                "icc_profile_bytes": len(icc) if isinstance(icc, bytes) else 0,
                "perceptual_hash": _difference_hash(image),
            },
            "exif": exif,
            "iptc": iptc,
            "xmp": xmp,
        }
    sanitized = sanitize_metadata(details, mode)
    return sanitized if isinstance(sanitized, dict) else {}


def _difference_hash(image) -> str:
    """Small orientation-aware perceptual hash for near-duplicate lookup."""
    from PIL import ImageOps

    normalized = ImageOps.exif_transpose(image).convert("L").resize((9, 8))
    pixels = list(normalized.get_flattened_data())
    bits = 0
    for row in range(8):
        for column in range(8):
            bits = (bits << 1) | (pixels[row * 9 + column] > pixels[row * 9 + column + 1])
    return f"{bits:016x}"


def generate_photo_renditions(path: Path, out_dir: Path) -> dict[str, dict]:
    """Create metadata-free, orientation-correct browser preview and thumbnail."""
    from io import BytesIO

    from PIL import Image, ImageCms, ImageOps

    out_dir.mkdir(parents=True, exist_ok=True)
    outputs: dict[str, dict] = {}
    with Image.open(path) as source:
        normalized = ImageOps.exif_transpose(source)
        icc = source.info.get("icc_profile")
        if isinstance(icc, bytes):
            with suppress(ImageCms.PyCMSError, OSError, ValueError):
                normalized = ImageCms.profileToProfile(
                    normalized,
                    ImageCms.ImageCmsProfile(BytesIO(icc)),
                    ImageCms.createProfile("sRGB"),
                    outputMode="RGB",
                )
        if normalized.mode not in {"RGB", "L"}:
            normalized = normalized.convert("RGBA")
            background = Image.new("RGB", normalized.size, "white")
            background.paste(normalized, mask=normalized.getchannel("A"))
            normalized = background
        elif normalized.mode == "L":
            normalized = normalized.convert("RGB")
        for key, maximum, quality in (
            ("preview", 2048, 90),
            ("thumbnail", 512, 84),
        ):
            rendered = normalized.copy()
            rendered.thumbnail((maximum, maximum), Image.Resampling.LANCZOS)
            output = out_dir / f"{key}.jpg"
            rendered.save(
                output,
                format="JPEG",
                quality=quality,
                optimize=True,
                progressive=True,
            )
            outputs[key] = {
                "path": output,
                "width": rendered.width,
                "height": rendered.height,
            }
    return outputs


def crop_photo_region(
    path: Path,
    region: dict,
    output: Path,
    *,
    margin: float = 0.2,
    maximum: int = 1024,
) -> dict:
    """Create a metadata-free review crop around a pixel-space region."""
    from PIL import Image, ImageOps

    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
        x = float(region.get("x", 0))
        y = float(region.get("y", 0))
        width = max(1.0, float(region.get("width", 1)))
        height = max(1.0, float(region.get("height", 1)))
        pad_x, pad_y = width * margin, height * margin
        bounds = (
            max(0, round(x - pad_x)),
            max(0, round(y - pad_y)),
            min(image.width, round(x + width + pad_x)),
            min(image.height, round(y + height + pad_y)),
        )
        crop = image.crop(bounds)
        crop.thumbnail((maximum, maximum), Image.Resampling.LANCZOS)
        output.parent.mkdir(parents=True, exist_ok=True)
        crop.save(output, "JPEG", quality=92, optimize=True, progressive=True)
        return {
            "width": crop.width,
            "height": crop.height,
            "source_bounds": {
                "x": bounds[0],
                "y": bounds[1],
                "width": bounds[2] - bounds[0],
                "height": bounds[3] - bounds[1],
            },
        }


def render_photo_redaction(
    path: Path,
    regions: list[dict],
    output: Path,
    *,
    mode: str,
) -> dict:
    """Render a privacy treatment against selected, normalized identity regions."""
    from PIL import Image, ImageFilter, ImageOps, ImageStat

    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
        source_width = image.width
        source_height = image.height
        region_bounds: list[tuple[int, int, int, int]] = []
        for region in regions:
            normalized = region.get("normalized")
            if not isinstance(normalized, dict):
                raise ValueError("photo privacy treatment requires a normalized face region")
            left = max(0, round(float(normalized["x"]) * source_width))
            top = max(0, round(float(normalized["y"]) * source_height))
            right = min(
                source_width,
                round(
                    (float(normalized["x"]) + float(normalized["width"]))
                    * source_width
                ),
            )
            bottom = min(
                source_height,
                round(
                    (float(normalized["y"]) + float(normalized["height"]))
                    * source_height
                ),
            )
            if right > left and bottom > top:
                region_bounds.append((left, top, right, bottom))
        if not region_bounds:
            raise ValueError("photo privacy treatment has no usable identity regions")

        applied: list[dict] = []
        crop_bounds: dict | None = None
        if mode == "crop":
            union_left = min(bounds[0] for bounds in region_bounds)
            union_top = min(bounds[1] for bounds in region_bounds)
            union_right = max(bounds[2] for bounds in region_bounds)
            union_bottom = max(bounds[3] for bounds in region_bounds)
            padding_ratio = 0.2
            pad_x = round((union_right - union_left) * padding_ratio)
            pad_y = round((union_bottom - union_top) * padding_ratio)
            bounds = (
                max(0, union_left - pad_x),
                max(0, union_top - pad_y),
                min(source_width, union_right + pad_x),
                min(source_height, union_bottom + pad_y),
            )
            image = image.crop(bounds)
            crop_bounds = {
                "x": bounds[0],
                "y": bounds[1],
                "width": bounds[2] - bounds[0],
                "height": bounds[3] - bounds[1],
                "context_padding_ratio": padding_ratio,
            }
            applied = [
                {
                    "x": left,
                    "y": top,
                    "width": right - left,
                    "height": bottom - top,
                }
                for left, top, right, bottom in region_bounds
            ]
        else:
            for left, top, right, bottom in region_bounds:
                bounds = (left, top, right, bottom)
                region_image = image.crop(bounds)
                applied_region = {
                    "x": left,
                    "y": top,
                    "width": right - left,
                    "height": bottom - top,
                }
                if mode == "blur":
                    radius = max(8, round(max(region_image.size) / 8))
                    rendered = region_image.filter(ImageFilter.GaussianBlur(radius=radius))
                elif mode == "pixelate":
                    tiny = region_image.resize(
                        (
                            max(1, region_image.width // 18),
                            max(1, region_image.height // 18),
                        ),
                        Image.Resampling.BILINEAR,
                    )
                    rendered = tiny.resize(region_image.size, Image.Resampling.NEAREST)
                elif mode == "black":
                    rendered = Image.new("RGB", region_image.size, "black")
                elif mode == "remove":
                    # This is intentionally non-generative. Sample only outside the
                    # selected region and replace every selected pixel with an opaque,
                    # locally neutral color so the original face cannot bleed through.
                    margin = max(4, round(max(region_image.size) * 0.2))
                    outer = (
                        max(0, left - margin),
                        max(0, top - margin),
                        min(source_width, right + margin),
                        min(source_height, bottom + margin),
                    )
                    strips = [
                        (outer[0], outer[1], outer[2], top),
                        (outer[0], bottom, outer[2], outer[3]),
                        (outer[0], top, left, bottom),
                        (right, top, outer[2], bottom),
                    ]
                    totals = [0.0, 0.0, 0.0]
                    sample_count = 0
                    for strip in strips:
                        if strip[2] <= strip[0] or strip[3] <= strip[1]:
                            continue
                        sample = image.crop(strip)
                        pixels = sample.width * sample.height
                        sums = ImageStat.Stat(sample).sum
                        for channel in range(3):
                            totals[channel] += sums[channel]
                        sample_count += pixels
                    fill = (
                        tuple(round(value / sample_count) for value in totals)
                        if sample_count
                        else (96, 96, 96)
                    )
                    rendered = Image.new("RGB", region_image.size, fill)
                    applied_region["fill_rgb"] = list(fill)
                    applied_region["method"] = "surrounding-color-opaque-fill"
                else:
                    raise ValueError(f"unsupported redaction mode {mode!r}")
                image.paste(rendered, bounds)
                applied.append(applied_region)
        output.parent.mkdir(parents=True, exist_ok=True)
        image.save(output, "JPEG", quality=94, optimize=True, progressive=True)
        return {
            "width": image.width,
            "height": image.height,
            "source_width": source_width,
            "source_height": source_height,
            "mode": mode,
            "applied_regions": applied,
            "crop_bounds": crop_bounds,
            "metadata_stripped": True,
        }


def image_orientation(metadata: dict) -> int | None:
    value = (metadata.get("exif") or {}).get("Orientation")
    try:
        orientation_value = int(value)
    except (TypeError, ValueError):
        return None
    return {
        1: 0,
        2: 0,
        3: 180,
        4: 180,
        5: 90,
        6: 90,
        7: 270,
        8: 270,
    }.get(orientation_value)


def image_captured_at(metadata: dict) -> datetime | None:
    exif = metadata.get("exif") or {}
    for key in ("DateTimeOriginal", "DateTimeDigitized", "DateTime"):
        value = exif.get(key)
        if not value:
            continue
        try:
            return datetime.strptime(str(value), "%Y:%m:%d %H:%M:%S").replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def image_gps(metadata: dict, mode: PrivacyMode) -> dict:
    if mode != PrivacyMode.PRESERVE:
        return {}
    value = (metadata.get("exif") or {}).get("GPSInfo")
    return value if isinstance(value, dict) else {}


def sanitize_probe(probe: dict, mode: PrivacyMode) -> dict:
    sanitized = copy.deepcopy(probe)
    format_data = sanitized.get("format")
    if isinstance(format_data, dict):
        format_data["tags"] = _sanitize_tags(
            format_data.get("tags") if isinstance(format_data.get("tags"), dict) else {},
            mode,
        )
    for stream in sanitized.get("streams", []):
        if isinstance(stream, dict):
            stream["tags"] = _sanitize_tags(
                stream.get("tags") if isinstance(stream.get("tags"), dict) else {},
                mode,
            )
    return sanitized


def extracted_metadata(probe: dict, mode: PrivacyMode) -> dict:
    format_data = probe.get("format") if isinstance(probe.get("format"), dict) else {}
    format_tags = _sanitize_tags(
        format_data.get("tags") if isinstance(format_data.get("tags"), dict) else {},
        mode,
    )
    return {
        "format_name": format_data.get("format_name"),
        "format_long_name": format_data.get("format_long_name"),
        "bit_rate": _safe_int(format_data.get("bit_rate")),
        "tags": format_tags,
        "stream_count": len(probe.get("streams", [])),
        "metadata_policy": mode.value,
    }


def captured_at(probe: dict) -> datetime | None:
    format_data = probe.get("format") if isinstance(probe.get("format"), dict) else {}
    candidates = [
        (format_data.get("tags") or {}).get("creation_time"),
        *[
            (stream.get("tags") or {}).get("creation_time")
            for stream in probe.get("streams", [])
            if isinstance(stream, dict)
        ],
    ]
    for value in candidates:
        if not value:
            continue
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            continue
    return None


def orientation(probe: dict) -> int | None:
    for stream in probe.get("streams", []):
        tags = stream.get("tags") if isinstance(stream.get("tags"), dict) else {}
        rotation = _safe_int(tags.get("rotate"))
        if rotation is not None:
            return rotation % 360
        for side_data in stream.get("side_data_list") or []:
            rotation = _safe_int(side_data.get("rotation"))
            if rotation is not None:
                return rotation % 360
    return None


def gps_metadata(probe: dict, mode: PrivacyMode) -> dict:
    if mode != PrivacyMode.PRESERVE:
        return {}
    format_data = probe.get("format") if isinstance(probe.get("format"), dict) else {}
    tags = format_data.get("tags") if isinstance(format_data.get("tags"), dict) else {}
    return {
        key: value
        for key, value in tags.items()
        if "location" in key.casefold() or "gps" in key.casefold()
    }


async def sync_streams(
    session: AsyncSession,
    media: MediaFile,
    source: Asset,
    probe: dict,
) -> list[MediaStream]:
    await session.execute(
        sa.delete(MediaStream).where(
            MediaStream.media_file_id == media.id,
            MediaStream.asset_id == source.id,
        )
    )
    rows: list[MediaStream] = []
    for position, stream in enumerate(probe.get("streams", [])):
        raw_type = str(stream.get("codec_type") or "data")
        codec = str(stream.get("codec_name") or "")
        tags = stream.get("tags") if isinstance(stream.get("tags"), dict) else {}
        is_timecode = codec.casefold() in {"tmcd", "timecode"} or any(
            "timecode" in str(key).casefold() for key in tags
        )
        stream_type = {
            "audio": MediaStreamType.AUDIO,
            "video": MediaStreamType.VIDEO,
            "subtitle": MediaStreamType.CAPTION,
            "data": (MediaStreamType.TIMECODE if is_timecode else MediaStreamType.METADATA),
        }.get(raw_type, MediaStreamType.DATA)
        time_num, time_den = _fraction(stream.get("time_base"))
        rate_num, rate_den = _fraction(stream.get("avg_frame_rate") or stream.get("r_frame_rate"))
        parsed_index = _safe_int(stream.get("index"))
        row = MediaStream(
            id=uuid.uuid4(),
            media_file_id=media.id,
            asset_id=source.id,
            stream_index=position if parsed_index is None else parsed_index,
            type=stream_type,
            codec=stream.get("codec_name"),
            language=tags.get("language"),
            duration_ms=_duration_ms(stream.get("duration")),
            time_base_num=time_num,
            time_base_den=time_den,
            frame_rate_num=rate_num,
            frame_rate_den=rate_den,
            width=_safe_int(stream.get("width")),
            height=_safe_int(stream.get("height")),
            sample_rate=_safe_int(stream.get("sample_rate")),
            channels=_safe_int(stream.get("channels")),
            color_space=stream.get("color_space"),
            metadata_json={
                "tags": _sanitize_tags(tags, media.privacy_mode),
                "disposition": stream.get("disposition") or {},
                "side_data_list": stream.get("side_data_list") or [],
            },
        )
        session.add(row)
        rows.append(row)
    await session.flush()
    return rows
