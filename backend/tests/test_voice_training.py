"""PostgreSQL API/job coverage for voice evidence curation."""

import uuid

import httpx
import sqlalchemy as sa

from studio.db.models import (
    Asset,
    AssetKind,
    GlobalSpeaker,
    Job,
    JobStatus,
    JobType,
    MediaFile,
    MediaKind,
    MediaStatus,
    Project,
    Segment,
    SegmentRevision,
    SegmentSource,
    Speaker,
    VoiceProfile,
)
from studio.services import assets as assets_svc
from studio.services import voice_training
from tests.conftest import drain_jobs, make_test_app, make_wav, requires_db

pytestmark = requires_db


async def test_voice_training_quality_curation_freezes_reference_and_model_inputs(
    session_factory,
    settings,
    tmp_path,
    monkeypatch,
):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={
                    "email": "admin@studio.test",
                    "password": "test-admin-password",
                },
            )
            assert login.status_code == 200, login.text
            created = await client.post(
                "/api/v1/voice-profiles",
                json={
                    "name": "Curated voice",
                    "description": "quality curation test",
                },
            )
            assert created.status_code == 201, created.text
            profile_id = uuid.UUID(created.json()["id"])

            source_path = make_wav(
                tmp_path / "curation.wav",
                duration_s=26,
                sample_rate=24_000,
                block_s=2,
                amplitudes=(0.10, 0.18),
            )
            async with session_factory() as session:
                profile = await session.get(VoiceProfile, profile_id)
                project = Project(name="Voice curation project", description="", settings={})
                session.add(project)
                await session.flush()
                global_speaker = GlobalSpeaker(
                    name="Curated speaker",
                    sample_seconds=24,
                    identity_id=profile.identity_id,
                )
                media = MediaFile(
                    project_id=project.id,
                    display_name="Curated source",
                    original_filename="curation.wav",
                    kind=MediaKind.AUDIO,
                    mime_type="audio/wav",
                    sha256="a" * 64,
                    size_bytes=source_path.stat().st_size,
                    probe={},
                    duration_ms=26_000,
                    status=MediaStatus.READY,
                )
                session.add_all([global_speaker, media])
                await session.flush()
                profile.global_speaker_id = global_speaker.id
                speaker = Speaker(
                    project_id=project.id,
                    media_file_id=media.id,
                    label="OWNER",
                    global_speaker_id=global_speaker.id,
                )
                revision = SegmentRevision(
                    media_file_id=media.id,
                    rev=1,
                    author="reviewer@example.com",
                    note="human-confirmed training evidence",
                    has_diarization=True,
                    has_transcription=True,
                )
                session.add_all([speaker, revision])
                await session.flush()
                session.add_all(
                    [
                        Segment(
                            revision_id=revision.id,
                            start_ms=start_ms,
                            end_ms=end_ms,
                            speaker_id=speaker.id,
                            confidence=0.99,
                            transcription_confidence=0.98,
                            overlap_status="none",
                            source=SegmentSource.HUMAN,
                            text=f"Reviewed sample {index}",
                        )
                        for index, (start_ms, end_ms) in enumerate(
                            ((0, 8_000), (8_500, 16_500), (17_000, 25_000)),
                            start=1,
                        )
                    ]
                )
                media.current_revision_id = revision.id
                await assets_svc.add_asset(
                    session,
                    application.state.storage,
                    project_id=project.id,
                    media_file_id=media.id,
                    kind=AssetKind.MASTER_WAV,
                    src=source_path,
                    ext="wav",
                )
                await session.commit()

            scan = await client.post(
                f"/api/v1/voice-profiles/{profile_id}/training-data/scan"
            )
            assert scan.status_code == 201, scan.text
            assert scan.json()["type"] == "analyze_voice_training_data"
            assert (
                await drain_jobs(
                    session_factory,
                    application.state.storage,
                    application.state.engines,
                    settings,
                )
                == 1
            )

            data = await client.get(
                f"/api/v1/voice-profiles/{profile_id}/training-data"
            )
            assert data.status_code == 200, data.text
            evidence = data.json()
            assert evidence["summary"]["candidate_count"] == 3
            assert evidence["summary"]["selected_count"] == 3
            assert evidence["summary"]["ready_to_train"] is True
            assert all(sample["eligible"] for sample in evidence["samples"])
            assert all(sample["selected"] for sample in evidence["samples"])

            first = evidence["samples"][0]
            excluded = await client.patch(
                f"/api/v1/voice-profiles/{profile_id}/training-data/{first['id']}",
                json={
                    "selection": "excluded",
                    "note": "Background appliance is audible.",
                },
            )
            assert excluded.status_code == 200, excluded.text
            assert excluded.json()["curated_by"] == "admin@studio.test"
            blocked_train = await client.post(
                f"/api/v1/voice-profiles/{profile_id}/train",
                json={"params": {}},
            )
            assert blocked_train.status_code == 409, blocked_train.text
            assert "at least 20s" in blocked_train.text

            included = await client.patch(
                f"/api/v1/voice-profiles/{profile_id}/training-data/{first['id']}",
                json={
                    "selection": "included",
                    "note": "Auditioned and accepted by the voice editor.",
                },
            )
            assert included.status_code == 200, included.text

            reference = await client.post(
                f"/api/v1/voice-profiles/{profile_id}/training-data/reference"
            )
            assert reference.status_code == 201, reference.text
            assert reference.json()["type"] == "build_voice_reference"
            assert (
                await drain_jobs(
                    session_factory,
                    application.state.storage,
                    application.state.engines,
                    settings,
                )
                == 1
            )
            async with session_factory() as session:
                profile = await session.get(VoiceProfile, profile_id)
                reference_asset = await session.get(
                    Asset,
                    uuid.UUID(profile.reference_asset_ids[0]),
                )
                assert reference_asset.meta["role"] == "curated_voice_reference"
                assert reference_asset.meta["sample_count"] == 3
                assert len(reference_asset.meta["training_plan_hash"]) == 64

            train = await client.post(
                f"/api/v1/voice-profiles/{profile_id}/train",
                json={"params": {"epochs": 1}},
            )
            assert train.status_code == 201, train.text
            assert train.json()["type"] == "train_voice"
            async with session_factory() as session:
                job = await session.scalar(
                    sa.select(Job)
                    .where(
                        Job.type == JobType.TRAIN_VOICE,
                        Job.id == uuid.UUID(train.json()["id"]),
                    )
                )
                plan = job.payload["training_plan"]
                assert plan["purpose"] == "training"
                assert plan["sample_count"] == 3
                assert len(plan["input_hash"]) == 64
                assert all(item["source_asset_sha256"] for item in plan["samples"])

            original_verify = application.state.storage.verify
            verify_calls: list[str] = []

            def counted_verify(uri: str, expected_sha256: str) -> bool:
                verify_calls.append(uri)
                return original_verify(uri, expected_sha256)

            monkeypatch.setattr(application.state.storage, "verify", counted_verify)
            async with session_factory() as session:
                materialized = await voice_training.validate_plan(
                    session,
                    application.state.storage,
                    plan,
                    purpose="training",
                )
                assert len(materialized) == 3
            assert len(verify_calls) == 1

            verify_calls.clear()
            async with session_factory() as session:
                failed_job = await session.get(Job, uuid.UUID(train.json()["id"]))
                failed_job.status = JobStatus.FAILED
                failed_job.error = "training failed"
                await session.commit()

            detail = await client.get(f"/api/v1/jobs/{train.json()['id']}")
            assert detail.status_code == 200, detail.text
            assert detail.json()["can_retry"] is True
            assert verify_calls == []

            retry = await client.post(f"/api/v1/jobs/{train.json()['id']}/retry")
            assert retry.status_code == 200, retry.text
            assert len(verify_calls) == 1
