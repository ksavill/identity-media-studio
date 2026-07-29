"""PostgreSQL API/job coverage for multilingual dubbing."""

import hashlib
import json

import httpx

from studio.db.models import (
    AssetKind,
    GlobalSpeaker,
    Identity,
    MediaFile,
    MediaKind,
    MediaStatus,
    Project,
    Segment,
    SegmentRevision,
    Speaker,
    VoiceProfile,
    VoiceProfileStatus,
)
from studio.engines.openai_tts import OpenAiTts
from studio.services import assets as assets_svc
from studio.services import transcript_translation
from tests.conftest import drain_jobs, make_test_app, make_wav, requires_db

pytestmark = requires_db


async def test_dubbing_freezes_plan_and_delivers(
    session_factory,
    settings,
    tmp_path,
    monkeypatch,
):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        source_path = make_wav(
            tmp_path / "source.wav",
            duration_s=2,
            sample_rate=48_000,
        )
        source_sha = hashlib.sha256(source_path.read_bytes()).hexdigest()
        async with session_factory() as session:
            project = Project(name="Dubbing project", description="", settings={})
            identity = Identity(display_name="Avery", description="")
            session.add_all([project, identity])
            await session.flush()
            global_speaker = GlobalSpeaker(
                name="Avery",
                notes="",
                sample_seconds=2,
                identity_id=identity.id,
            )
            media = MediaFile(
                project_id=project.id,
                display_name="Source interview",
                original_filename="source.wav",
                kind=MediaKind.AUDIO,
                mime_type="audio/wav",
                sha256=source_sha,
                size_bytes=source_path.stat().st_size,
                probe={},
                duration_ms=2_000,
                status=MediaStatus.READY,
            )
            session.add_all([global_speaker, media])
            await session.flush()
            speaker = Speaker(
                project_id=project.id,
                media_file_id=media.id,
                label="Avery",
                global_speaker_id=global_speaker.id,
            )
            revision = SegmentRevision(
                media_file_id=media.id,
                rev=1,
                author="test",
                note="reviewed",
                has_diarization=True,
                has_transcription=True,
                transcription_mode="reviewed",
            )
            profile = VoiceProfile(
                name="Avery voice",
                description="",
                status=VoiceProfileStatus.READY,
                engine_id="stub-vc",
                artifacts={},
                reference_asset_ids=[],
                global_speaker_id=global_speaker.id,
                identity_id=identity.id,
            )
            session.add_all([speaker, revision, profile])
            await session.flush()
            segment = Segment(
                revision_id=revision.id,
                start_ms=250,
                end_ms=1_750,
                speaker_id=speaker.id,
                confidence=0.99,
                transcription_confidence=0.99,
                text="Welcome to IMS.",
                words=[],
            )
            session.add(segment)
            media.current_revision_id = revision.id
            await session.flush()
            source_asset = await assets_svc.add_asset(
                session,
                application.state.storage,
                project_id=project.id,
                media_file_id=media.id,
                kind=AssetKind.SOURCE,
                src=source_path,
                ext="wav",
                known_sha256=source_sha,
            )
            segment_payload = {
                "id": str(segment.id),
                "start_ms": segment.start_ms,
                "end_ms": segment.end_ms,
                "speaker": speaker.label,
                "speaker_id": str(speaker.id),
                "text": segment.text,
                "channel_index": None,
                "channel_label": None,
                "words": [],
            }
            fingerprint = transcript_translation.transcript_fingerprint([segment_payload])
            translation_payload = {
                "schema": transcript_translation.SCHEMA,
                "media_file_id": str(media.id),
                "source_revision_id": str(revision.id),
                "source_transcript_fingerprint": fingerprint,
                "source_language": "en",
                "target_language": "es",
                "provider": {"id": "stub-translation", "version": "1"},
                "summary": {"translated_segment_count": 1},
                "segments": [
                    {
                        "id": "trn_test",
                        "source_segment_id": str(segment.id),
                        "source_segment_index": 0,
                        "start_ms": segment.start_ms,
                        "end_ms": segment.end_ms,
                        "translated_text": "Bienvenidos a IMS.",
                        "confidence": 0.99,
                        "source_alignment": {
                            "revision_id": str(revision.id),
                            "segment_id": str(segment.id),
                            "start_ms": segment.start_ms,
                            "end_ms": segment.end_ms,
                            "translated_word_timing_claim": False,
                        },
                        "attributes": {},
                    }
                ],
            }
            translation_path = tmp_path / "translation.json"
            translation_path.write_text(
                json.dumps(translation_payload),
                encoding="utf-8",
            )
            translation_asset = await assets_svc.add_asset(
                session,
                application.state.storage,
                project_id=project.id,
                media_file_id=media.id,
                kind=AssetKind.TRANSLATED_TRANSCRIPT,
                src=translation_path,
                ext="json",
                parents=[source_asset],
                meta={
                    "revision_id": str(revision.id),
                    "source_transcript_fingerprint": fingerprint,
                    "source_language": "en",
                    "target_language": "es",
                    "translated_segment_count": 1,
                },
            )
            await session.commit()
            ids = {
                "project": str(project.id),
                "media": str(media.id),
                "speaker": str(speaker.id),
                "profile": str(profile.id),
                "translation": str(translation_asset.id),
            }

        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={
                    "email": "admin@studio.test",
                    "password": "test-admin-password",
                },
            )
            assert login.status_code == 200, login.text
            key = await client.put(
                "/api/v1/settings",
                json={"key": "openai_api_key", "value": "sk-test-only"},
            )
            assert key.status_code == 200
            dictionary = await client.post(
                f"/api/v1/projects/{ids['project']}/pronunciations/entries",
                json={
                    "phrase": "IMS",
                    "pronunciation": "eye em ess",
                    "alphabet": "alias",
                    "language": "es",
                },
            )
            assert dictionary.status_code == 201, dictionary.text
            frozen_fingerprint = dictionary.json()["fingerprint"]
            request_body = {
                "translation_asset_id": ids["translation"],
                "assignments": [
                    {
                        "speaker_id": ids["speaker"],
                        "voice_profile_id": ids["profile"],
                        "carrier_voice": "marin",
                    }
                ],
                "background_mode": "dub_only",
                "instructions": "Natural Spanish delivery.",
                "speech_controls": {
                    "pace": 0.95,
                    "emotion": "warm",
                    "style": "conversational",
                },
            }
            preflight = await client.post(
                f"/api/v1/media/{ids['media']}/dubbing/preflight",
                json=request_body,
            )
            assert preflight.status_code == 200, preflight.text
            assert preflight.json()["ready"] is True
            assert preflight.json()["pronunciation_fingerprint"] == frozen_fingerprint

            requested = await client.post(
                f"/api/v1/media/{ids['media']}/dubbing-renders",
                json=request_body,
            )
            assert requested.status_code == 201, requested.text
            render_id = requested.json()["id"]

            changed_dictionary = await client.patch(
                f"/api/v1/projects/{ids['project']}/pronunciations/entries/"
                f"{dictionary.json()['entries'][0]['id']}",
                json={"pronunciation": "I M S"},
            )
            assert changed_dictionary.status_code == 200
            assert changed_dictionary.json()["fingerprint"] != frozen_fingerprint

            spoken: list[str] = []

            def fake_generate(self, text, out_wav, params, secrets):
                spoken.append(text)
                assert params["language"] == "es"
                assert params["speed"] == 0.95
                assert params["instructions"] == (
                    "Use a warm emotional delivery. "
                    "Use a conversational speaking style. "
                    "Natural Spanish delivery."
                )
                make_wav(
                    out_wav,
                    duration_s=0.8,
                    sample_rate=48_000,
                )

            monkeypatch.setattr(OpenAiTts, "generate", fake_generate)
            execute = await client.post(
                f"/api/v1/dubbing-renders/{render_id}/execute",
                json={},
            )
            assert execute.status_code == 201, execute.text
            assert execute.json()["job"]["type"] == "dub_media"
            assert (
                await drain_jobs(
                    session_factory,
                    application.state.storage,
                    application.state.engines,
                    settings,
                )
                == 1
            )
            assert spoken == ["Bienvenidos a eye em ess."]

            result = await client.get(f"/api/v1/dubbing-renders/{render_id}")
            assert result.status_code == 200
            assert result.json()["status"] == "succeeded"
            output_asset_id = result.json()["output_asset_id"]
            output = await client.get(
                f"/api/v1/assets/{output_asset_id}/download",
            )
            assert output.status_code == 200, output.text
            assert output.headers["content-type"].startswith("audio/wav")
            assert output.headers["x-studio-synthetic-audio"] == "true"
            detection = await client.get(
                f"/api/v1/assets/{output_asset_id}/detect-synthetic-audio"
            )
            assert detection.status_code == 200, detection.text
            assert detection.json()["status"] == "verified"
            media_detail = await client.get(f"/api/v1/media/{ids['media']}")
            dubbed = next(
                asset for asset in media_detail.json()["assets"] if asset["id"] == output_asset_id
            )
            assert dubbed["kind"] == "dubbed_audio"
            assert dubbed["meta"]["synthetic_media"] is True
            assert dubbed["meta"]["synthetic_audio"]["schema"] == (
                "identity-media-studio.synthetic-audio.v1"
            )
            assert dubbed["meta"]["pronunciation"]["dictionary_fingerprint"] == frozen_fingerprint
            assert dubbed["meta"]["speech_controls"]["applied"]["pace"]["mode"] == "native"
