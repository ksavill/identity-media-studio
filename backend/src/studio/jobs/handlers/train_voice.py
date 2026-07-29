"""RVC enrollment training: global speaker segments → dataset → native RVC train →
checkpoint stored as VOICE_MODEL assets on the profile (quality tier, PLAN.md §7.5)."""

import uuid

from studio.db.models import AssetKind, AuditEvent, VoiceProfile, VoiceProfileStatus
from studio.jobs.context import JobContext
from studio.services import assets as assets_svc
from studio.services import identities as identities_svc
from studio.services import rvc, voice_training

DEFAULT_EPOCHS = 200
MIN_DATASET_SECONDS = 20.0


async def handle_train_voice(ctx: JobContext) -> None:
    profile_id = uuid.UUID(ctx.job.payload["voice_profile_id"])
    global_id = uuid.UUID(ctx.job.payload["global_speaker_id"])
    training_plan = dict(ctx.job.payload["training_plan"])
    params = ctx.job.payload.get("params", {})
    epochs = int(params.get("epochs", DEFAULT_EPOCHS))
    batch_size = int(params.get("batch_size", 8))

    async with ctx.session_factory() as session:
        profile = await session.get(VoiceProfile, profile_id)
        if profile is None:
            raise RuntimeError(f"voice profile {profile_id} not found")

        await ctx.progress(0.02, "revalidating curated training evidence")
        dataset_dir = ctx.work_dir / "dataset"
        seconds, _parents = await voice_training.write_plan_dataset(
            session,
            ctx.storage,
            training_plan,
            dataset_dir,
            purpose="training",
        )
        if seconds < MIN_DATASET_SECONDS:
            raise RuntimeError(
                f"only {seconds:.0f}s of usable speech (need ≥{MIN_DATASET_SECONDS:.0f}s); "
                "diarize more material for this speaker first"
            )

    model_name = f"studio_{profile_id.hex[:12]}"
    weight, index = await rvc.train(
        model_name=model_name,
        dataset_dir=dataset_dir,
        epochs=epochs,
        batch_size=batch_size,
        progress=ctx.progress,
    )

    async with ctx.session_factory() as session:
        profile = await session.get(VoiceProfile, profile_id)
        materialized = await voice_training.validate_plan(
            session,
            ctx.storage,
            training_plan,
            purpose="training",
        )
        parents = list({asset.id: asset for *_slice, asset in materialized}.values())
        await ctx.progress(0.96, "storing trained model")
        model_asset = await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=None,
            media_file_id=None,
            kind=AssetKind.VOICE_MODEL,
            src=weight,
            ext="pth",
            job=ctx.job,
            parents=parents,
            meta={
                "voice_profile_id": str(profile_id),
                "role": "rvc_weight",
                "epochs": epochs,
                "training_plan_hash": training_plan["input_hash"],
                "training_sample_count": training_plan["sample_count"],
                "training_average_quality": training_plan["average_quality_score"],
                "training_scorer_version": training_plan["scorer_version"],
                "lineage": {
                    "source_asset_ids": [str(asset.id) for asset in parents],
                    "sample_ids": [
                        item["sample_id"] for item in training_plan["samples"]
                    ],
                },
            },
        )
        index_asset = await assets_svc.add_asset(
            session,
            ctx.storage,
            project_id=None,
            media_file_id=None,
            kind=AssetKind.VOICE_MODEL,
            src=index,
            ext="index",
            job=ctx.job,
            parents=parents,
            meta={
                "voice_profile_id": str(profile_id),
                "role": "rvc_index",
                "training_plan_hash": training_plan["input_hash"],
                "training_sample_count": training_plan["sample_count"],
                "training_average_quality": training_plan["average_quality_score"],
                "training_scorer_version": training_plan["scorer_version"],
                "lineage": {
                    "source_asset_ids": [str(asset.id) for asset in parents],
                    "sample_ids": [
                        item["sample_id"] for item in training_plan["samples"]
                    ],
                },
            },
        )
        profile.artifacts = {
            **(profile.artifacts or {}),
            "rvc_model_uri": model_asset.uri,
            "rvc_index_uri": index_asset.uri,
            "rvc_epochs": epochs,
                "rvc_dataset_seconds": seconds,
                "rvc_training_plan_hash": training_plan["input_hash"],
                "rvc_training_sample_count": training_plan["sample_count"],
                "rvc_training_average_quality": training_plan["average_quality_score"],
                "rvc_training_scorer_version": training_plan["scorer_version"],
                "rvc_sample_rate": rvc.TRAIN_SAMPLE_RATE,
        }
        profile.engine_id = "rvc-native"
        profile.status = VoiceProfileStatus.READY
        if profile.global_speaker_id is None:
            profile.global_speaker_id = global_id
        await identities_svc.ensure_voice_identity(session, profile)
        session.add(
            AuditEvent(
                actor=ctx.job.payload.get(
                    "requested_by", f"worker:{ctx.job.worker_id or 'unknown'}"
                ),
                action="voice_profile_trained",
                entity_type="voice_profile",
                entity_id=str(profile_id),
                details={
                    "engine": "rvc-native",
                    "epochs": epochs,
                    "dataset_seconds": seconds,
                    "training_plan_hash": training_plan["input_hash"],
                    "training_sample_count": training_plan["sample_count"],
                    "training_average_quality": training_plan["average_quality_score"],
                    "training_scorer_version": training_plan["scorer_version"],
                    "global_speaker_id": str(global_id),
                },
            )
        )
        await session.commit()
