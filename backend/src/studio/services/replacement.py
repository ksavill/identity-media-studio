"""Voice replacement render (PLAN.md §7.2).

plan spans → convert each span (VC engine) → crossfade splice into the vocal stem →
remix with instrumental → clone_mix asset with provenance manifest.
Only the target speaker's spans are touched; everything else passes through untouched.
"""

import asyncio
import uuid
from pathlib import Path

import numpy as np

from studio.engines.base import Secrets, VcEngine, VoiceProfileData
from studio.media import dsp

DEFAULTS = {
    "merge_gap_ms": 250,
    "pad_ms": 200,
    "min_span_ms": 300,
    "crossfade_ms": 40,
    "overlap_policy": "skip",  # skip | convert_anyway
}


async def render_replacement(
    *,
    vocal_stem: Path,
    instrumental_stem: Path | None,
    target_segments_ms: list[tuple[int, int]],
    other_segments_ms: list[tuple[int, int]],
    vc_engine: VcEngine,
    profile: VoiceProfileData,
    params: dict,
    secrets: Secrets,
    work_dir: Path,
    out_path: Path,
    target_channel_index: int | None = None,
    progress=None,
) -> dict:
    """Renders out_path; returns the QA/provenance report for the asset meta."""
    opts = {**DEFAULTS, **(params or {})}
    base, sr = dsp.read_wav(vocal_stem)
    if target_channel_index is not None and (
        not 0 <= target_channel_index < base.shape[1]
    ):
        raise RuntimeError(
            f"target channel {target_channel_index + 1} is unavailable in "
            f"the {base.shape[1]}-channel source"
        )
    replacement_base = (
        base[:, target_channel_index : target_channel_index + 1]
        if target_channel_index is not None
        else base
    )
    total_ms = int(base.shape[0] / sr * 1000)

    spans, skipped_short = dsp.plan_spans(
        target_segments_ms,
        total_ms,
        merge_gap_ms=int(opts["merge_gap_ms"]),
        pad_ms=int(opts["pad_ms"]),
        min_span_ms=int(opts["min_span_ms"]),
    )
    overlapping = dsp.find_overlaps(spans, other_segments_ms)
    skipped_overlaps: list[tuple[int, int]] = []
    if opts["overlap_policy"] == "skip" and overlapping:
        overlap_set = set(overlapping)
        spans = [s for s in spans if s not in overlap_set]
        skipped_overlaps = overlapping

    fade_samples = int(int(opts["crossfade_ms"]) / 1000 * sr)
    conversion_pairs: list[tuple[Path, Path]] = []
    prepared: list[tuple[int, int, np.ndarray, Path]] = []
    for i, (start_ms, end_ms) in enumerate(spans):
        if progress:
            await progress(
                0.1 + 0.7 * i / max(len(spans), 1), f"converting span {i + 1}/{len(spans)}"
            )
        a = int(start_ms / 1000 * sr)
        b = min(int(end_ms / 1000 * sr), base.shape[0])
        if b - a <= fade_samples * 2:
            continue
        span_src = replacement_base[a:b]
        src_path = work_dir / f"span_{i}_src.wav"
        out_span = work_dir / f"span_{i}_vc.wav"
        dsp.write_wav(src_path, span_src, sr)
        conversion_pairs.append((src_path, out_span))
        prepared.append((a, b, span_src, out_span))

    if conversion_pairs:
        if progress:
            await progress(0.15, f"converting {len(conversion_pairs)} spans with one model load")
        await asyncio.to_thread(
            vc_engine.convert_batch,
            conversion_pairs,
            profile,
            params or {},
            secrets,
        )

    converted_count = 0
    for i, (a, b, span_src, out_span) in enumerate(prepared):
        if progress:
            await progress(
                0.2 + 0.6 * (i + 1) / max(len(prepared), 1),
                f"splicing converted span {i + 1}/{len(prepared)}",
            )
        converted, conv_sr = dsp.read_wav(out_span)
        if conv_sr != sr:
            raise RuntimeError(
                f"VC engine returned {conv_sr} Hz for {sr} Hz input (contract violation)"
            )
        converted = dsp.to_channels(converted, replacement_base.shape[1])
        converted = dsp.fit_length(converted, b - a)
        converted = dsp.match_rms(converted, dsp.rms(span_src))
        dsp.splice_with_crossfade(replacement_base, converted, a, fade_samples)
        converted_count += 1

    if instrumental_stem is not None:
        inst, inst_sr = dsp.read_wav(instrumental_stem)
        if inst_sr == sr:
            n = min(inst.shape[0], base.shape[0])
            base = base.copy()
            base[:n] = np.clip(base[:n] + dsp.to_channels(inst, base.shape[1])[:n], -1.0, 1.0)

    mix_path = work_dir / "mix.wav"
    dsp.write_wav(mix_path, base, sr)

    mix_path.replace(out_path) if mix_path.drive == out_path.drive else out_path.write_bytes(
        mix_path.read_bytes()
    )

    return {
        "sample_rate": sr,
        "spans_converted": converted_count,
        "spans_planned": [[s, e] for s, e in spans],
        "skipped_short": [[s, e] for s, e in skipped_short],
        "skipped_overlaps": [[s, e] for s, e in skipped_overlaps],
        "overlap_policy": opts["overlap_policy"],
        "crossfade_ms": opts["crossfade_ms"],
        "target_channel_index": target_channel_index,
        "target_channel_number": (
            target_channel_index + 1 if target_channel_index is not None else None
        ),
    }


def build_manifest(
    *,
    render_id: uuid.UUID,
    media_display_name: str,
    revision_rev: int,
    engines: dict[str, str],
    params: dict,
    report: dict,
    profile_name: str,
) -> dict:
    """Provenance manifest stored in asset meta and shipped with exports (§8)."""
    return {
        "studio_render": str(render_id),
        "source_media": media_display_name,
        "segment_revision": revision_rev,
        "engines": engines,
        "params": params,
        "voice_profile": profile_name,
        "report": report,
        "generated_by": "studio-v4",
        "synthetic_speech": True,
    }
