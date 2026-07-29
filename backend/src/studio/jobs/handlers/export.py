"""Per-speaker audio export (V2 parity) — zip bundle with a provenance manifest.
Two modes: per-media (all speakers of one file) and global (one speaker across files)."""

import csv
import io
import json
import re
import uuid
import zipfile
from typing import Any

import numpy as np

from studio.db.models import AssetKind, GlobalSpeaker, MediaFile
from studio.jobs.context import JobContext
from studio.media import dsp
from studio.services import assets as assets_svc
from studio.services import overlap_diarization, speaker_hub
from studio.services import segments as segments_svc


def _safe_name(label: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", label).strip("_") or "speaker"


def _mono_slice(
    data: np.ndarray,
    start: int,
    end: int,
    channel_index: int | None,
) -> np.ndarray:
    part = data[start:end]
    if channel_index is None:
        return part.mean(axis=1, keepdims=True)
    if not 0 <= channel_index < data.shape[1]:
        raise RuntimeError(
            f"segment channel {channel_index + 1} is unavailable in "
            f"the {data.shape[1]}-channel master"
        )
    return part[:, channel_index : channel_index + 1]


async def handle_export_speakers(ctx: JobContext) -> None:
    if ctx.job.payload.get("global_speaker_id"):
        await _export_global_speaker(ctx)
        return
    media_id = uuid.UUID(ctx.job.payload["media_file_id"])
    params = ctx.job.payload.get("params", {})
    use_isolated = bool(params.get("use_isolated", False))
    requested = params.get("formats", ["audio", "json", "csv", "rttm"])
    formats = {str(item).lower() for item in requested}
    unknown = formats - {"audio", "json", "csv", "rttm"}
    if unknown:
        raise RuntimeError(f"unsupported export formats: {sorted(unknown)}")

    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        source_kind = AssetKind.VOCAL_STEM if use_isolated else AssetKind.MASTER_WAV
        source = await assets_svc.latest_of_kind(session, media_id, source_kind)
        if source is None:
            source = await assets_svc.latest_of_kind(session, media_id, AssetKind.MASTER_WAV)
        if media is None or source is None:
            raise RuntimeError("media not ingested")
        segs = await segments_svc.current_segments(session, media)
        if not segs:
            raise RuntimeError("no segments — run diarization first")
        if any(segment.channel_index is not None for segment in segs) and (
            source.kind == AssetKind.VOCAL_STEM
        ):
            channel_master = await assets_svc.latest_of_kind(
                session, media_id, AssetKind.MASTER_WAV
            )
            if channel_master is None:
                raise RuntimeError("channel-aware export requires the preserved audio master")
            source = channel_master
        by_speaker: dict[str, list[tuple[int, int, int | None]]] = {}
        segment_rows: list[dict] = []
        overlap_audio_segments = 0
        unsafe_audio = overlap_diarization.unsafe_speaker_audio_indexes(segs)
        for index, seg in enumerate(segs):
            label = seg.speaker.label if seg.speaker else "SPEAKER_00"
            if index not in unsafe_audio:
                by_speaker.setdefault(label, []).append(
                    (seg.start_ms, seg.end_ms, seg.channel_index)
                )
            else:
                overlap_audio_segments += 1
            segment_rows.append(
                {
                    "start_ms": seg.start_ms,
                    "end_ms": seg.end_ms,
                    "speaker": label,
                    "speaker_id": str(seg.speaker.id) if seg.speaker else None,
                    "global_speaker_id": (
                        str(seg.speaker.global_speaker_id)
                        if seg.speaker and seg.speaker.global_speaker_id
                        else None
                    ),
                    "global_speaker_name": (
                        seg.speaker.global_speaker.name
                        if seg.speaker and seg.speaker.global_speaker is not None
                        else None
                    ),
                    "text": seg.text,
                    "confidence": seg.confidence,
                    "overlap_status": seg.overlap_status,
                    "overlap_confidence": seg.overlap_confidence,
                    "channel_index": seg.channel_index,
                    "channel_label": seg.channel_label,
                }
            )
        overlap_report = overlap_diarization.overlap_qa_report(segs)

    await ctx.progress(0.1, "slicing per-speaker audio")
    data, sr = dsp.read_wav(ctx.storage.path_for(source.uri))

    bundle = ctx.work_dir / "export.zip"
    manifest: dict[str, Any] = {
        "media": media.display_name,
        "source_kind": source.kind.value,
        "sample_rate": sr,
        "speakers": {},
        "formats": sorted(formats),
        "revision_id": str(media.current_revision_id),
        "diarization_overlap_qa": overlap_report,
        "speaker_audio_overlap_policy": "exclude_same_or_ambiguous_channel_crosstalk",
        "overlap_audio_segments_excluded": overlap_audio_segments,
        "generated_by": "studio-v4",
    }
    with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED) as zf:
        if "audio" in formats:
            for i, (label, spans) in enumerate(sorted(by_speaker.items())):
                await ctx.progress(0.1 + 0.7 * i / len(by_speaker), f"exporting {label}")
                parts = []
                for start_ms, end_ms, channel_index in sorted(spans):
                    a, b = int(start_ms / 1000 * sr), min(int(end_ms / 1000 * sr), data.shape[0])
                    if b > a:
                        parts.append(_mono_slice(data, a, b, channel_index))
                if not parts:
                    continue
                joined = np.concatenate(parts)
                wav_path = ctx.work_dir / f"{_safe_name(label)}.wav"
                dsp.write_wav(wav_path, joined, sr)
                zf.write(wav_path, f"speakers/{_safe_name(label)}.wav")
                manifest["speakers"][label] = {
                    "segments": len(spans),
                    "seconds": round(joined.shape[0] / sr, 2),
                }
        if "json" in formats:
            zf.writestr(
                "segments.json",
                json.dumps(
                    {
                        "media": media.display_name,
                        "revision_id": str(media.current_revision_id),
                        "segments": segment_rows,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            )
        if "csv" in formats:
            csv_out = io.StringIO(newline="")
            writer = csv.DictWriter(
                csv_out,
                fieldnames=[
                    "start_ms",
                    "end_ms",
                    "start_seconds",
                    "end_seconds",
                    "speaker",
                    "speaker_id",
                    "global_speaker_id",
                    "global_speaker_name",
                    "text",
                    "confidence",
                    "overlap_status",
                    "overlap_confidence",
                    "channel_index",
                    "channel_label",
                ],
            )
            writer.writeheader()
            for row in segment_rows:
                writer.writerow(
                    {
                        **row,
                        "start_seconds": f"{row['start_ms'] / 1000:.3f}",
                        "end_seconds": f"{row['end_ms'] / 1000:.3f}",
                    }
                )
            zf.writestr("segments.csv", csv_out.getvalue())
        if "rttm" in formats:
            file_id = _safe_name(media.display_name)
            rttm = "".join(
                "SPEAKER "
                f"{file_id} 1 {row['start_ms'] / 1000:.3f} "
                f"{(row['end_ms'] - row['start_ms']) / 1000:.3f} <NA> <NA> "
                f"{_safe_name(row['speaker'])} <NA> <NA>\n"
                for row in segment_rows
            )
            zf.writestr("segments.rttm", rttm)
        zf.writestr("manifest.json", json.dumps(manifest, indent=2))

    async with ctx.session_factory() as session:
        media = await session.get(MediaFile, media_id)
        if media is None:
            raise RuntimeError("media was deleted while export was running")
        await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=media.project_id,
            media_file_id=media.id,
            kind=AssetKind.EXPORT_BUNDLE,
            src=bundle,
            ext="zip",
            job=ctx.job,
            params=params,
            parents=[source],
            meta=manifest,
        )
        await session.commit()


async def _export_global_speaker(ctx: JobContext) -> None:
    """V2's global export: one speaker's audio concatenated across every file they
    appear in (current revisions, master audio)."""
    global_id = uuid.UUID(ctx.job.payload["global_speaker_id"])

    async with ctx.session_factory() as session:
        g = await session.get(GlobalSpeaker, global_id)
        if g is None:
            raise RuntimeError("global speaker not found")
        rows = await speaker_hub.appearances(session, global_id)
        if not rows:
            raise RuntimeError("this speaker has no segments in any current revision")

        parts: list[np.ndarray] = []
        sample_rate: int | None = None
        per_media: dict[str, float] = {}
        overlap_audio_segments = 0
        for i, row in enumerate(rows):
            await ctx.progress(0.1 + 0.7 * i / len(rows), f"slicing {row['media_name']}")
            media_id = uuid.UUID(row["media_file_id"])
            master = await assets_svc.latest_of_kind(session, media_id, AssetKind.MASTER_WAV)
            if master is None:
                continue
            data, sr = dsp.read_wav(ctx.storage.path_for(master.uri))
            if sample_rate is None:
                sample_rate = sr
            if sr != sample_rate:
                continue
            media = await session.get(MediaFile, media_id)
            if media is None:
                continue
            segs = await segments_svc.current_segments(session, media)
            unsafe_audio = overlap_diarization.unsafe_speaker_audio_indexes(segs)
            taken = 0.0
            for index, seg in enumerate(segs):
                if str(seg.speaker_id) != row["speaker_id"]:
                    continue
                if index in unsafe_audio:
                    overlap_audio_segments += 1
                    continue
                a, b = (
                    int(seg.start_ms / 1000 * sr),
                    min(int(seg.end_ms / 1000 * sr), data.shape[0]),
                )
                if b > a:
                    parts.append(_mono_slice(data, a, b, seg.channel_index))
                    taken += (b - a) / sr
            per_media[row["media_name"]] = round(taken, 2)
        if not parts or sample_rate is None:
            raise RuntimeError("no ingested master audio for this speaker")

        joined = np.concatenate(parts)
        wav_path = ctx.work_dir / f"{_safe_name(g.name)}.wav"
        dsp.write_wav(wav_path, joined, sample_rate)
        manifest = {
            "global_speaker": g.name,
            "global_speaker_id": str(global_id),
            "sample_rate": sample_rate,
            "seconds": round(joined.shape[0] / sample_rate, 2),
            "sources": per_media,
            "speaker_audio_overlap_policy": "exclude_same_or_ambiguous_channel_crosstalk",
            "overlap_audio_segments_excluded": overlap_audio_segments,
            "generated_by": "studio-v4",
        }
        bundle = ctx.work_dir / "export.zip"
        with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(wav_path, wav_path.name)
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))

        await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=None,
            media_file_id=None,
            kind=AssetKind.EXPORT_BUNDLE,
            src=bundle,
            ext="zip",
            job=ctx.job,
            meta=manifest,
        )
        await session.commit()
