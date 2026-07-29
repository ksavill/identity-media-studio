"""PostgreSQL API/job coverage for blind exact-input voice model comparisons."""

import json
import uuid

import httpx

from studio.db.models import Setting, VoiceProfile, VoiceProfileStatus
from tests.conftest import drain_jobs, make_test_app, make_wav, requires_db

pytestmark = requires_db


def _ratings(labels: list[str], score: int = 4) -> list[dict]:
    return [
        {
            "label": label,
            "naturalness": score,
            "intelligibility": score,
            "identity_similarity": score,
            "artifact_freedom": score,
            "timing": score,
        }
        for label in labels
    ]


async def test_blind_voice_model_evaluation_renders_rates_and_reveals(
    session_factory,
    settings,
    tmp_path,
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
            profile_ids = []
            for name in ("Model alpha", "Model beta"):
                created = await client.post(
                    "/api/v1/voice-profiles",
                    json={
                        "name": name,
                        "description": "blind comparison",
                    },
                )
                assert created.status_code == 201, created.text
                profile_ids.append(uuid.UUID(created.json()["id"]))
            reference = make_wav(
                tmp_path / "reference.wav",
                duration_s=6.2,
                sample_rate=24_000,
                amplitudes=(0.1,),
            )
            for profile_id in profile_ids:
                enrolled = await client.post(
                    f"/api/v1/voice-profiles/{profile_id}/reference",
                    files={
                        "file": (
                            "reference.wav",
                            reference.read_bytes(),
                            "audio/wav",
                        )
                    },
                )
                assert enrolled.status_code == 200, enrolled.text
            async with session_factory() as session:
                for profile_id in profile_ids:
                    profile = await session.get(VoiceProfile, profile_id)
                    profile.status = VoiceProfileStatus.READY
                    profile.engine_id = "stub-vc"
                    profile.artifacts = {
                        "rvc_training_plan_hash": "f" * 64,
                        "rvc_training_sample_count": 4,
                    }
                session.add_all(
                    [
                        Setting(
                            key="engine_default.asr",
                            value="stub-asr",
                            is_secret=False,
                        ),
                        Setting(
                            key="engine_default.embedding",
                            value="stub-embedding",
                            is_secret=False,
                        ),
                    ]
                )
                await session.commit()

            source = make_wav(
                tmp_path / "comparison.wav",
                duration_s=1.5,
                sample_rate=48_000,
                amplitudes=(0.1,),
            )
            created = await client.post(
                "/api/v1/voice-model-evaluations",
                data={
                    "name": "Blind comparison",
                    "profile_ids": json.dumps([str(value) for value in profile_ids]),
                    "isolate_vocals": "false",
                    "pitch_shift_semitones": "0",
                    "reference_text": "stub transcript segment 0",
                    "language": "en",
                    "recording_condition": "studio",
                    "evaluation_cohort": "held-out narration",
                },
                files={"file": ("comparison.wav", source.read_bytes(), "audio/wav")},
            )
            assert created.status_code == 201, created.text
            evaluation = created.json()
            evaluation_id = evaluation["id"]
            assert evaluation["status"] == "running"
            assert [candidate["label"] for candidate in evaluation["candidates"]] == [
                "A",
                "B",
            ]
            assert all(
                candidate["voice_profile_id"] is None for candidate in evaluation["candidates"]
            )
            assert (
                await drain_jobs(
                    session_factory,
                    application.state.storage,
                    application.state.engines,
                    settings,
                )
                == 2
            )

            ready = await client.get(f"/api/v1/voice-model-evaluations/{evaluation_id}")
            assert ready.status_code == 200, ready.text
            evaluation = ready.json()
            assert evaluation["status"] == "ready"
            assert evaluation["params"]["quality_context"] == {
                "reference_text_sha256": (
                    "72366b2e217807d6232341e209c08b5aa79176c6a9a707b1975e39563e4c1967"
                ),
                "language": "en",
                "recording_condition": "studio",
                "evaluation_cohort": "held-out narration",
            }
            for candidate in evaluation["candidates"]:
                metrics = candidate["automated_metrics"]
                assert candidate["output_asset_id"], metrics
                assert metrics["scope"] == "technical_output_evidence_not_perceptual_quality", (
                    metrics
                )
                assert metrics["wer"] == 0, metrics
                assert -1 <= metrics["voice_similarity"] <= 1, metrics
                assert metrics["asr_engine"]["id"] == "stub-asr", metrics
                assert metrics["embedding_engine"]["id"] == "stub-embedding", metrics
                assert candidate["voice_profile_id"] is None
            labels = [candidate["label"] for candidate in evaluation["candidates"]]
            blocked_evidence = await client.get(
                f"/api/v1/voice-model-evaluations/{evaluation_id}/evidence"
            )
            assert blocked_evidence.status_code == 409, blocked_evidence.text
            early_reveal = await client.post(
                f"/api/v1/voice-model-evaluations/{evaluation_id}/reveal"
            )
            assert early_reveal.status_code == 409, early_reveal.text
            rating = await client.put(
                f"/api/v1/voice-model-evaluations/{evaluation_id}/rating",
                json={
                    "ratings": _ratings(labels),
                    "preferred_label": labels[0],
                    "note": "Rated on headphones before model reveal.",
                },
            )
            assert rating.status_code == 200, rating.text
            assert rating.json()["my_rating"]["blind"] is True
            assert rating.json()["aggregate"]["blind_rating_count"] == 1
            assert rating.json()["aggregate"]["candidates"][labels[0]]["preference_count"] == 1

            revealed = await client.post(f"/api/v1/voice-model-evaluations/{evaluation_id}/reveal")
            assert revealed.status_code == 200, revealed.text
            body = revealed.json()
            assert body["revealed_by"] == "admin@studio.test"
            assert {candidate["voice_profile_id"] for candidate in body["candidates"]} == {
                str(value) for value in profile_ids
            }
            assert {candidate["profile_name"] for candidate in body["candidates"]} == {
                "Model alpha",
                "Model beta",
            }
            evidence = await client.get(f"/api/v1/voice-model-evaluations/{evaluation_id}/evidence")
            assert evidence.status_code == 200, evidence.text
            evidence_body = evidence.json()
            assert (
                evidence_body["schema"]
                == "identity-media-studio.voice-model-evaluation-evidence.v1"
            )
            assert evidence_body["provider_evidence"]["complete_for_voice_quality_scope"] is False
            assert "minimum_two_blind_reviewers" in evidence_body["provider_evidence"]["missing"]
            assert all(candidate["model_fingerprint"] for candidate in evidence_body["candidates"])
            locked = await client.put(
                f"/api/v1/voice-model-evaluations/{evaluation_id}/rating",
                json={
                    "ratings": _ratings(labels, score=5),
                    "preferred_label": labels[1],
                    "note": "This post-reveal mutation must not alter blind evidence.",
                },
            )
            assert locked.status_code == 409, locked.text
