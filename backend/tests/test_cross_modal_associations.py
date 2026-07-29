import uuid

import httpx
import pytest
import sqlalchemy as sa

from studio.db.models import (
    AuditEvent,
    CrossModalIdentityAssociation,
    Identity,
    IdentityMatchAssertion,
    IdentityObservation,
    MediaFile,
    MediaKind,
    MediaStatus,
    ObservationModality,
    Project,
    Segment,
    SegmentRevision,
    Speaker,
)
from studio.services.cross_modal import association_evidence
from tests.conftest import make_test_app, requires_db

pytestmark = requires_db


async def _logged_in_client():
    application = make_test_app()
    lifespan = application.router.lifespan_context(application)
    await lifespan.__aenter__()
    transport = httpx.ASGITransport(app=application)
    client = httpx.AsyncClient(transport=transport, base_url="http://test")
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "admin@studio.test", "password": "test-admin-password"},
    )
    assert login.status_code == 200, login.text
    return application, lifespan, client


def test_temporal_and_active_speaker_evidence_is_explainable():
    evidence = association_evidence(
        face_start_ms=0,
        face_end_ms=4_000,
        speaker_intervals=[(1_000, 2_000), (2_000, 3_000)],
        face_meta={
            "sampled_observations": [
                {"start_ms": 0, "end_ms": 1_000, "active_speaker_score": 0.1},
                {"start_ms": 1_000, "end_ms": 2_000, "active_speaker_score": 0.9},
                {"start_ms": 2_000, "end_ms": 3_000, "active_speaker_score": 0.8},
                {"start_ms": 3_000, "end_ms": 4_000, "active_speaker_score": 0.1},
            ]
        },
    )

    assert evidence is not None
    assert evidence["temporal_overlap_ms"] == 2_000
    assert evidence["temporal_coverage"] == 0.5
    assert evidence["inside_motion_mean"] == pytest.approx(0.85)
    assert evidence["outside_motion_mean"] == pytest.approx(0.1)
    assert evidence["active_speaker_score"] == pytest.approx(0.82)
    assert evidence["confidence"] == pytest.approx(0.66)
    assert evidence["method"]["human_confirmation_required"] is True
    assert (
        association_evidence(
            face_start_ms=0,
            face_end_ms=4_000,
            speaker_intervals=[(1_000, 3_000)],
            face_meta={},
        )
        is None
    )


async def test_cross_modal_suggestion_review_propagates_known_identity(
    session_factory,
):
    application, lifespan, client = await _logged_in_client()
    try:
        async with session_factory() as session:
            project = Project(name="Cross-modal review")
            session.add(project)
            await session.flush()
            media = MediaFile(
                project_id=project.id,
                display_name="Interview.mp4",
                original_filename="interview.mp4",
                kind=MediaKind.COMPOUND,
                mime_type="video/mp4",
                sha256="a" * 64,
                size_bytes=1,
                duration_ms=4_000,
                status=MediaStatus.READY,
            )
            known_identity = Identity(display_name="Known presenter")
            session.add_all([media, known_identity])
            await session.flush()
            speaker = Speaker(
                project_id=project.id,
                media_file_id=media.id,
                label="SPEAKER_00",
            )
            revision = SegmentRevision(
                media_file_id=media.id,
                rev=1,
                has_diarization=True,
            )
            session.add_all([speaker, revision])
            await session.flush()
            session.add(
                Segment(
                    revision_id=revision.id,
                    start_ms=1_000,
                    end_ms=3_000,
                    speaker_id=speaker.id,
                )
            )
            face = IdentityObservation(
                identity_id=known_identity.id,
                project_id=project.id,
                media_file_id=media.id,
                modality=ObservationModality.VIDEO_FACE_TRACK,
                source_entity_type="test_face_track",
                source_entity_id=uuid.uuid4(),
                start_ms=0,
                end_ms=4_000,
                region={"normalized": {"x": 0.1, "y": 0.1, "width": 0.3, "height": 0.4}},
                meta={
                    "sampled_observations": [
                        {
                            "start_ms": 0,
                            "end_ms": 1_000,
                            "active_speaker_score": 0.1,
                        },
                        {
                            "start_ms": 1_000,
                            "end_ms": 2_000,
                            "active_speaker_score": 0.9,
                        },
                        {
                            "start_ms": 2_000,
                            "end_ms": 3_000,
                            "active_speaker_score": 0.8,
                        },
                        {
                            "start_ms": 3_000,
                            "end_ms": 4_000,
                            "active_speaker_score": 0.1,
                        },
                    ]
                },
            )
            session.add(face)
            await session.flush()
            media.current_revision_id = revision.id
            await session.commit()
            media_id = str(media.id)
            identity_id = str(known_identity.id)

        analyzed = await client.post(
            f"/api/v1/media/{media_id}/identity-associations/analyze",
            json={},
        )
        assert analyzed.status_code == 201, analyzed.text
        assert len(analyzed.json()) == 1
        suggestion = analyzed.json()[0]
        assert suggestion["status"] == "pending"
        assert suggestion["face_identity_id"] == identity_id
        assert suggestion["speaker_identity_id"] is None
        assert suggestion["temporal_overlap_ms"] == 2_000
        assert suggestion["evidence"]["method"]["human_confirmation_required"] is True

        reviewed = await client.post(
            f"/api/v1/identity-associations/{suggestion['id']}/review",
            json={
                "decision": "confirmed",
                "reason": "Lip motion aligns with the presenter speaker rail",
            },
        )
        assert reviewed.status_code == 200, reviewed.text
        assert reviewed.json()["status"] == "confirmed"
        assert reviewed.json()["speaker_identity_id"] == identity_id
        assert reviewed.json()["reviewed_by"] == "admin@studio.test"

        repeat = await client.post(
            f"/api/v1/identity-associations/{suggestion['id']}/review",
            json={
                "decision": "rejected",
                "reason": "Attempt to overwrite an attributed decision",
            },
        )
        assert repeat.status_code == 409

        listed = await client.get(
            f"/api/v1/media/{media_id}/identity-associations"
        )
        assert listed.status_code == 200, listed.text
        assert listed.json()[0]["status"] == "confirmed"

        async with session_factory() as session:
            association = await session.get(
                CrossModalIdentityAssociation,
                uuid.UUID(suggestion["id"]),
            )
            speaker_observation = await session.get(
                IdentityObservation,
                association.speaker_observation_id,
            )
            assert speaker_observation.identity_id == uuid.UUID(identity_id)
            assertion = await session.scalar(
                sa.select(IdentityMatchAssertion).where(
                    IdentityMatchAssertion.observation_id
                    == speaker_observation.id,
                    IdentityMatchAssertion.model_id
                    == "temporal-active-speaker",
                )
            )
            assert assertion is not None
            assert assertion.actor == "admin@studio.test"
            actions = set(
                (
                    await session.execute(
                        sa.select(AuditEvent.action).where(
                            AuditEvent.entity_type.in_(
                                ["media_file", "cross_modal_identity_association"]
                            )
                        )
                    )
                ).scalars()
            )
            assert {
                "cross_modal_identity_association_suggested",
                "cross_modal_identity_associations_analyzed",
                "cross_modal_identity_association_confirmed",
            } <= actions
    finally:
        await client.aclose()
        await lifespan.__aexit__(None, None, None)
        del application
