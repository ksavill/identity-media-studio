"""Bounded source-channel extraction metadata and diarization attribution."""

from __future__ import annotations

import re
import uuid
from dataclasses import replace
from typing import Literal, cast

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from studio.db.models import Asset, AssetKind
from studio.engines.base import SegmentDraft

ChannelMode = Literal["auto", "mixdown", "per_channel"]
VALID_CHANNEL_MODES = frozenset({"auto", "mixdown", "per_channel"})
MAX_AUDIO_CHANNELS = 32

_LAYOUT_LABELS = {
    "mono": ["Mono"],
    "stereo": ["Left", "Right"],
    "2.1": ["Left", "Right", "LFE"],
    "3.0": ["Left", "Right", "Center"],
    "4.0": ["Front left", "Front right", "Rear left", "Rear right"],
    "quad": ["Front left", "Front right", "Rear left", "Rear right"],
    "5.0": ["Front left", "Front right", "Center", "Surround left", "Surround right"],
    "5.1": [
        "Front left",
        "Front right",
        "Center",
        "LFE",
        "Surround left",
        "Surround right",
    ],
    "7.1": [
        "Front left",
        "Front right",
        "Center",
        "LFE",
        "Back left",
        "Back right",
        "Side left",
        "Side right",
    ],
}


def normalize_channel_mode(value: str | None) -> ChannelMode:
    normalized = (value or "auto").strip().lower()
    if normalized not in VALID_CHANNEL_MODES:
        raise ValueError("channel mode must be auto, mixdown, or per_channel")
    return cast(ChannelMode, normalized)


def source_channel_labels(stream: dict) -> list[str]:
    try:
        count = int(stream.get("channels") or 1)
    except (TypeError, ValueError):
        count = 1
    if not 1 <= count <= MAX_AUDIO_CHANNELS:
        raise ValueError(
            f"source audio must contain between 1 and {MAX_AUDIO_CHANNELS} channels"
        )
    layout = str(stream.get("channel_layout") or "").strip().lower()
    known = _LAYOUT_LABELS.get(layout)
    if known is not None and len(known) == count:
        return known
    return [f"Channel {index + 1}" for index in range(count)]


def validate_channel_evidence(
    channel_index: int | None,
    channel_label: str | None,
) -> tuple[int | None, str | None]:
    if channel_index is None and channel_label is None:
        return None, None
    if (
        isinstance(channel_index, bool)
        or not isinstance(channel_index, int)
        or not 0 <= channel_index < MAX_AUDIO_CHANNELS
    ):
        raise ValueError(
            f"channel index must be between 0 and {MAX_AUDIO_CHANNELS - 1}"
        )
    if not isinstance(channel_label, str):
        raise ValueError("channel label is required with a channel index")
    label = channel_label.strip()
    if (
        not label
        or len(label) > 100
        or any(ord(char) < 32 or ord(char) == 127 for char in label)
    ):
        raise ValueError("channel label must contain 1-100 printable characters")
    return channel_index, label


def attribute_channel(
    drafts: list[SegmentDraft],
    *,
    channel_index: int,
    channel_label: str,
) -> list[SegmentDraft]:
    index, label = validate_channel_evidence(channel_index, channel_label)
    assert index is not None and label is not None
    prefix = f"CH{index + 1:02d}_"
    output = []
    for draft in drafts:
        provider_label = re.sub(
            r"[^A-Za-z0-9_.-]+",
            "_",
            draft.speaker_label.strip(),
        ).strip("_") or "SPEAKER"
        output.append(
            replace(
                draft,
                speaker_label=(prefix + provider_label)[:200],
                words=list(draft.words),
                channel_index=index,
                channel_label=label,
            )
        )
    return output


async def channel_assets(
    session: AsyncSession,
    media_file_id: uuid.UUID,
) -> list[Asset]:
    assets = list(
        (
            await session.execute(
                sa.select(Asset).where(
                    Asset.media_file_id == media_file_id,
                    Asset.kind == AssetKind.AUDIO_CHANNEL,
                )
            )
        ).scalars()
    )

    def index(asset: Asset) -> int:
        value = (asset.meta or {}).get("channel_index")
        return value if isinstance(value, int) and not isinstance(value, bool) else 10_000

    return sorted(assets, key=lambda asset: (index(asset), str(asset.id)))
