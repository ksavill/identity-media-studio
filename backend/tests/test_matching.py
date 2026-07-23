"""Global speaker matching: same voice across files resolves to one global speaker;
revision edits mark embeddings stale; re-match touches only stale files."""

import sqlalchemy as sa

from studio.db.models import GlobalSpeaker, MediaFile, Project, Speaker, SpeakerEmbedding
from studio.engines.base import SegmentDraft
from studio.services import matching, speaker_hub
from studio.services import segments as segments_svc
from tests.conftest import make_wav, requires_db
from tests.stub_engines import StubDiarization, StubEmbedding

pytestmark = requires_db


async def _seed_media(
    session_factory,
    tmp_path,
    name: str,
    freq: float,
    amplitudes: tuple[float, ...] = (0.1, 0.4),
):
    """Project media with a stub-diarized revision; returns (media_id, wav_path)."""
    wav = make_wav(
        tmp_path / f"{name}.wav", duration_s=6.0, freq=freq, amplitudes=amplitudes
    )
    drafts = StubDiarization().diarize(wav, {}, {})
    async with session_factory() as session:
        project = (
            await session.execute(sa.select(Project).where(Project.name == "match-proj"))
        ).scalar_one_or_none()
        if project is None:
            project = Project(name="match-proj")
            session.add(project)
            await session.flush()
        media = MediaFile(
            project_id=project.id, display_name=f"{name}.wav", sha256=name.ljust(64, "0"), size_bytes=1
        )
        session.add(media)
        await session.flush()
        await segments_svc.create_revision(session, media, drafts, author="test")
        await session.commit()
        return project.id, media.id, wav


async def test_cross_file_matching_and_staleness(session_factory, tmp_path, settings):
    engine = StubEmbedding()
    project_id, media1, wav1 = await _seed_media(session_factory, tmp_path, "one", freq=220.0)
    _, media2, wav2 = await _seed_media(session_factory, tmp_path, "two", freq=330.0)

    async with session_factory() as session:
        summary = await matching.run_matching(
            session, project_id, engine, {}, {media1: wav1, media2: wav2}, {}
        )
        await session.commit()
    # 2 files × 2 stub speakers = 4 embeddings; quiet↔quiet and loud↔loud cluster → 2 globals.
    assert summary["embedded"] == 4
    assert summary["new_global_speakers"] == 2

    async with session_factory() as session:
        globals_ = (await session.execute(sa.select(GlobalSpeaker))).scalars().all()
        speakers = (await session.execute(sa.select(Speaker))).scalars().all()
        embeddings = (await session.execute(sa.select(SpeakerEmbedding))).scalars().all()
        assert len(globals_) == 2
        # Diarizer labels are file-scoped: each file has its own local rows, then
        # matching links the same voices through their global identities.
        assert len(speakers) == 4
        assert all(s.global_speaker_id is not None for s in speakers)
        assert len({s.global_speaker_id for s in speakers}) == 2
        # Embedding-level grouping: each global holds the same speaker identity from BOTH files.
        assert len(embeddings) == 4
        by_global: dict = {}
        for e in embeddings:
            by_global.setdefault(e.global_speaker_id, []).append(e)
        assert len(by_global) == 2
        for rows in by_global.values():
            assert len({r.speaker_id for r in rows}) == 2
            assert {r.media_file_id for r in rows} == {media1, media2}

        for speaker in speakers:
            assert speaker.media_file_id in {media1, media2}
            assert {
                row.global_speaker_id
                for row in embeddings
                if row.speaker_id == speaker.id
            } == {speaker.global_speaker_id}

    # Second run: nothing stale, nothing embedded.
    async with session_factory() as session:
        summary2 = await matching.run_matching(
            session, project_id, engine, {}, {media1: wav1, media2: wav2}, {}
        )
        await session.commit()
    assert summary2 == {"embedded": 0, "matched": 0, "new_global_speakers": 0}

    # Editing media1 marks its embeddings stale → only media1 re-embeds, matches existing.
    drafts = StubDiarization().diarize(wav1, {}, {})
    async with session_factory() as session:
        media = await session.get(MediaFile, media1)
        await segments_svc.create_revision(session, media, drafts, author="human", note="edit")
        await session.commit()
    async with session_factory() as session:
        stale = (
            await session.execute(
                sa.select(sa.func.count())
                .select_from(SpeakerEmbedding)
                .where(SpeakerEmbedding.stale.is_(True))
            )
        ).scalar_one()
        assert stale == 2

    async with session_factory() as session:
        summary3 = await matching.run_matching(
            session, project_id, engine, {}, {media1: wav1, media2: wav2}, {}
        )
        await session.commit()
    assert summary3["embedded"] == 2
    assert summary3["matched"] == 2
    assert summary3["new_global_speakers"] == 0


async def test_matching_clamps_segments_to_proxy_frame_bounds(session_factory, tmp_path):
    wav = make_wav(tmp_path / "edge.wav", duration_s=1.0, freq=220.0)
    async with session_factory() as session:
        project = Project(name="edge-match-proj")
        session.add(project)
        await session.flush()
        media = MediaFile(
            project_id=project.id,
            display_name="edge.wav",
            sha256="edge".ljust(64, "0"),
            size_bytes=1,
        )
        session.add(media)
        await session.flush()
        await segments_svc.create_revision(
            session,
            media,
            [SegmentDraft(500, 1100, "edge-speaker")],
            author="test",
        )
        await session.commit()
        project_id = project.id
        media_id = media.id

    class RecordingEmbedding(StubEmbedding):
        id = "recording-embedding"

        def __init__(self):
            self.spans: list[tuple[int, int]] = []

        def embed_spans(self, wav, spans_ms, params, secrets):
            self.spans.extend(spans_ms)
            return super().embed_spans(wav, spans_ms, params, secrets)

    engine = RecordingEmbedding()
    async with session_factory() as session:
        summary = await matching.run_matching(
            session, project_id, engine, {}, {media_id: wav}, {}
        )
        await session.commit()

    assert summary["embedded"] == 1
    assert engine.spans == [(500, 1000)]
    async with session_factory() as session:
        embedding = (await session.execute(sa.select(SpeakerEmbedding))).scalar_one()
        assert embedding.speech_seconds == 0.5


async def test_file_local_labels_cannot_orphan_global_speakers(session_factory, tmp_path):
    """SPEAKER_00 can represent different people in different media files."""
    engine = StubEmbedding()
    project_id, media1, wav1 = await _seed_media(
        session_factory, tmp_path, "normal-labels", 220.0, (0.1, 0.4)
    )
    _, media2, wav2 = await _seed_media(
        session_factory, tmp_path, "swapped-labels", 330.0, (0.4, 0.1)
    )

    async with session_factory() as session:
        summary = await matching.run_matching(
            session, project_id, engine, {}, {media1: wav1, media2: wav2}, {}
        )
        await session.commit()
        assert summary["new_global_speakers"] == 2

    async with session_factory() as session:
        speakers = (await session.execute(sa.select(Speaker))).scalars().all()
        assert len(speakers) == 4
        by_media_label = {
            (speaker.media_file_id, speaker.label): speaker.global_speaker_id
            for speaker in speakers
        }
        assert by_media_label[(media1, "SPEAKER_00")] != by_media_label[(media2, "SPEAKER_00")]
        assert by_media_label[(media1, "SPEAKER_01")] != by_media_label[(media2, "SPEAKER_01")]

        registry = await speaker_hub.registry_summary(session)
        assert len(registry) == 2
        assert all(row["file_count"] == 2 for row in registry)
        assert all(row["project_count"] == 1 for row in registry)
        assert all(row["speech_ms"] > 0 for row in registry)
