"""Speaker Hub: appearances, merge, split, and promote-to-voice-profile."""

import asyncio
import time
from pathlib import Path

import numpy as np
import pytest
import sqlalchemy as sa

from studio.api.routes import speakers as speaker_routes
from studio.db.models import (
    AssetKind,
    GlobalSpeaker,
    MediaFile,
    Project,
    Speaker,
    SpeakerEmbedding,
    VoiceProfileStatus,
)
from studio.engines.base import SegmentDraft
from studio.media import dsp
from studio.services import assets as assets_svc
from studio.services import segments as segments_svc
from studio.services import speaker_hub
from tests.conftest import make_wav, requires_db

pytestmark = requires_db

DIM = 256


def _vec(hot: int) -> list[float]:
    v = np.zeros(DIM, dtype=np.float32)
    v[hot] = 1.0
    return v.tolist()


async def _seed(session_factory, storage, tmp_path):
    """Project with 2 media (with master assets), 2 speakers linked to 2 globals."""
    async with session_factory() as session:
        project = Project(name="hub-proj")
        session.add(project)
        await session.flush()

        media_ids = []
        speaker_ids = {}
        for i, name in enumerate(("one", "two")):
            wav = make_wav(
                tmp_path / f"{name}.wav", duration_s=10.0, amplitudes=(0.3,), freq=200 + i * 50
            )
            media = MediaFile(
                project_id=project.id,
                display_name=f"{name}.wav",
                sha256=name.ljust(64, "0"),
                size_bytes=1,
            )
            session.add(media)
            await session.flush()
            await assets_svc.add_asset(
                session,
                storage,
                project_id=project.id,
                media_file_id=media.id,
                kind=AssetKind.MASTER_WAV,
                src=wav,
                ext="wav",
            )
            drafts = [
                SegmentDraft(0, 4000, "alice"),
                SegmentDraft(4000, 7000, "bob"),
                SegmentDraft(7000, 10000, "alice"),
            ]
            await segments_svc.create_revision(session, media, drafts, author="test")
            media_ids.append(media.id)

        speakers = (await session.execute(sa.select(Speaker))).scalars().all()
        g_alice = GlobalSpeaker(
            name="alice-g", centroid=_vec(1), embedding_model_id="m", sample_seconds=10
        )
        g_bob = GlobalSpeaker(
            name="bob-g", centroid=_vec(5), embedding_model_id="m", sample_seconds=6
        )
        session.add_all([g_alice, g_bob])
        await session.flush()
        for s in speakers:
            g = g_alice if s.label == "alice" else g_bob
            s.global_speaker_id = g.id
            speaker_ids[(s.label, s.media_file_id)] = s.id
            session.add(
                SpeakerEmbedding(
                    speaker_id=s.id,
                    media_file_id=s.media_file_id,
                    global_speaker_id=g.id,
                    vector=_vec(1 if s.label == "alice" else 5),
                    model_id="m",
                    speech_seconds=7.0 if s.label == "alice" else 3.0,
                )
            )
        await session.commit()
        return project.id, media_ids, speaker_ids, g_alice.id, g_bob.id


async def test_appearances(session_factory, storage, tmp_path):
    _, media_ids, speaker_ids, g_alice, _ = await _seed(session_factory, storage, tmp_path)
    async with session_factory() as session:
        rows = await speaker_hub.appearances(session, g_alice)
        samples = [
            await speaker_hub.best_sample_for_speaker(
                session, speaker_ids[("alice", media_file_id)], media_file_id
            )
            for media_file_id in media_ids
        ]
    assert len(rows) == 2  # alice appears in both media
    assert {r["media_file_id"] for r in rows} == {str(m) for m in media_ids}
    assert all(r["segments"] == 2 and r["speech_ms"] == 7000 for r in rows)
    assert [sample["media_file_id"] for sample in samples] == media_ids


async def test_project_speaker_segment_evidence_and_audio_exports(
    session_factory, storage, tmp_path
):
    _, media_ids, speaker_ids, _, _ = await _seed(session_factory, storage, tmp_path)
    speaker_id = speaker_ids[("alice", media_ids[0])]

    async with session_factory() as session:
        rows = await speaker_hub.speaker_segments(session, speaker_id)
        assert len(rows) == 2
        assert {row["media_file_id"] for row in rows} == {media_ids[0]}
        assert all(row["end_ms"] > row["start_ms"] for row in rows)

        segment = rows[0]
        single = await speaker_routes.export_project_speaker_segment_audio(
            speaker_id, segment["id"], session, storage
        )
        aggregate = await speaker_routes.export_project_speaker_audio(speaker_id, session, storage)

    single_path = Path(single.path)
    aggregate_path = Path(aggregate.path)
    single_audio, single_rate = dsp.read_wav(single_path)
    aggregate_audio, aggregate_rate = dsp.read_wav(aggregate_path)
    assert single_audio.shape[0] == int(
        (segment["end_ms"] - segment["start_ms"]) / 1000 * single_rate
    )
    assert aggregate_audio.shape[0] == 7 * aggregate_rate
    assert "all-segments.wav" in aggregate.headers["content-disposition"]

    assert single.background is not None
    assert aggregate.background is not None
    await single.background()
    await aggregate.background()
    assert not single_path.exists()
    assert not aggregate_path.exists()


async def test_merge_moves_everything_and_recomputes(session_factory, storage, tmp_path):
    _, _, _, g_alice, g_bob = await _seed(session_factory, storage, tmp_path)
    async with session_factory() as session:
        kept = await speaker_hub.merge(session, g_alice, g_bob)
        await session.commit()
        assert kept.id == g_alice
    async with session_factory() as session:
        assert await session.get(GlobalSpeaker, g_bob) is None
        speakers = (await session.execute(sa.select(Speaker))).scalars().all()
        assert all(s.global_speaker_id == g_alice for s in speakers)
        embs = (await session.execute(sa.select(SpeakerEmbedding))).scalars().all()
        assert all(e.global_speaker_id == g_alice for e in embs)
        g = await session.get(GlobalSpeaker, g_alice)
        assert g.sample_seconds == pytest.approx(20.0)  # 2×7 + 2×3
        with pytest.raises(ValueError):
            await speaker_hub.merge(session, g_alice, g_alice)


async def test_split_detaches_speaker(session_factory, storage, tmp_path):
    _, media_ids, speaker_ids, g_alice, _ = await _seed(session_factory, storage, tmp_path)
    async with session_factory() as session:
        speaker_id = speaker_ids[("alice", media_ids[0])]
        fresh = await speaker_hub.split(session, g_alice, speaker_id)
        await session.commit()
        fresh_id = fresh.id
    async with session_factory() as session:
        speaker = await session.get(Speaker, speaker_id)
        assert speaker.global_speaker_id == fresh_id
        old = await session.get(GlobalSpeaker, g_alice)
        assert old.sample_seconds == pytest.approx(7.0) and old.centroid is not None
        fresh = await session.get(GlobalSpeaker, fresh_id)
        assert fresh.sample_seconds == pytest.approx(7.0)


async def test_promote_to_voice_profile(session_factory, storage, tmp_path, monkeypatch):
    _, _, _, g_alice, _ = await _seed(session_factory, storage, tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    original_concatenate = speaker_hub.dsp.concatenate_wav_slices

    def slow_concatenate(*args):
        time.sleep(0.15)
        return original_concatenate(*args)

    monkeypatch.setattr(speaker_hub.dsp, "concatenate_wav_slices", slow_concatenate)
    async with session_factory() as session:
        promote_task = asyncio.create_task(
            speaker_hub.promote_to_voice_profile(
                session,
                storage,
                global_id=g_alice,
                name="alice-voice",
                description="",
                work_dir=work,
            )
        )
        await asyncio.sleep(0.02)
        assert not promote_task.done()
        profile = await promote_task
        await session.commit()
        profile_id = profile.id
    async with session_factory() as session:
        from studio.db.models import VoiceProfile

        profile = await session.get(VoiceProfile, profile_id)
        assert profile.status == VoiceProfileStatus.READY
        ref = await speaker_hub.find_reference_asset(session, profile)
        assert ref is not None and ref.kind == AssetKind.VOICE_REFERENCE
        # alice has 4×(4s or 3s) usable segments -> comfortably over the 6s floor
        assert ref.meta["seconds"] >= 6
        path = storage.path_for(ref.uri)
        assert path.exists() and path.stat().st_size > 10_000


async def test_promote_fails_without_enough_speech(session_factory, storage, tmp_path):
    async with session_factory() as session:
        project = Project(name="thin-proj")
        session.add(project)
        await session.flush()
        media = MediaFile(
            project_id=project.id, display_name="x.wav", sha256="x" * 64, size_bytes=1
        )
        session.add(media)
        await session.flush()
        await segments_svc.create_revision(
            session, media, [SegmentDraft(0, 2000, "solo")], author="test"
        )
        g = GlobalSpeaker(name="solo-g", embedding_model_id="m")
        session.add(g)
        await session.flush()
        speaker = (
            await session.execute(sa.select(Speaker).where(Speaker.label == "solo"))
        ).scalar_one()
        speaker.global_speaker_id = g.id
        await session.commit()
        g_id = g.id
    async with session_factory() as session:
        with pytest.raises(ValueError, match="usable speech"):
            await speaker_hub.promote_to_voice_profile(
                session,
                storage,
                global_id=g_id,
                name="thin-voice",
                description="",
                work_dir=Path(tmp_path / "w2"),
            )
