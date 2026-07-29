"""Constrained, identity-preserving CMX 3600 and FCPXML interchange."""

from __future__ import annotations

import json
import re
import uuid
from fractions import Fraction
from urllib.parse import quote
from xml.etree import ElementTree as StdlibElementTree

from defusedxml import ElementTree


class InterchangeError(ValueError):
    """Raised when an interchange document is ambiguous or unsupported."""


_EVENT = re.compile(
    r"^\s*(?P<number>\d{3,})\s+(?P<reel>\S+)\s+V\s+C\s+"
    r"(?P<src_in>\d{2}:\d{2}:\d{2}:\d{2})\s+"
    r"(?P<src_out>\d{2}:\d{2}:\d{2}:\d{2})\s+"
    r"(?P<rec_in>\d{2}:\d{2}:\d{2}:\d{2})\s+"
    r"(?P<rec_out>\d{2}:\d{2}:\d{2}:\d{2})\s*$"
)
_RATE = re.compile(r"^\*\s+IMS FRAME RATE:\s+(?P<num>\d+)/(?P<den>\d+)\s*$")
_MEDIA_ID = re.compile(r"^\*\s+IMS MEDIA FILE ID:\s+(?P<value>\S+)\s*$")
_CLIP_ID = re.compile(r"^\*\s+IMS CLIP ID:\s+(?P<value>\S+)\s*$")
_CLIP_NAME = re.compile(r"^\*\s+IMS CLIP NAME:\s+(?P<value>.+)\s*$")
_FCP_TIME = re.compile(r"^(?P<num>\d+)(?:/(?P<den>\d+))?s$")
_FCPXML_MEDIA_KEY = "com.identity-media-studio.media-file-id"
_FCPXML_CLIP_KEY = "com.identity-media-studio.clip-id"


def _nominal_rate(frame_rate_num: int, frame_rate_den: int) -> int:
    rate = Fraction(frame_rate_num, frame_rate_den)
    nominal = round(rate)
    if nominal <= 0 or nominal > 99:
        raise InterchangeError("CMX 3600 supports nominal frame rates from 1 to 99")
    return nominal


def frame_to_timecode(
    frame: int,
    *,
    frame_rate_num: int,
    frame_rate_den: int,
) -> str:
    """Encode a frame index as non-drop timecode without changing the frame count."""
    if frame < 0:
        raise InterchangeError("EDL timecode cannot be negative")
    nominal = _nominal_rate(frame_rate_num, frame_rate_den)
    frames_per_hour = nominal * 3600
    hours, remainder = divmod(frame, frames_per_hour)
    if hours > 99:
        raise InterchangeError("EDL timecode exceeds 99 hours")
    minutes, remainder = divmod(remainder, nominal * 60)
    seconds, frames = divmod(remainder, nominal)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}:{frames:02d}"


def timecode_to_frame(
    timecode: str,
    *,
    frame_rate_num: int,
    frame_rate_den: int,
) -> int:
    nominal = _nominal_rate(frame_rate_num, frame_rate_den)
    try:
        hours, minutes, seconds, frames = (int(value) for value in timecode.split(":"))
    except (TypeError, ValueError) as exc:
        raise InterchangeError(f"invalid EDL timecode {timecode!r}") from exc
    if minutes > 59 or seconds > 59 or frames >= nominal:
        raise InterchangeError(f"timecode {timecode!r} is outside the sequence rate")
    return (((hours * 60) + minutes) * 60 + seconds) * nominal + frames


def export_cmx3600(
    snapshot: dict,
    *,
    title: str,
    frame_rate_num: int,
    frame_rate_den: int,
) -> str:
    """Export the active primary video track with stable Studio identity comments."""
    populated_video_tracks = [
        track
        for track in snapshot.get("tracks", [])
        if track.get("kind") == "video"
        and not track.get("muted")
        and any(clip.get("enabled", True) for clip in track.get("clips", []))
    ]
    if len(populated_video_tracks) > 1:
        raise InterchangeError("CMX 3600 export supports one populated video track")
    clips = (
        [clip for clip in populated_video_tracks[0].get("clips", []) if clip.get("enabled", True)]
        if populated_video_tracks
        else []
    )
    clips.sort(key=lambda clip: (int(clip["timeline_start_frame"]), str(clip["id"])))
    lines = [
        f"TITLE: {title[:120]}",
        "FCM: NON-DROP FRAME",
        f"* IMS FRAME RATE: {frame_rate_num}/{frame_rate_den}",
        "",
    ]
    cursor = 0
    for index, clip in enumerate(clips, start=1):
        if clip.get("effects"):
            raise InterchangeError("CMX 3600 export does not support clip effects")
        transitions = (clip.get("transition_in") or {}, clip.get("transition_out") or {})
        if any(transition.get("type", "cut") != "cut" for transition in transitions):
            raise InterchangeError("CMX 3600 export currently supports cuts only")
        source_in = int(clip["source_start_frame"])
        source_out = int(clip["source_end_frame"])
        record_in = int(clip["timeline_start_frame"])
        record_out = record_in + source_out - source_in
        if record_in < cursor:
            raise InterchangeError("CMX 3600 export cannot represent overlapping primary clips")
        cursor = record_out
        reel = f"IMS{index:05d}"[-8:]
        lines.extend(
            [
                (
                    f"{index:03d}  {reel:<8} V     C        "
                    f"{frame_to_timecode(source_in, frame_rate_num=frame_rate_num, frame_rate_den=frame_rate_den)} "
                    f"{frame_to_timecode(source_out, frame_rate_num=frame_rate_num, frame_rate_den=frame_rate_den)} "
                    f"{frame_to_timecode(record_in, frame_rate_num=frame_rate_num, frame_rate_den=frame_rate_den)} "
                    f"{frame_to_timecode(record_out, frame_rate_num=frame_rate_num, frame_rate_den=frame_rate_den)}"
                ),
                f"* IMS MEDIA FILE ID: {clip['media_file_id']}",
                f"* IMS CLIP ID: {clip['id']}",
                f"* IMS CLIP NAME: {json.dumps(str(clip.get('name') or ''), ensure_ascii=False)}",
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def import_cmx3600(
    document: str,
    *,
    frame_rate_num: int,
    frame_rate_den: int,
) -> list[dict]:
    """Parse Studio-authored cut-only CMX events and retain stable media identity."""
    if len(document.encode("utf-8")) > 2_000_000:
        raise InterchangeError("EDL exceeds the 2 MB import limit")
    lines = document.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if any(line.strip().upper() == "FCM: DROP FRAME" for line in lines):
        raise InterchangeError("drop-frame EDL import is not yet supported")
    rate_matches = [match for line in lines if (match := _RATE.match(line))]
    if len(rate_matches) != 1:
        raise InterchangeError("EDL must contain exactly one IMS frame-rate declaration")
    if (
        int(rate_matches[0]["num"]) != frame_rate_num
        or int(rate_matches[0]["den"]) != frame_rate_den
    ):
        raise InterchangeError("EDL frame rate does not match the destination sequence")

    clips = []
    index = 0
    while index < len(lines):
        event = _EVENT.match(lines[index])
        if event is None:
            index += 1
            continue
        comments: dict[str, str] = {}
        index += 1
        while index < len(lines) and _EVENT.match(lines[index]) is None:
            for key, pattern in (
                ("media_file_id", _MEDIA_ID),
                ("clip_id", _CLIP_ID),
                ("name", _CLIP_NAME),
            ):
                if match := pattern.match(lines[index]):
                    if key in comments:
                        raise InterchangeError(f"event has duplicate {key} metadata")
                    comments[key] = match["value"]
            index += 1
        if "media_file_id" not in comments:
            raise InterchangeError("every EDL event requires an IMS media-file UUID")
        try:
            media_file_id = str(uuid.UUID(comments["media_file_id"]))
            clip_id = str(uuid.UUID(comments.get("clip_id") or str(uuid.uuid4())))
            name = json.loads(comments.get("name", '""'))
        except (ValueError, json.JSONDecodeError) as exc:
            raise InterchangeError("event contains invalid Studio identity metadata") from exc
        if not isinstance(name, str) or len(name) > 400:
            raise InterchangeError("event clip name is invalid")
        source_in = timecode_to_frame(
            event["src_in"],
            frame_rate_num=frame_rate_num,
            frame_rate_den=frame_rate_den,
        )
        source_out = timecode_to_frame(
            event["src_out"],
            frame_rate_num=frame_rate_num,
            frame_rate_den=frame_rate_den,
        )
        record_in = timecode_to_frame(
            event["rec_in"],
            frame_rate_num=frame_rate_num,
            frame_rate_den=frame_rate_den,
        )
        record_out = timecode_to_frame(
            event["rec_out"],
            frame_rate_num=frame_rate_num,
            frame_rate_den=frame_rate_den,
        )
        if source_out <= source_in or record_out - record_in != source_out - source_in:
            raise InterchangeError("EDL event has inconsistent source and record duration")
        clips.append(
            {
                "id": clip_id,
                "media_file_id": media_file_id,
                "asset_id": None,
                "name": name,
                "source_start_frame": source_in,
                "source_end_frame": source_out,
                "timeline_start_frame": record_in,
                "enabled": True,
                "effects": [],
                "transition_in": {"type": "cut", "duration_ms": 0},
                "transition_out": {"type": "cut", "duration_ms": 0},
                "metadata": {"interchange": "cmx3600"},
            }
        )
    if len({clip["id"] for clip in clips}) != len(clips):
        raise InterchangeError("EDL clip IDs must be unique")
    return clips


def _frame_duration(frame_rate_num: int, frame_rate_den: int) -> str:
    value = Fraction(frame_rate_den, frame_rate_num)
    return f"{value.numerator}/{value.denominator}s"


def _frames_to_fcpxml_time(
    frames: int,
    *,
    frame_rate_num: int,
    frame_rate_den: int,
) -> str:
    if frames < 0:
        raise InterchangeError("FCPXML time cannot be negative")
    value = Fraction(frames * frame_rate_den, frame_rate_num)
    if value.denominator == 1:
        return f"{value.numerator}s"
    return f"{value.numerator}/{value.denominator}s"


def _fcpxml_time_to_frames(
    value: str,
    *,
    frame_rate_num: int,
    frame_rate_den: int,
) -> int:
    match = _FCP_TIME.fullmatch(value.strip())
    if match is None:
        raise InterchangeError(f"unsupported FCPXML time {value!r}")
    denominator = int(match["den"] or 1)
    if denominator <= 0:
        raise InterchangeError("FCPXML time denominator must be positive")
    frames = Fraction(
        int(match["num"]) * frame_rate_num,
        denominator * frame_rate_den,
    )
    if frames.denominator != 1:
        raise InterchangeError(f"FCPXML time {value!r} does not land on the destination frame grid")
    return frames.numerator


def _fcpxml_clips(snapshot: dict) -> list[dict]:
    populated_video_tracks = [
        track
        for track in snapshot.get("tracks", [])
        if track.get("kind") == "video"
        and not track.get("muted")
        and any(clip.get("enabled", True) for clip in track.get("clips", []))
    ]
    if len(populated_video_tracks) > 1:
        raise InterchangeError("FCPXML export supports one populated primary video track")
    clips = (
        [clip for clip in populated_video_tracks[0].get("clips", []) if clip.get("enabled", True)]
        if populated_video_tracks
        else []
    )
    clips.sort(key=lambda clip: (int(clip["timeline_start_frame"]), str(clip["id"])))
    cursor = 0
    for clip in clips:
        if clip.get("effects"):
            raise InterchangeError("FCPXML export does not yet support clip effects")
        transitions = (clip.get("transition_in") or {}, clip.get("transition_out") or {})
        if any(transition.get("type", "cut") != "cut" for transition in transitions):
            raise InterchangeError("FCPXML export currently supports cuts only")
        source_in = int(clip["source_start_frame"])
        source_out = int(clip["source_end_frame"])
        record_in = int(clip["timeline_start_frame"])
        if source_out <= source_in:
            raise InterchangeError("FCPXML clip source range is invalid")
        if record_in < cursor:
            raise InterchangeError("FCPXML primary clips cannot overlap")
        cursor = record_in + source_out - source_in
    return clips


def export_fcpxml(
    snapshot: dict,
    *,
    title: str,
    frame_rate_num: int,
    frame_rate_den: int,
    width: int,
    height: int,
    media_names: dict[str, str] | None = None,
) -> str:
    """Export a portable FCPXML 1.10 cut sequence with stable Studio IDs.

    Media locations deliberately point at an offline ``/IMS_RELINK`` path. Final Cut
    Pro or Resolve can import the edit without Studio disclosing protected storage
    locations, then an editor can relink the named sources under their normal policy.
    """
    clips = _fcpxml_clips(snapshot)
    media_names = media_names or {}
    root = StdlibElementTree.Element("fcpxml", {"version": "1.10"})
    resources = StdlibElementTree.SubElement(root, "resources")
    format_id = "r1"
    StdlibElementTree.SubElement(
        resources,
        "format",
        {
            "id": format_id,
            "name": "FFVideoFormatRateUndefined",
            "frameDuration": _frame_duration(frame_rate_num, frame_rate_den),
            "width": str(width),
            "height": str(height),
        },
    )
    media_resource_ids: dict[str, str] = {}
    source_ends: dict[str, int] = {}
    for clip in clips:
        media_id = str(uuid.UUID(str(clip["media_file_id"])))
        source_ends[media_id] = max(
            source_ends.get(media_id, 0),
            int(clip["source_end_frame"]),
        )
    for index, media_id in enumerate(source_ends, start=2):
        resource_id = f"r{index}"
        media_resource_ids[media_id] = resource_id
        name = str(media_names.get(media_id) or f"{media_id}.mov")[:400]
        asset = StdlibElementTree.SubElement(
            resources,
            "asset",
            {
                "id": resource_id,
                "name": name,
                "start": "0s",
                "duration": _frames_to_fcpxml_time(
                    source_ends[media_id],
                    frame_rate_num=frame_rate_num,
                    frame_rate_den=frame_rate_den,
                ),
                "hasVideo": "1",
                "hasAudio": "1",
                "format": format_id,
                "audioSources": "1",
                "audioChannels": "2",
                "audioRate": "48000",
            },
        )
        StdlibElementTree.SubElement(
            asset,
            "media-rep",
            {
                "kind": "original-media",
                "src": (
                    f"file:///IMS_RELINK/{media_id}/"
                    f"{quote(name.replace(chr(92), '/').rsplit('/', 1)[-1], safe='')}"
                ),
            },
        )
        metadata = StdlibElementTree.SubElement(asset, "metadata")
        StdlibElementTree.SubElement(
            metadata,
            "md",
            {"key": _FCPXML_MEDIA_KEY, "value": media_id},
        )

    library = StdlibElementTree.SubElement(root, "library")
    event = StdlibElementTree.SubElement(
        library,
        "event",
        {"name": "Identity Media Studio"},
    )
    project = StdlibElementTree.SubElement(event, "project", {"name": title[:200]})
    duration_frames = max(
        (
            int(clip["timeline_start_frame"])
            + int(clip["source_end_frame"])
            - int(clip["source_start_frame"])
            for clip in clips
        ),
        default=0,
    )
    sequence = StdlibElementTree.SubElement(
        project,
        "sequence",
        {
            "format": format_id,
            "duration": _frames_to_fcpxml_time(
                duration_frames,
                frame_rate_num=frame_rate_num,
                frame_rate_den=frame_rate_den,
            ),
            "tcStart": "0s",
            "tcFormat": "NDF",
            "audioLayout": "stereo",
            "audioRate": "48k",
        },
    )
    spine = StdlibElementTree.SubElement(sequence, "spine")
    for clip in clips:
        source_in = int(clip["source_start_frame"])
        duration = int(clip["source_end_frame"]) - source_in
        clip_element = StdlibElementTree.SubElement(
            spine,
            "asset-clip",
            {
                "name": str(clip.get("name") or media_names.get(str(clip["media_file_id"])) or "")[
                    :400
                ],
                "ref": media_resource_ids[str(clip["media_file_id"])],
                "offset": _frames_to_fcpxml_time(
                    int(clip["timeline_start_frame"]),
                    frame_rate_num=frame_rate_num,
                    frame_rate_den=frame_rate_den,
                ),
                "start": _frames_to_fcpxml_time(
                    source_in,
                    frame_rate_num=frame_rate_num,
                    frame_rate_den=frame_rate_den,
                ),
                "duration": _frames_to_fcpxml_time(
                    duration,
                    frame_rate_num=frame_rate_num,
                    frame_rate_den=frame_rate_den,
                ),
                "format": format_id,
                "tcFormat": "NDF",
                "audioRole": "dialogue",
            },
        )
        metadata = StdlibElementTree.SubElement(clip_element, "metadata")
        StdlibElementTree.SubElement(
            metadata,
            "md",
            {
                "key": _FCPXML_CLIP_KEY,
                "value": str(uuid.UUID(str(clip["id"]))),
            },
        )
    StdlibElementTree.indent(root, space="  ")
    body = StdlibElementTree.tostring(root, encoding="unicode", short_empty_elements=True)
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n{body}\n'


def _metadata_value(element, key: str) -> str | None:
    for metadata in element.findall("./metadata"):
        for row in metadata.findall("./md"):
            if row.get("key") == key:
                return row.get("value")
    return None


def import_fcpxml(
    document: str,
    *,
    frame_rate_num: int,
    frame_rate_den: int,
    source_map: dict[str, str] | None = None,
) -> list[dict]:
    """Import the primary cut-only FCPXML spine into Studio frame coordinates."""
    if len(document.encode("utf-8")) > 2_000_000:
        raise InterchangeError("FCPXML exceeds the 2 MB import limit")
    try:
        root = ElementTree.fromstring(document)
    except Exception as exc:
        raise InterchangeError("FCPXML is not safe, well-formed XML") from exc
    if root.tag != "fcpxml":
        raise InterchangeError("FCPXML root element is required")
    try:
        major, minor = (int(part) for part in root.get("version", "").split(".", 1))
    except ValueError:
        raise InterchangeError("FCPXML version is invalid") from None
    if major != 1 or not 8 <= minor <= 13:
        raise InterchangeError("FCPXML versions 1.8 through 1.13 are supported")
    if sum(1 for _ in root.iter()) > 20_000:
        raise InterchangeError("FCPXML exceeds the 20,000 element import limit")
    sequences = root.findall(".//project/sequence")
    if len(sequences) != 1:
        raise InterchangeError("FCPXML must contain exactly one project sequence")
    sequence = sequences[0]
    formats = {row.get("id"): row for row in root.findall("./resources/format")}
    sequence_format = formats.get(sequence.get("format"))
    if sequence_format is not None and sequence_format.get("frameDuration"):
        frames = _fcpxml_time_to_frames(
            sequence_format.get("frameDuration", ""),
            frame_rate_num=frame_rate_num,
            frame_rate_den=frame_rate_den,
        )
        if frames != 1:
            raise InterchangeError("FCPXML frame rate does not match the destination sequence")
    resources = {row.get("id"): row for row in root.findall("./resources/asset")}
    source_map = source_map or {}
    resolved_media: dict[str, str] = {}
    for resource_id, asset in resources.items():
        if not resource_id:
            raise InterchangeError("FCPXML asset resource is missing an id")
        media_id = _metadata_value(asset, _FCPXML_MEDIA_KEY)
        media_rep = asset.find("./media-rep")
        src = media_rep.get("src") if media_rep is not None else None
        mapped = source_map.get(resource_id) or (source_map.get(src) if src is not None else None)
        raw_media_id = mapped or media_id
        if raw_media_id is None:
            raise InterchangeError(
                f"FCPXML asset {resource_id!r} needs Studio metadata or an explicit source map"
            )
        try:
            resolved_media[resource_id] = str(uuid.UUID(str(raw_media_id)))
        except ValueError:
            raise InterchangeError(
                f"FCPXML asset {resource_id!r} maps to an invalid media UUID"
            ) from None
    spine = sequence.find("./spine")
    if spine is None:
        raise InterchangeError("FCPXML project sequence has no primary spine")
    clips: list[dict] = []
    cursor = 0
    for element in list(spine):
        if element.tag == "gap":
            cursor = max(
                cursor,
                _fcpxml_time_to_frames(
                    element.get("offset", "0s"),
                    frame_rate_num=frame_rate_num,
                    frame_rate_den=frame_rate_den,
                )
                + _fcpxml_time_to_frames(
                    element.get("duration", "0s"),
                    frame_rate_num=frame_rate_num,
                    frame_rate_den=frame_rate_den,
                ),
            )
            continue
        if element.tag != "asset-clip":
            raise InterchangeError(f"FCPXML primary spine element {element.tag!r} is not supported")
        resource_id = element.get("ref")
        if resource_id not in resolved_media:
            raise InterchangeError("FCPXML clip references an unknown asset")
        source_in = _fcpxml_time_to_frames(
            element.get("start", "0s"),
            frame_rate_num=frame_rate_num,
            frame_rate_den=frame_rate_den,
        )
        duration = _fcpxml_time_to_frames(
            element.get("duration", ""),
            frame_rate_num=frame_rate_num,
            frame_rate_den=frame_rate_den,
        )
        record_in = _fcpxml_time_to_frames(
            element.get(
                "offset",
                _frames_to_fcpxml_time(
                    cursor,
                    frame_rate_num=frame_rate_num,
                    frame_rate_den=frame_rate_den,
                ),
            ),
            frame_rate_num=frame_rate_num,
            frame_rate_den=frame_rate_den,
        )
        if duration <= 0:
            raise InterchangeError("FCPXML clip duration must be positive")
        if record_in < cursor:
            raise InterchangeError("FCPXML primary clips cannot overlap")
        raw_clip_id = _metadata_value(element, _FCPXML_CLIP_KEY) or str(uuid.uuid4())
        try:
            clip_id = str(uuid.UUID(raw_clip_id))
        except ValueError:
            raise InterchangeError("FCPXML clip contains an invalid Studio clip UUID") from None
        name = element.get("name", "")
        if len(name) > 400:
            raise InterchangeError("FCPXML clip name is too long")
        clips.append(
            {
                "id": clip_id,
                "media_file_id": resolved_media[resource_id],
                "asset_id": None,
                "name": name,
                "source_start_frame": source_in,
                "source_end_frame": source_in + duration,
                "timeline_start_frame": record_in,
                "enabled": True,
                "effects": [],
                "transition_in": {"type": "cut", "duration_ms": 0},
                "transition_out": {"type": "cut", "duration_ms": 0},
                "metadata": {
                    "interchange": "fcpxml",
                    "fcpxml_asset_ref": resource_id,
                },
            }
        )
        cursor = record_in + duration
    if len({clip["id"] for clip in clips}) != len(clips):
        raise InterchangeError("FCPXML clip IDs must be unique")
    return clips
