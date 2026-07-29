"""PostgreSQL lifecycle for face and voice similarity discovery."""

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa

from studio.db.models import (
    AuditEvent,
    Identity,
    IdentityObservation,
    IdentityObservationEmbedding,
    IdentityScope,
    Job,
    JobStatus,
    JobType,
    Lane,
    MediaFile,
    MediaKind,
    ModelProvider,
    ObservationModality,
    RouteDecision,
    Speaker,
    SpeakerEmbedding,
)
from tests.conftest import requires_db

pytestmark = requires_db


async def test_evaluated_similarity_respects_identity_visibility(
    api,
    session_factory,
):
    client, _application = api
    project = await client.post(
        "/api/v1/projects",
        json={"name": "Similarity project"},
    )
    assert project.status_code == 201, project.text
    project_id = uuid.UUID(project.json()["id"])

    async with session_factory() as session:
        face_provider = await session.scalar(
            sa.select(ModelProvider).where(
                ModelProvider.key == "stub-face-detection"
            )
        )
        voice_provider = await session.scalar(
            sa.select(ModelProvider).where(ModelProvider.key == "stub-embedding")
        )
        assert face_provider is not None
        assert face_provider.promoted_evaluation_run_id is not None
        assert voice_provider is not None
        assert voice_provider.promoted_evaluation_run_id is not None
        face_evaluation_id = face_provider.promoted_evaluation_run_id
        voice_evaluation_id = voice_provider.promoted_evaluation_run_id
        source_face_route = RouteDecision(
            request_id="test:similarity:source-face",
            context_hash="f" * 64,
            project_id=project_id,
            capability="detection",
            selected_provider_id=face_provider.id,
            evaluation_run_id=face_provider.promoted_evaluation_run_id,
            mode="preferred",
            candidates=[],
            reasons=["test_evaluated_route"],
            context={},
        )
        candidate_face_route = RouteDecision(
            request_id="test:similarity:candidate-face",
            context_hash="c" * 64,
            project_id=project_id,
            capability="detection",
            selected_provider_id=face_provider.id,
            evaluation_run_id=face_provider.promoted_evaluation_run_id,
            mode="preferred",
            candidates=[],
            reasons=["test_evaluated_route"],
            context={},
        )
        voice_route = RouteDecision(
            request_id="test:similarity:voice",
            context_hash="e" * 64,
            project_id=project_id,
            capability="embedding",
            selected_provider_id=voice_provider.id,
            evaluation_run_id=voice_provider.promoted_evaluation_run_id,
            mode="preferred",
            candidates=[],
            reasons=["test_evaluated_route"],
            context={},
        )
        source_photo = MediaFile(
            project_id=project_id,
            display_name="source-face.jpg",
            original_filename="source-face.jpg",
            kind=MediaKind.IMAGE,
            mime_type="image/jpeg",
            sha256="1" * 64,
            size_bytes=100,
        )
        candidate_photo = MediaFile(
            project_id=project_id,
            display_name="candidate-face.jpg",
            original_filename="candidate-face.jpg",
            kind=MediaKind.IMAGE,
            mime_type="image/jpeg",
            sha256="2" * 64,
            size_bytes=100,
        )
        source_audio = MediaFile(
            project_id=project_id,
            display_name="source-voice.wav",
            original_filename="source-voice.wav",
            kind=MediaKind.AUDIO,
            mime_type="audio/wav",
            sha256="3" * 64,
            size_bytes=100,
        )
        candidate_audio = MediaFile(
            project_id=project_id,
            display_name="candidate-voice.wav",
            original_filename="candidate-voice.wav",
            kind=MediaKind.AUDIO,
            mime_type="audio/wav",
            sha256="4" * 64,
            size_bytes=100,
        )
        known = Identity(
            display_name="Known Candidate",
            scope=IdentityScope.WORKSPACE,
        )
        session.add_all(
            [
                source_face_route,
                candidate_face_route,
                voice_route,
                source_photo,
                candidate_photo,
                source_audio,
                candidate_audio,
                known,
            ]
        )
        await session.flush()
        source_face_job = Job(
            type=JobType.ANALYZE_PHOTO,
            status=JobStatus.SUCCEEDED,
            lane=Lane.CPU,
            project_id=project_id,
            media_file_id=source_photo.id,
            route_decision_ids=[str(source_face_route.id)],
            finished_at=datetime.now(UTC),
        )
        candidate_face_job = Job(
            type=JobType.ANALYZE_PHOTO,
            status=JobStatus.SUCCEEDED,
            lane=Lane.CPU,
            project_id=project_id,
            media_file_id=candidate_photo.id,
            route_decision_ids=[str(candidate_face_route.id)],
            finished_at=datetime.now(UTC),
        )
        voice_job = Job(
            type=JobType.MATCH_SPEAKERS,
            status=JobStatus.SUCCEEDED,
            lane=Lane.CPU,
            project_id=project_id,
            route_decision_ids=[str(voice_route.id)],
            finished_at=datetime.now(UTC),
        )
        session.add_all([source_face_job, candidate_face_job, voice_job])
        await session.flush()
        source_face = IdentityObservation(
            project_id=project_id,
            media_file_id=source_photo.id,
            modality=ObservationModality.PHOTO_FACE,
            source_entity_type="photo_face",
        )
        candidate_face = IdentityObservation(
            identity_id=known.id,
            project_id=project_id,
            media_file_id=candidate_photo.id,
            modality=ObservationModality.PHOTO_FACE,
            source_entity_type="photo_face",
        )
        source_speaker = Speaker(
            project_id=project_id,
            media_file_id=source_audio.id,
            label="VOICE_00",
        )
        candidate_speaker = Speaker(
            project_id=project_id,
            media_file_id=candidate_audio.id,
            label="VOICE_01",
        )
        session.add_all(
            [source_face, candidate_face, source_speaker, candidate_speaker]
        )
        await session.flush()
        session.add_all(
            [
                IdentityObservationEmbedding(
                    observation_id=source_face.id,
                    modality=source_face.modality,
                    model_id="stub-face-detection",
                    model_version="1",
                    dimension=4,
                    vector=[1.0, 0.0, 0.0, 0.0],
                    normalized=True,
                    meta={
                        "provenance": "evaluated_worker",
                        "producer_job_id": str(source_face_job.id),
                        "route_decision_id": str(source_face_route.id),
                    },
                ),
                IdentityObservationEmbedding(
                    observation_id=candidate_face.id,
                    modality=candidate_face.modality,
                    model_id="stub-face-detection",
                    model_version="1",
                    dimension=4,
                    vector=[0.99, 0.01, 0.0, 0.0],
                    normalized=True,
                    meta={
                        "provenance": "evaluated_worker",
                        "producer_job_id": str(candidate_face_job.id),
                        "route_decision_id": str(candidate_face_route.id),
                    },
                ),
                SpeakerEmbedding(
                    speaker_id=source_speaker.id,
                    media_file_id=source_audio.id,
                    vector=[1.0, *([0.0] * 255)],
                    model_id="stub-embedding",
                    model_version=voice_provider.version,
                    producer_job_id=voice_job.id,
                    route_decision_id=voice_route.id,
                    speech_seconds=3,
                    stale=False,
                ),
                SpeakerEmbedding(
                    speaker_id=candidate_speaker.id,
                    media_file_id=candidate_audio.id,
                    vector=[0.99, 0.01, *([0.0] * 254)],
                    model_id="stub-embedding",
                    model_version=voice_provider.version,
                    producer_job_id=voice_job.id,
                    route_decision_id=voice_route.id,
                    speech_seconds=4,
                    stale=False,
                ),
            ]
        )
        await session.commit()
        source_face_id = source_face.id
        source_speaker_id = source_speaker.id
        known_id = known.id
        source_face_route_id = source_face_route.id
        candidate_face_route_id = candidate_face_route.id
        voice_route_id = voice_route.id

    face = await client.get(
        f"/api/v1/identity-observations/{source_face_id}/similar",
        params={"max_distance": 0.2},
    )
    assert face.status_code == 200, face.text
    assert face.json()[0]["assigned_identity_id"] == str(known_id)
    assert face.json()[0]["assigned_display_name"] == "Known Candidate"
    assert face.json()[0]["evaluation_run_id"] == str(face_evaluation_id)
    assert face.json()[0]["candidate_evaluation_run_id"] == str(face_evaluation_id)
    assert face.json()[0]["source_route_decision_id"] == str(source_face_route_id)
    assert face.json()[0]["candidate_route_decision_id"] == str(
        candidate_face_route_id
    )
    assert "vector" not in face.text

    voice = await client.get(
        f"/api/v1/speakers/{source_speaker_id}/similar-appearances",
        params={"max_distance": 0.2},
    )
    assert voice.status_code == 200, voice.text
    assert voice.json()[0]["media_name"] == "candidate-voice.wav"
    assert voice.json()[0]["identity_name"] is None
    assert voice.json()[0]["evaluation_run_id"] == str(voice_evaluation_id)
    assert voice.json()[0]["candidate_evaluation_run_id"] == str(voice_evaluation_id)
    assert voice.json()[0]["source_route_decision_id"] == str(voice_route_id)
    assert voice.json()[0]["candidate_route_decision_id"] == str(voice_route_id)
    assert "vector" not in voice.text

    async with session_factory() as session:
        actions = set(
            (
                await session.execute(
                    sa.select(AuditEvent.action).where(
                        AuditEvent.action.in_(
                            [
                                "identity_visual_similarity_viewed",
                                "identity_voice_similarity_viewed",
                            ]
                        )
                    )
                )
            ).scalars()
        )
        assert actions == {
            "identity_visual_similarity_viewed",
            "identity_voice_similarity_viewed",
        }
