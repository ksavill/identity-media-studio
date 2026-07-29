"""Pure helpers for versioned, frame-native edit timeline snapshots."""

from __future__ import annotations

import re
from copy import deepcopy
from decimal import Decimal, localcontext
from html import escape
from math import isfinite


class TimelineValidationError(ValueError):
    """Raised when a timeline cannot be normalized onto its sequence frame grid."""


RENDERABLE_VIDEO_EFFECTS = frozenset(
    {"transform", "crop", "opacity", "blur", "pixelate", "title"}
)
RENDERABLE_AUDIO_EFFECTS = frozenset({"speech_mute", "volume", "pan", "fade"})
RENDERABLE_CLIP_EFFECTS = RENDERABLE_VIDEO_EFFECTS | RENDERABLE_AUDIO_EFFECTS
_TITLE_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def _effect_number(
    effect_type: str,
    parameters: dict,
    name: str,
    *,
    minimum: float,
    maximum: float,
) -> float:
    value = parameters.get(name)
    if isinstance(value, bool):
        raise TimelineValidationError(f"{effect_type} effect {name} must be a number")
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise TimelineValidationError(f"{effect_type} effect {name} must be a number") from None
    if not isfinite(result) or result < minimum or result > maximum:
        raise TimelineValidationError(
            f"{effect_type} effect {name} must be between {minimum:g} and {maximum:g}"
        )
    return result


def normalize_clip_effects(effects: list[dict]) -> list[dict]:
    """Validate and canonicalize the deterministic rendered-effect subset."""
    if len(effects) > 16:
        raise TimelineValidationError("a clip cannot contain more than 16 effects")
    normalized = deepcopy(effects)
    for effect in normalized:
        effect_type = str(effect.get("type") or "")
        if effect_type not in RENDERABLE_CLIP_EFFECTS:
            continue
        parameters = dict(effect.get("parameters") or {})
        unexpected = set(parameters)
        if effect_type == "transform":
            expected = {"position_x", "position_y", "scale", "rotation_degrees"}
            unexpected -= expected
            missing = expected - set(parameters)
            if unexpected or missing:
                details = []
                if missing:
                    details.append(f"missing {', '.join(sorted(missing))}")
                if unexpected:
                    details.append(f"unsupported {', '.join(sorted(unexpected))}")
                raise TimelineValidationError(
                    "transform effect parameters are invalid: " + "; ".join(details)
                )
            effect["parameters"] = {
                "position_x": _effect_number(
                    effect_type,
                    parameters,
                    "position_x",
                    minimum=-1,
                    maximum=1,
                ),
                "position_y": _effect_number(
                    effect_type,
                    parameters,
                    "position_y",
                    minimum=-1,
                    maximum=1,
                ),
                "scale": _effect_number(
                    effect_type,
                    parameters,
                    "scale",
                    minimum=0.1,
                    maximum=4,
                ),
                "rotation_degrees": _effect_number(
                    effect_type,
                    parameters,
                    "rotation_degrees",
                    minimum=-180,
                    maximum=180,
                ),
            }
        elif effect_type == "crop":
            expected = {"left", "top", "width", "height"}
            unexpected -= expected
            if unexpected:
                raise TimelineValidationError(
                    f"crop effect has unsupported parameters: {', '.join(sorted(unexpected))}"
                )
            left = _effect_number(
                effect_type,
                parameters,
                "left",
                minimum=0,
                maximum=0.95,
            )
            top = _effect_number(
                effect_type,
                parameters,
                "top",
                minimum=0,
                maximum=0.95,
            )
            width = _effect_number(
                effect_type,
                parameters,
                "width",
                minimum=0.05,
                maximum=1,
            )
            height = _effect_number(
                effect_type,
                parameters,
                "height",
                minimum=0.05,
                maximum=1,
            )
            if left + width > 1.0000001 or top + height > 1.0000001:
                raise TimelineValidationError("crop effect must remain inside the frame")
            effect["parameters"] = {
                "left": left,
                "top": top,
                "width": width,
                "height": height,
            }
        elif effect_type == "opacity":
            if set(parameters) != {"value"}:
                raise TimelineValidationError("opacity effect requires only the value parameter")
            effect["parameters"] = {
                "value": _effect_number(
                    effect_type,
                    parameters,
                    "value",
                    minimum=0,
                    maximum=1,
                )
            }
        elif effect_type == "blur":
            if set(parameters) != {"radius"}:
                raise TimelineValidationError("blur effect requires only the radius parameter")
            radius = _effect_number(
                effect_type,
                parameters,
                "radius",
                minimum=1,
                maximum=50,
            )
            if not radius.is_integer():
                raise TimelineValidationError("blur effect radius must be an integer")
            effect["parameters"] = {"radius": int(radius)}
        elif effect_type == "pixelate":
            if set(parameters) != {"block_size"}:
                raise TimelineValidationError(
                    "pixelate effect requires only the block_size parameter"
                )
            block_size = _effect_number(
                effect_type,
                parameters,
                "block_size",
                minimum=2,
                maximum=64,
            )
            if not block_size.is_integer():
                raise TimelineValidationError("pixelate effect block_size must be an integer")
            effect["parameters"] = {"block_size": int(block_size)}
        elif effect_type == "title":
            expected = {
                "text",
                "layout",
                "size",
                "font_color",
                "background_color",
                "background_opacity",
            }
            unexpected = set(parameters) - expected
            missing = expected - set(parameters)
            if unexpected or missing:
                details = []
                if missing:
                    details.append(f"missing {', '.join(sorted(missing))}")
                if unexpected:
                    details.append(f"unsupported {', '.join(sorted(unexpected))}")
                raise TimelineValidationError(
                    "title effect parameters are invalid: " + "; ".join(details)
                )
            text = str(parameters["text"]).strip()
            if not text or len(text) > 200:
                raise TimelineValidationError("title effect text must contain 1 to 200 characters")
            if any(ord(character) < 32 and character not in "\n\t" for character in text):
                raise TimelineValidationError("title effect text contains control characters")
            lines = text.expandtabs(4).splitlines()
            if len(lines) > 2 or any(len(line) > 80 for line in lines):
                raise TimelineValidationError(
                    "title effect supports at most two lines of 80 characters"
                )
            layout = str(parameters["layout"])
            if layout not in {"title", "lower_third"}:
                raise TimelineValidationError(
                    "title effect layout must be title or lower_third"
                )
            colors = {}
            for name in ("font_color", "background_color"):
                value = str(parameters[name])
                if not _TITLE_COLOR_RE.fullmatch(value):
                    raise TimelineValidationError(
                        f"title effect {name} must be a six-digit hex color"
                    )
                colors[name] = value.upper()
            effect["parameters"] = {
                "text": text,
                "layout": layout,
                "size": _effect_number(
                    effect_type,
                    parameters,
                    "size",
                    minimum=0.02,
                    maximum=0.15,
                ),
                **colors,
                "background_opacity": _effect_number(
                    effect_type,
                    parameters,
                    "background_opacity",
                    minimum=0,
                    maximum=1,
                ),
            }
        elif effect_type == "speech_mute":
            if set(parameters) != {"source_start_frame", "source_end_frame"}:
                raise TimelineValidationError(
                    "speech_mute effect requires source_start_frame and source_end_frame"
                )
            if any(
                isinstance(parameters[name], bool)
                or not isinstance(parameters[name], int)
                for name in ("source_start_frame", "source_end_frame")
            ):
                raise TimelineValidationError(
                    "speech_mute effect positions must be integer frames"
                )
            source_start = int(parameters["source_start_frame"])
            source_end = int(parameters["source_end_frame"])
            if source_start < 0 or source_end <= source_start:
                raise TimelineValidationError(
                    "speech_mute source_end_frame must be after its non-negative start"
                )
            effect["parameters"] = {
                "source_start_frame": source_start,
                "source_end_frame": source_end,
            }
        elif effect_type == "volume":
            if set(parameters) != {"gain_db"}:
                raise TimelineValidationError(
                    "volume effect requires only the gain_db parameter"
                )
            effect["parameters"] = {
                "gain_db": _effect_number(
                    effect_type,
                    parameters,
                    "gain_db",
                    minimum=-60,
                    maximum=24,
                )
            }
        elif effect_type == "pan":
            if set(parameters) != {"balance"}:
                raise TimelineValidationError(
                    "pan effect requires only the balance parameter"
                )
            effect["parameters"] = {
                "balance": _effect_number(
                    effect_type,
                    parameters,
                    "balance",
                    minimum=-1,
                    maximum=1,
                )
            }
        elif effect_type == "fade":
            if set(parameters) != {"in_frames", "out_frames"}:
                raise TimelineValidationError(
                    "fade effect requires in_frames and out_frames"
                )
            values = {}
            for name in ("in_frames", "out_frames"):
                value = parameters[name]
                if isinstance(value, bool) or not isinstance(value, int):
                    raise TimelineValidationError(
                        f"fade effect {name} must be an integer frame count"
                    )
                if value < 0 or value > 1_000_000:
                    raise TimelineValidationError(
                        f"fade effect {name} must be between 0 and 1000000 frames"
                    )
                values[name] = int(value)
            effect["parameters"] = values
    for unique_type in ("transform", "volume", "pan", "fade"):
        if sum(
            str(effect.get("type") or "") == unique_type
            for effect in normalized
        ) > 1:
            raise TimelineValidationError(
                f"a clip cannot contain more than one {unique_type} effect"
            )
    return normalized


def renderable_clip_effects(effects: list[dict]) -> list[dict]:
    """Return enabled effects or reject effects the renderer cannot yet honor."""
    normalized = normalize_clip_effects(effects)
    enabled = [effect for effect in normalized if effect.get("enabled", True)]
    unsupported = sorted(
        {str(effect.get("type") or "") for effect in enabled} - RENDERABLE_CLIP_EFFECTS
    )
    if unsupported:
        raise TimelineValidationError(
            f"renderer does not support enabled effects: {', '.join(unsupported)}"
        )
    return enabled


def _round_ratio(numerator: int, denominator: int) -> int:
    if denominator <= 0:
        raise ValueError("denominator must be positive")
    if numerator < 0:
        raise ValueError("timeline positions cannot be negative")
    quotient, remainder = divmod(numerator, denominator)
    return quotient + (1 if remainder * 2 >= denominator else 0)


def milliseconds_to_frames(
    milliseconds: int,
    frame_rate_num: int,
    frame_rate_den: int,
) -> int:
    """Map elapsed milliseconds to the nearest frame without binary floats."""
    return _round_ratio(
        int(milliseconds) * int(frame_rate_num),
        1000 * int(frame_rate_den),
    )


def frames_to_milliseconds(
    frames: int,
    frame_rate_num: int,
    frame_rate_den: int,
) -> int:
    """Map a frame position to the nearest display millisecond."""
    return _round_ratio(
        int(frames) * 1000 * int(frame_rate_den),
        int(frame_rate_num),
    )


def frames_to_seconds_text(
    frames: int,
    frame_rate_num: int,
    frame_rate_den: int,
) -> str:
    """Return a stable decimal timestamp suitable for FFmpeg arguments."""
    if frames < 0:
        raise ValueError("timeline positions cannot be negative")
    with localcontext() as context:
        context.prec = 28
        seconds = Decimal(int(frames)) * Decimal(int(frame_rate_den)) / Decimal(int(frame_rate_num))
        return f"{seconds:.12f}"


def _clip_timeline_end(clip: dict) -> int:
    return int(clip["timeline_start_frame"]) + (
        int(clip["source_end_frame"]) - int(clip["source_start_frame"])
    )


def scope_snapshot(
    snapshot: dict,
    *,
    scope_type: str,
    scope_id: str | None,
) -> tuple[dict, dict]:
    """Select and rebase an exact clip/chapter range from a normalized snapshot."""
    scoped = deepcopy(snapshot)
    primary_track = next(
        (
            track
            for track in scoped.get("tracks", [])
            if track.get("kind") == "video" and not track.get("muted")
        ),
        None,
    )
    if primary_track is None:
        raise TimelineValidationError("timeline has no active video track")
    clips = [
        clip
        for clip in primary_track.get("clips", [])
        if clip.get("enabled", True)
    ]
    if scope_type == "full":
        if scope_id is not None:
            raise TimelineValidationError("full sequence scope cannot include an ID")
        return scoped, {"type": "full", "id": None, "label": None}
    if scope_type == "clip":
        selected = next(
            (clip for clip in clips if str(clip.get("id")) == str(scope_id)),
            None,
        )
        if selected is None:
            raise TimelineValidationError("selected clip is not active in this revision")
        range_start = int(selected["timeline_start_frame"])
        range_end = _clip_timeline_end(selected)
        label = str(selected.get("name") or "Clip")
    elif scope_type == "chapter":
        selected = next(
            (
                chapter
                for chapter in scoped.get("chapters", [])
                if str(chapter.get("id")) == str(scope_id)
            ),
            None,
        )
        if selected is None:
            raise TimelineValidationError("selected chapter is not in this revision")
        range_start = int(selected["start_frame"])
        range_end = int(selected["end_frame"])
        label = str(selected.get("title") or "Chapter")
    else:
        raise TimelineValidationError(f"unsupported render scope {scope_type!r}")
    if range_start < 0 or range_end <= range_start:
        raise TimelineValidationError("render scope has an invalid frame range")

    for track in scoped.get("tracks", []):
        selected_clips = []
        for clip in track.get("clips", []):
            clip_start = int(clip["timeline_start_frame"])
            clip_end = _clip_timeline_end(clip)
            overlap_start = max(range_start, clip_start)
            overlap_end = min(range_end, clip_end)
            if overlap_end <= overlap_start or not clip.get("enabled", True):
                continue
            clip["source_start_frame"] = int(clip["source_start_frame"]) + (
                overlap_start - clip_start
            )
            clip["source_end_frame"] = int(clip["source_start_frame"]) + (
                overlap_end - overlap_start
            )
            clip["timeline_start_frame"] = overlap_start - range_start
            selected_clips.append(clip)
        track["clips"] = selected_clips
    if not any(
        track.get("clips")
        for track in scoped.get("tracks", [])
        if track.get("kind") == "video" and not track.get("muted")
    ):
        raise TimelineValidationError("render scope does not intersect an active video clip")

    scoped_captions = []
    for caption in scoped.get("captions", []):
        start = max(range_start, int(caption["start_frame"]))
        end = min(range_end, int(caption["end_frame"]))
        if end <= start:
            continue
        caption["start_frame"] = start - range_start
        caption["end_frame"] = end - range_start
        scoped_captions.append(caption)
    scoped["captions"] = scoped_captions

    scoped_chapters = []
    for chapter in scoped.get("chapters", []):
        start = max(range_start, int(chapter["start_frame"]))
        end = min(range_end, int(chapter["end_frame"]))
        if end <= start:
            continue
        chapter["start_frame"] = start - range_start
        chapter["end_frame"] = end - range_start
        scoped_chapters.append(chapter)
    scoped["chapters"] = scoped_chapters
    scoped["markers"] = []
    scoped["comments"] = []
    return scoped, {
        "type": scope_type,
        "id": str(scope_id),
        "label": label,
        "source_start_frame": range_start,
        "source_end_frame": range_end,
        "duration_frames": range_end - range_start,
    }


def _webvtt_timestamp(milliseconds: int) -> str:
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, milliseconds = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{milliseconds:03d}"


def captions_to_webvtt(
    captions: list[dict],
    *,
    frame_rate_num: int,
    frame_rate_den: int,
) -> str:
    """Serialize frame-bound captions as safe, deterministic WebVTT."""
    ordered = sorted(
        captions,
        key=lambda caption: (int(caption["start_frame"]), str(caption["id"])),
    )
    cues = ["WEBVTT", ""]
    for caption in ordered:
        start_frame = int(caption["start_frame"])
        end_frame = int(caption["end_frame"])
        if end_frame <= start_frame:
            raise TimelineValidationError("caption has an invalid frame range")
        start = _webvtt_timestamp(
            frames_to_milliseconds(start_frame, frame_rate_num, frame_rate_den)
        )
        end = _webvtt_timestamp(frames_to_milliseconds(end_frame, frame_rate_num, frame_rate_den))
        text = escape(str(caption["text"]).strip(), quote=False)
        if not text:
            raise TimelineValidationError("caption text cannot be empty")
        position = " line:0%" if caption.get("position") == "top" else ""
        cues.extend(
            [
                str(caption["id"]),
                f"{start} --> {end}{position}",
                text,
                "",
            ]
        )
    return "\n".join(cues)


def _clip_frames(
    clip: dict,
    frame_rate_num: int,
    frame_rate_den: int,
) -> tuple[int, int, int]:
    frame_keys = ("source_start_frame", "source_end_frame", "timeline_start_frame")
    present = [clip.get(key) is not None for key in frame_keys]
    if any(present) and not all(present):
        raise TimelineValidationError(
            f"clip {clip.get('id', '<unknown>')} must provide all frame positions"
        )
    if all(present):
        source_start, source_end, timeline_start = (int(clip[key]) for key in frame_keys)
    else:
        millisecond_keys = ("source_start_ms", "source_end_ms", "timeline_start_ms")
        if any(clip.get(key) is None for key in millisecond_keys):
            raise TimelineValidationError(
                f"clip {clip.get('id', '<unknown>')} has no complete position set"
            )
        source_start, source_end, timeline_start = (
            milliseconds_to_frames(
                int(clip[key]),
                frame_rate_num,
                frame_rate_den,
            )
            for key in millisecond_keys
        )
    if source_start < 0 or timeline_start < 0 or source_end <= source_start:
        raise TimelineValidationError(
            f"clip {clip.get('id', '<unknown>')} has an invalid frame range"
        )
    return source_start, source_end, timeline_start


def normalize_snapshot(
    snapshot: dict,
    *,
    frame_rate_num: int,
    frame_rate_den: int,
) -> dict:
    """Upgrade a v1 millisecond snapshot to canonical frame-native v2."""
    if frame_rate_num <= 0 or frame_rate_den <= 0:
        raise TimelineValidationError("sequence frame rate must be positive")
    normalized = deepcopy(snapshot)
    stored_num = normalized.get("frame_rate_num")
    stored_den = normalized.get("frame_rate_den")
    if (stored_num is None) != (stored_den is None):
        raise TimelineValidationError("timeline frame rate must include numerator and denominator")
    if stored_num is not None and (
        int(stored_num) != frame_rate_num or int(stored_den) != frame_rate_den
    ):
        raise TimelineValidationError("timeline frame rate does not match its sequence")

    normalized["schema_version"] = 2
    normalized["frame_rate_num"] = frame_rate_num
    normalized["frame_rate_den"] = frame_rate_den
    for track in normalized.get("tracks", []):
        for clip in track.get("clips", []):
            source_start, source_end, timeline_start = _clip_frames(
                clip,
                frame_rate_num,
                frame_rate_den,
            )
            clip["source_start_frame"] = source_start
            clip["source_end_frame"] = source_end
            clip["timeline_start_frame"] = timeline_start
            clip["effects"] = normalize_clip_effects(list(clip.get("effects") or []))
            duration = source_end - source_start
            for effect in clip["effects"]:
                if effect.get("type") != "fade":
                    continue
                parameters = effect["parameters"]
                fade_in = int(parameters["in_frames"])
                fade_out = int(parameters["out_frames"])
                if fade_in > duration or fade_out > duration:
                    raise TimelineValidationError(
                        f"clip {clip.get('id', '<unknown>')} fades cannot exceed clip duration"
                    )
                if fade_in + fade_out > duration:
                    raise TimelineValidationError(
                        f"clip {clip.get('id', '<unknown>')} fades cannot overlap"
                    )
            clip.pop("source_start_ms", None)
            clip.pop("source_end_ms", None)
            clip.pop("timeline_start_ms", None)
    primary_video_track = next(
        (
            track
            for track in normalized.get("tracks", [])
            if track.get("kind") == "video" and not track.get("muted")
        ),
        None,
    )
    if primary_video_track is not None:
        renderable_clips = sorted(
            (
                clip
                for clip in primary_video_track.get("clips", [])
                if clip.get("enabled", True)
            ),
            key=lambda clip: (int(clip["timeline_start_frame"]), str(clip.get("id", ""))),
        )
        previous_end = 0
        for clip in renderable_clips:
            timeline_start = int(clip["timeline_start_frame"])
            if timeline_start < previous_end:
                raise TimelineValidationError(
                    "primary video clips overlap; move, trim, or flatten them before saving"
                )
            previous_end = timeline_start + (
                int(clip["source_end_frame"]) - int(clip["source_start_frame"])
            )
    return normalized


def _entity_changes(
    *,
    category: str,
    before: list[dict],
    after: list[dict],
    ignored_fields: set[str] | None = None,
    context: dict[str, dict] | None = None,
) -> list[dict]:
    ignored = ignored_fields or set()
    before_by_id = {str(row["id"]): row for row in before}
    after_by_id = {str(row["id"]): row for row in after}
    changes: list[dict] = []
    for entity_id in sorted(before_by_id.keys() | after_by_id.keys()):
        previous = before_by_id.get(entity_id)
        current = after_by_id.get(entity_id)
        detail = (context or {}).get(entity_id, {})
        if previous is None:
            changes.append(
                {
                    "category": category,
                    "action": "added",
                    "entity_id": entity_id,
                    "label": str(
                        current.get("name")
                        or current.get("title")
                        or current.get("text")
                        or entity_id
                    ),
                    "fields": {"value": {"before": None, "after": current}},
                    **detail,
                }
            )
            continue
        if current is None:
            changes.append(
                {
                    "category": category,
                    "action": "removed",
                    "entity_id": entity_id,
                    "label": str(
                        previous.get("name")
                        or previous.get("title")
                        or previous.get("text")
                        or entity_id
                    ),
                    "fields": {"value": {"before": previous, "after": None}},
                    **detail,
                }
            )
            continue
        fields = {
            key: {"before": previous.get(key), "after": current.get(key)}
            for key in sorted(previous.keys() | current.keys())
            if key not in ignored and previous.get(key) != current.get(key)
        }
        if fields:
            changes.append(
                {
                    "category": category,
                    "action": "modified",
                    "entity_id": entity_id,
                    "label": str(
                        current.get("name")
                        or current.get("title")
                        or current.get("text")
                        or entity_id
                    ),
                    "fields": fields,
                    **detail,
                }
            )
    return changes


def compare_snapshots(before: dict, after: dict) -> dict:
    """Return a deterministic, structured edit-decision comparison."""
    before_tracks = list(before.get("tracks") or [])
    after_tracks = list(after.get("tracks") or [])
    changes = _entity_changes(
        category="track",
        before=before_tracks,
        after=after_tracks,
        ignored_fields={"clips"},
    )

    before_track_names = {
        str(track["id"]): str(track.get("name") or track["id"])
        for track in before_tracks
    }
    after_track_names = {
        str(track["id"]): str(track.get("name") or track["id"])
        for track in after_tracks
    }
    before_clips = [
        clip
        for track in before_tracks
        for clip in list(track.get("clips") or [])
    ]
    after_clips = [
        clip
        for track in after_tracks
        for clip in list(track.get("clips") or [])
    ]
    clip_context = {
        str(clip["id"]): {
            "track_id": str(track["id"]),
            "track_name": (
                after_track_names.get(str(track["id"]))
                or before_track_names.get(str(track["id"]))
            ),
        }
        for track in [*before_tracks, *after_tracks]
        for clip in list(track.get("clips") or [])
    }
    changes.extend(
        _entity_changes(
            category="clip",
            before=before_clips,
            after=after_clips,
            context=clip_context,
        )
    )
    changes.extend(
        _entity_changes(
            category="caption",
            before=list(before.get("captions") or []),
            after=list(after.get("captions") or []),
        )
    )

    for category, key in (("marker", "markers"), ("comment", "comments")):
        previous = list(before.get(key) or [])
        current = list(after.get(key) or [])
        if previous != current:
            changes.append(
                {
                    "category": category,
                    "action": "modified",
                    "entity_id": None,
                    "label": f"{category.title()} collection",
                    "fields": {
                        "value": {
                            "before": previous,
                            "after": current,
                        }
                    },
                }
            )
    if dict(before.get("safe_areas") or {}) != dict(after.get("safe_areas") or {}):
        changes.append(
            {
                "category": "safe_area",
                "action": "modified",
                "entity_id": None,
                "label": "Safe areas",
                "fields": {
                    "value": {
                        "before": dict(before.get("safe_areas") or {}),
                        "after": dict(after.get("safe_areas") or {}),
                    }
                },
            }
        )
    changes.extend(
        _entity_changes(
            category="chapter",
            before=list(before.get("chapters") or []),
            after=list(after.get("chapters") or []),
        )
    )
    changes.sort(
        key=lambda row: (
            row["category"],
            row["action"],
            str(row.get("track_id") or ""),
            str(row.get("entity_id") or ""),
        )
    )
    return {
        "change_count": len(changes),
        "added": sum(row["action"] == "added" for row in changes),
        "removed": sum(row["action"] == "removed" for row in changes),
        "modified": sum(row["action"] == "modified" for row in changes),
        "categories": {
            category: sum(row["category"] == category for row in changes)
            for category in sorted({row["category"] for row in changes})
        },
        "changes": changes,
    }
