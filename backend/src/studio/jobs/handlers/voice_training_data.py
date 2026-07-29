"""Voice-training candidate scoring and curated reference construction."""

import asyncio
import uuid
from pathlib import Path

from studio.db.models import (
    Asset,
    AssetKind,
    AuditEvent,
    JobType,
    Lane,
    VoiceProfile,
    VoiceProfileStatus,
)
from studio.jobs import queue
from studio.jobs.context import JobContext
from studio.media import dsp, ffmpeg
from studio.services import assets as assets_svc
from studio.services import identities as identities_svc
from studio.services import voice_training


async def handle_analyze_voice_training_data(ctx: JobContext) -> None:
    profile_id = uuid.UUID(ctx.job.payload["voice_profile_id"])
    then_train = bool(ctx.job.payload.get("then_train"))
    actor = ctx.job.payload.get(
        "requested_by", f"worker:{ctx.job.worker_id or 'unknown'}"
    )
    async with ctx.session_factory() as session:
        await ctx.progress(0.02, "loading current voice evidence")
        summary = await voice_training.refresh_candidates(
            session,
            ctx.storage,
            profile_id,
            actor=actor,
            progress=ctx.progress,
        )
        await session.commit()
    scored = (
        f"scored {summary['candidate_count']} samples; "
        f"{summary['selected_seconds']:.1f}s selected"
    )
    if not then_train:
        await ctx.progress(0.98, scored)
        return
    # Chained training: the auto-recommended selection is the default plan, so a
    # human curation pass stays optional. Below the minimum we finish cleanly
    # with an actionable message instead of failing the scan.
    if not summary["ready_to_train"]:
        await ctx.progress(
            0.98,
            f"{scored} — below the {voice_training.MIN_TRAINING_SECONDS:.0f}s "
            "training minimum, so training was not queued. Add more of this "
            "person's speech, then create the voice again.",
        )
        return
    async with ctx.session_factory() as session:
        profile = await session.get(VoiceProfile, profile_id)
        if profile is None:
            raise RuntimeError(f"voice profile {profile_id} not found")
        plan = await voice_training.build_plan(session, profile_id, purpose="training")
        job = await queue.enqueue(
            session,
            type=JobType.TRAIN_VOICE,
            lane=Lane.GPU,
            payload={
                "voice_profile_id": str(profile_id),
                "global_speaker_id": str(profile.global_speaker_id),
                "params": {},
                "training_plan": plan,
                "requested_by": actor,
            },
        )
        session.add(
            AuditEvent(
                actor=actor,
                action="voice_training_auto_queued",
                entity_type="voice_profile",
                entity_id=str(profile_id),
                details={
                    "job_id": str(job.id),
                    "selected_seconds": summary["selected_seconds"],
                    "training_plan_hash": plan["input_hash"],
                },
            )
        )
        await session.commit()
    await ctx.progress(0.98, f"{scored} — training queued")


async def handle_build_voice_reference(ctx: JobContext) -> None:
    profile_id = uuid.UUID(ctx.job.payload["voice_profile_id"])
    plan = dict(ctx.job.payload["training_plan"])
    actor = ctx.job.payload.get(
        "requested_by", f"worker:{ctx.job.worker_id or 'unknown'}"
    )
    raw_dir = ctx.work_dir / "raw"
    normalized_dir = ctx.work_dir / "normalized"
    normalized_dir.mkdir(parents=True, exist_ok=True)
    async with ctx.session_factory() as session:
        profile = await session.get(VoiceProfile, profile_id)
        if profile is None:
            raise RuntimeError(f"voice profile {profile_id} not found")
        await ctx.progress(0.08, "revalidating curated reference evidence")
        seconds, parents = await voice_training.write_plan_dataset(
            session,
            ctx.storage,
            plan,
            raw_dir,
            purpose="reference",
        )
    normalized: list[Path] = []
    raw_paths = sorted(raw_dir.glob("*.wav"))
    for index, raw_path in enumerate(raw_paths):
        target = normalized_dir / raw_path.name
        await ffmpeg.transcode_wav(raw_path, target, 24_000, 1)
        normalized.append(target)
        await ctx.progress(
            0.15 + 0.45 * ((index + 1) / max(len(raw_paths), 1)),
            f"normalizing curated sample {index + 1} of {len(raw_paths)}",
        )
    concat = ctx.work_dir / "curated_reference.wav"
    slices: list[tuple[Path, int, int]] = []
    for path in normalized:
        data, sample_rate = await asyncio.to_thread(dsp.read_wav, path)
        slices.append((path, 0, round(data.shape[0] / sample_rate * 1000)))
    await asyncio.to_thread(dsp.concatenate_wav_slices, slices, concat)

    async with ctx.session_factory() as session:
        profile = await session.get(VoiceProfile, profile_id)
        if profile is None:
            raise RuntimeError(f"voice profile {profile_id} not found")
        await voice_training.validate_plan(
            session,
            ctx.storage,
            plan,
            purpose="reference",
        )
        await ctx.progress(0.85, "storing curated voice reference")
        refreshed_parents = [
            asset
            for asset_id in [parent.id for parent in parents]
            if (asset := await session.get(Asset, asset_id)) is not None
        ]
        asset = await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=None,
            media_file_id=None,
            kind=AssetKind.VOICE_REFERENCE,
            src=concat,
            ext="wav",
            job=ctx.job,
            parents=refreshed_parents,
            meta={
                "role": "curated_voice_reference",
                "voice_profile_id": str(profile.id),
                "global_speaker_id": str(profile.global_speaker_id),
                "duration_seconds": seconds,
                "training_plan_hash": plan["input_hash"],
                "sample_count": plan["sample_count"],
                "average_quality_score": plan["average_quality_score"],
                "scorer_version": plan["scorer_version"],
                "lineage": {
                    "source_asset_ids": [str(parent.id) for parent in refreshed_parents],
                    "sample_ids": [item["sample_id"] for item in plan["samples"]],
                },
            },
        )
        previous = [str(value) for value in profile.reference_asset_ids or []]
        profile.reference_asset_ids = [str(asset.id), *previous[:9]]
        profile.status = VoiceProfileStatus.READY
        observation = await identities_svc.create_voice_reference(
            session,
            profile,
            actor=actor,
        )
        observation.asset_id = asset.id
        session.add(
            AuditEvent(
                actor=actor,
                action="curated_voice_reference_built",
                entity_type="voice_profile",
                entity_id=str(profile.id),
                details={
                    "asset_id": str(asset.id),
                    "training_plan_hash": plan["input_hash"],
                    "sample_count": plan["sample_count"],
                    "duration_seconds": seconds,
                    "average_quality_score": plan["average_quality_score"],
                },
            )
        )
        await session.commit()
    await ctx.progress(0.98, "curated voice reference ready")
