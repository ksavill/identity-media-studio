"""Stats, search, and global-speaker export."""

import uuid
import zipfile

import httpx
import pytest
import sqlalchemy as sa

from studio.db.models import Asset, AssetKind, AuditEvent, Job, JobType, Lane, MediaFile
from studio.jobs import queue as job_queue
from studio.jobs.context import JobContext
from studio.jobs.handlers.export import handle_export_speakers
from tests.conftest import drain_jobs, make_test_app, make_wav, requires_db
from tests.test_speaker_hub import _seed

pytestmark = requires_db


@pytest.fixture
async def api(session_factory, settings):
    application = make_test_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@studio.test", "password": "test-admin-password"},
            )
            assert login.status_code == 200, login.text
            yield client, application


async def test_stats_and_search(api, session_factory, settings, tmp_path):
    client, application = api

    r = await client.post("/api/v1/projects", json={"name": "discover-p"})
    project_id = r.json()["id"]
    wav = make_wav(tmp_path / "d.wav", duration_s=6.0)
    r = await client.post(
        f"/api/v1/projects/{project_id}/media",
        files={"file": ("d.wav", wav.read_bytes(), "audio/wav")},
    )
    media_id = r.json()["id"]
    await drain_jobs(
        session_factory, application.state.storage, application.state.engines, settings
    )
    await client.post(
        f"/api/v1/media/{media_id}/process",
        json={"preset": "diarize_transcribe", "params": {"engine": "stub-diarize-transcribe"}},
    )
    await drain_jobs(
        session_factory, application.state.storage, application.state.engines, settings
    )

    stats = (await client.get(f"/api/v1/projects/{project_id}/stats")).json()
    assert stats["media_count"] == 1
    assert stats["ready_count"] == 1
    assert stats["segment_count"] == 3
    assert stats["speaker_count"] == 2
    assert 5900 <= stats["total_duration_ms"] <= 6100

    hits = (await client.get("/api/v1/search", params={"q": "stub fused"})).json()
    assert any(h["kind"] == "text" and h["media_file_id"] == media_id for h in hits)
    hits = (await client.get("/api/v1/search", params={"q": "d.wav"})).json()
    assert any(h["kind"] == "name" for h in hits)

    identity = await client.post(
        "/api/v1/identities",
        json={
            "display_name": "Alexandria Quill",
            "description": "Documentary narrator",
            "aliases": ["AQ Legend"],
        },
    )
    assert identity.status_code == 201, identity.text
    observation = await client.post(
        "/api/v1/identity-observations",
        json={
            "identity_id": identity.json()["id"],
            "project_id": project_id,
            "media_file_id": media_id,
            "modality": "audio_speaker",
            "start_ms": 1000,
            "end_ms": 2000,
            "quality_score": 0.91,
            "engine_id": "stub-identity-v1",
        },
    )
    assert observation.status_code == 201, observation.text

    ranked = await client.get(
        "/api/v1/search/v2",
        params={"q": "AQ Legnd", "project_id": project_id},
    )
    assert ranked.status_code == 200, ranked.text
    payload = ranked.json()
    assert any(
        hit["kind"] == "identity" and hit["identity_id"] == identity.json()["id"]
        for hit in payload["items"]
    )
    appearance = next(hit for hit in payload["items"] if hit["kind"] == "appearance")
    assert appearance["media_file_id"] == media_id
    assert appearance["start_ms"] == 1000
    assert appearance["duration_ms"] >= 5900
    assert appearance["model_id"] == "stub-identity-v1"
    assert appearance["confidence"] == pytest.approx(0.91)
    assert appearance["identity_scope"] == "workspace"
    assert payload["facets"]["modality"]["audio_speaker"] == 1
    assert payload["facets"]["model"]["stub-identity-v1"] == 1
    assert payload["facets"]["confidence"]["high"] == 1
    assert payload["facets"]["identity_scope"]["workspace"] >= 1

    filtered = await client.get(
        "/api/v1/search/v2",
        params={
            "q": "AQ Legnd",
            "project_id": project_id,
            "kinds": "appearance",
            "duration_min_ms": 5_000,
            "duration_max_ms": 7_000,
            "model_id": "stub-identity-v1",
            "min_confidence": 0.9,
            "identity_scope": "workspace",
        },
    )
    assert filtered.status_code == 200, filtered.text
    assert [row["entity_id"] for row in filtered.json()["items"]] == [
        observation.json()["id"]
    ]

    exported = await client.get(
        "/api/v1/search/v2/export",
        params={
            "q": "AQ Legnd",
            "project_id": project_id,
            "format": "csv",
        },
    )
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith("text/csv")
    assert exported.headers["x-result-count"] == str(len(payload["items"]))
    assert "identity_scope" in exported.text
    assert "stub-identity-v1" in exported.text

    transcript = await client.get(
        "/api/v1/search/v2",
        params={"q": "stub fused", "kinds": "transcript", "limit": 1},
    )
    assert transcript.status_code == 200, transcript.text
    assert transcript.json()["items"][0]["kind"] == "transcript"
    assert transcript.json()["items"][0]["start_ms"] is not None

    smart = await client.post(
        "/api/v1/media-collections",
        json={
            "project_id": project_id,
            "name": f"Fused transcript {uuid.uuid4().hex}",
            "kind": "smart",
            "query": {"q": "stub fused", "media_kind": "audio", "status": "ready"},
        },
    )
    assert smart.status_code == 201, smart.text
    assert smart.json()["item_count"] == 1
    smart_items = await client.get(f"/api/v1/media-collections/{smart.json()['id']}/items")
    assert smart_items.status_code == 200, smart_items.text
    assert [item["id"] for item in smart_items.json()] == [media_id]


async def test_searches_allowlisted_enrichment_captions_and_provenance(
    api,
    session_factory,
    tmp_path,
):
    client, _application = api
    project = await client.post(
        "/api/v1/projects",
        json={"name": "Searchable evidence project"},
    )
    assert project.status_code == 201, project.text
    project_id = project.json()["id"]
    wav = make_wav(tmp_path / "evidence.wav", duration_s=1.0)
    uploaded = await client.post(
        f"/api/v1/projects/{project_id}/media",
        files={"file": ("evidence.wav", wav.read_bytes(), "audio/wav")},
    )
    assert uploaded.status_code == 201, uploaded.text
    media_id = uploaded.json()["id"]

    async with session_factory() as session:
        media = await session.get(MediaFile, uuid.UUID(media_id))
        assert media is not None
        media.source_metadata = {
            "enrichment": {
                "ocr_text": "Archive placard number seven",
                "objects": [{"label": "red bicycle"}],
            },
            "private_note": "private-marker@example.test",
        }
        asset = await session.scalar(
            sa.select(Asset)
            .where(Asset.media_file_id == media.id)
            .order_by(Asset.created_at, Asset.id)
        )
        assert asset is not None
        asset.engine_id = "evidence-indexer"
        asset.engine_version = "2.4"
        asset.meta = {"pipeline": "verified archive"}
        await session.commit()

    edit_project = await client.post(
        "/api/v1/edit-projects",
        json={
            "project_id": project_id,
            "name": "Evidence cut",
            "sequence_name": "Main",
            "frame_rate_num": 25,
            "frame_rate_den": 1,
        },
    )
    assert edit_project.status_code == 201, edit_project.text
    edit_detail = edit_project.json()
    edit_project_id = edit_detail["edit_project"]["id"]
    sequence_id = edit_detail["sequences"][0]["id"]
    snapshot = edit_detail["current_revisions"][sequence_id]["snapshot"]
    caption_id = str(uuid.uuid4())
    snapshot["captions"] = [
        {
            "id": caption_id,
            "start_frame": 25,
            "end_frame": 75,
            "text": "Riverside finish line interview",
            "language": "en",
            "position": "bottom",
        }
    ]
    revision = await client.post(
        f"/api/v1/edit-sequences/{sequence_id}/revisions",
        json={
            "expected_revision": 1,
            "snapshot": snapshot,
            "note": "Searchable caption fixture",
        },
    )
    assert revision.status_code == 201, revision.text

    metadata = await client.get(
        "/api/v1/search/v2",
        params={"q": "Archive placard", "kinds": "metadata", "interaction": "true"},
    )
    assert metadata.status_code == 200, metadata.text
    metadata_hit = metadata.json()["items"][0]
    assert metadata_hit["kind"] == "metadata"
    assert metadata_hit["metadata_type"] == "ocr"
    assert metadata_hit["media_file_id"] == media_id
    assert metadata_hit["feedback_token"]

    private = await client.get(
        "/api/v1/search/v2",
        params={"q": "private-marker", "kinds": "metadata"},
    )
    assert private.status_code == 200, private.text
    assert private.json()["items"] == []

    caption = await client.get(
        "/api/v1/search/v2",
        params={"q": "finish line", "kinds": "caption", "project_id": project_id},
    )
    assert caption.status_code == 200, caption.text
    caption_hit = caption.json()["items"][0]
    assert caption_hit["entity_id"] == caption_id
    assert caption_hit["edit_project_id"] == edit_project_id
    assert caption_hit["sequence_id"] == sequence_id
    assert caption_hit["start_ms"] == 1000

    provenance = await client.get(
        "/api/v1/search/v2",
        params={"q": "evidence-indexer", "kinds": "provenance"},
    )
    assert provenance.status_code == 200, provenance.text
    provenance_hit = provenance.json()["items"][0]
    assert provenance_hit["media_file_id"] == media_id
    assert provenance_hit["model_id"] == "evidence-indexer"
    assert provenance_hit["engine_version"] == "2.4"
    assert "verified archive" not in provenance_hit["snippet"]

    exported = await client.get(
        "/api/v1/search/v2/export",
        params={"q": "Archive placard", "kinds": "metadata", "format": "csv"},
    )
    assert exported.status_code == 200, exported.text
    assert "metadata_type" in exported.text
    assert "ocr" in exported.text

    member = await client.post(
        "/api/v1/auth/users",
        json={
            "email": "evidence-search-member@example.com",
            "password": "temporary-password",
            "role": "member",
            "must_change_password": True,
        },
    )
    assert member.status_code == 201, member.text
    assert (await client.post("/api/v1/auth/logout")).status_code == 204
    login = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "evidence-search-member@example.com",
            "password": "temporary-password",
        },
    )
    assert login.status_code == 200, login.text
    changed = await client.post(
        "/api/v1/auth/change-password",
        json={
            "current_password": "temporary-password",
            "new_password": "member-evidence-search-password",
        },
    )
    assert changed.status_code == 200, changed.text
    hidden = await client.get(
        "/api/v1/search/v2",
        params={"q": "evidence-indexer", "kinds": "provenance"},
    )
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["items"] == []


async def test_evaluated_semantic_index_hybrid_ranking_and_stale_source_exclusion(
    api,
    session_factory,
    settings,
    tmp_path,
):
    client, application = api
    project = await client.post(
        "/api/v1/projects",
        json={"name": "Semantic retrieval project"},
    )
    assert project.status_code == 201, project.text
    project_id = project.json()["id"]
    wav = make_wav(tmp_path / "semantic-evidence.wav", duration_s=1.0)
    uploaded = await client.post(
        f"/api/v1/projects/{project_id}/media",
        files={
            "file": (
                "semantic-evidence.wav",
                wav.read_bytes(),
                "audio/wav",
            )
        },
    )
    assert uploaded.status_code == 201, uploaded.text
    media_id = uploaded.json()["id"]
    # Process the upload's ingest job so the later semantic-index drain runs only the
    # semantic job.
    await drain_jobs(
        session_factory,
        application.state.storage,
        application.state.engines,
        settings,
    )
    async with session_factory() as session:
        media = await session.get(MediaFile, uuid.UUID(media_id))
        assert media is not None
        media.source_metadata = {
            "enrichment": {
                "description": "A crimson automobile beside the river",
            }
        }
        await session.commit()

    queued = await client.post(
        "/api/v1/search/v2/semantic-index",
        json={
            "project_id": project_id,
            "engine": "stub-semantic-embedding",
            "max_documents": 100,
            "external_processing_allowed": False,
        },
    )
    assert queued.status_code == 201, queued.text
    assert queued.json()["type"] == "index_semantic_search"
    assert (
        await drain_jobs(
            session_factory,
            application.state.storage,
            application.state.engines,
            settings,
        )
        == 1
    )

    status = await client.get(
        "/api/v1/search/v2/semantic-index",
        params={"project_id": project_id},
    )
    assert status.status_code == 200, status.text
    assert status.json()["document_count"] >= 2
    assert status.json()["indexes"][0]["provider_key"] == "stub-semantic-embedding"
    assert status.json()["indexes"][0]["embedding_count"] >= 2

    strict = await client.get(
        "/api/v1/search/v2",
        params={
            "q": "red car by water",
            "project_id": project_id,
            "kinds": "metadata",
            "ranking": "semantic",
            "minimum_semantic_similarity": 0.8,
        },
    )
    assert strict.status_code == 200, strict.text
    strict_payload = strict.json()
    assert strict_payload["ranking"]["applied"] == "semantic"
    assert (
        strict_payload["ranking"]["semantic"]["provider_key"]
        == "stub-semantic-embedding"
    )
    assert strict_payload["items"][0]["media_file_id"] == media_id
    assert strict_payload["items"][0]["semantic_type"] == "metadata_description"
    assert strict_payload["items"][0]["semantic_similarity"] >= 0.8

    hybrid = await client.get(
        "/api/v1/search/v2",
        params={
            "q": "red car by water",
            "project_id": project_id,
            "ranking": "hybrid",
            "minimum_semantic_similarity": 0.8,
        },
    )
    assert hybrid.status_code == 200, hybrid.text
    assert hybrid.json()["ranking"]["applied"] == "hybrid"
    semantic_hit = next(
        item
        for item in hybrid.json()["items"]
        if item.get("media_file_id") == media_id
        and item.get("semantic_type") == "metadata_description"
    )
    assert semantic_hit["ranking_signals"]["semantic_rank"] is not None

    async with session_factory() as session:
        media = await session.get(MediaFile, uuid.UUID(media_id))
        assert media is not None
        media.source_metadata = {
            "enrichment": {
                "description": "A quiet mountain portrait under a clear sky",
            }
        }
        await session.commit()
    stale = await client.get(
        "/api/v1/search/v2",
        params={
            "q": "red car by water",
            "project_id": project_id,
            "kinds": "metadata",
            "ranking": "semantic",
            "minimum_semantic_similarity": 0.8,
        },
    )
    assert stale.status_code == 200, stale.text
    assert stale.json()["items"] == []
    assert stale.json()["ranking"]["semantic"]["status"] == "index_empty"


async def test_search_identity_disclosure_is_scope_and_caller_aware(api, session_factory):
    client, _application = api
    project = await client.post("/api/v1/projects", json={"name": "Scoped discovery"})
    project_id = project.json()["id"]
    restricted = await client.post(
        "/api/v1/identities",
        json={
            "display_name": "Restricted Search Person",
            "scope": "restricted",
        },
    )
    assert restricted.status_code == 201, restricted.text
    project_identity = await client.post(
        "/api/v1/identities",
        json={
            "display_name": "Scoped Project Person",
            "scope": "project",
        },
    )
    assert project_identity.status_code == 201, project_identity.text
    observation = await client.post(
        "/api/v1/identity-observations",
        json={
            "identity_id": project_identity.json()["id"],
            "project_id": project_id,
            "modality": "manual",
        },
    )
    assert observation.status_code == 201, observation.text

    admin_result = await client.get(
        "/api/v1/search/v2",
        params={"q": "Restricted Search", "kinds": "identity"},
    )
    assert admin_result.status_code == 200, admin_result.text
    assert [row["identity_id"] for row in admin_result.json()["items"]] == [
        restricted.json()["id"]
    ]

    member = await client.post(
        "/api/v1/auth/users",
        json={
            "email": "search-member@example.com",
            "password": "temporary-password",
            "role": "member",
            "must_change_password": True,
        },
    )
    assert member.status_code == 201, member.text
    assert (await client.post("/api/v1/auth/logout")).status_code == 204
    login = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "search-member@example.com",
            "password": "temporary-password",
        },
    )
    assert login.status_code == 200, login.text
    changed = await client.post(
        "/api/v1/auth/change-password",
        json={
            "current_password": "temporary-password",
            "new_password": "member-search-password",
        },
    )
    assert changed.status_code == 200, changed.text

    hidden = await client.get(
        "/api/v1/search/v2",
        params={"q": "Restricted Search", "kinds": "identity"},
    )
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["items"] == []
    enumerated = await client.get(
        "/api/v1/search/v2",
        params={
            "q": "Restricted Search",
            "identity_id": restricted.json()["id"],
        },
    )
    assert enumerated.status_code == 404

    project_hidden = await client.get(
        "/api/v1/search/v2",
        params={"q": "Scoped Project Person", "kinds": "identity"},
    )
    assert project_hidden.status_code == 200, project_hidden.text
    assert project_hidden.json()["items"] == []
    project_visible = await client.get(
        "/api/v1/search/v2",
        params={
            "q": "Scoped Project Person",
            "project_id": project_id,
            "kinds": "identity",
        },
    )
    assert project_visible.status_code == 200, project_visible.text
    assert [row["identity_id"] for row in project_visible.json()["items"]] == [
        project_identity.json()["id"]
    ]

    exported = await client.get(
        "/api/v1/search/v2/export",
        params={
            "q": "Restricted Search",
            "kinds": "identity",
            "format": "json",
        },
    )
    assert exported.status_code == 200, exported.text
    assert exported.json()["items"] == []
    assert exported.headers["x-result-count"] == "0"
    async with session_factory() as session:
        audit = await session.scalar(
            sa.select(AuditEvent)
            .where(AuditEvent.action == "search_results_exported")
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
        )
        assert audit.actor == "search-member@example.com"
        assert audit.details["result_count"] == 0


async def test_search_feedback_is_signed_private_and_aggregated(api, session_factory):
    client, _application = api
    project = await client.post(
        "/api/v1/projects",
        json={"name": "Feedback Search Fixture"},
    )
    assert project.status_code == 201, project.text
    result = await client.get(
        "/api/v1/search/v2",
        params={"q": "Feedback Search", "interaction": "true"},
    )
    assert result.status_code == 200, result.text
    payload = result.json()
    hit = next(item for item in payload["items"] if item["kind"] == "project")
    assert payload["interaction_id"]
    assert hit["feedback_token"]

    opened = await client.post(
        "/api/v1/search/v2/feedback",
        json={"token": hit["feedback_token"], "action": "opened"},
    )
    assert opened.status_code == 200, opened.text
    assert opened.json() == {"recorded": True, "opened": True, "judgment": None}
    useful = await client.post(
        "/api/v1/search/v2/feedback",
        json={"token": hit["feedback_token"], "action": "useful"},
    )
    assert useful.status_code == 200, useful.text
    assert useful.json() == {
        "recorded": True,
        "opened": True,
        "judgment": "useful",
    }
    tampered = await client.post(
        "/api/v1/search/v2/feedback",
        json={"token": f"{hit['feedback_token']}x", "action": "not_useful"},
    )
    assert tampered.status_code == 422

    quality = await client.get("/api/v1/search/v2/quality", params={"days": 7})
    assert quality.status_code == 200, quality.text
    summary = quality.json()
    assert summary["query_pages"] >= 1
    assert summary["result_impressions"] >= 1
    assert summary["opened_results"] >= 1
    assert summary["useful_results"] >= 1
    assert summary["mean_reciprocal_open_rank"] is not None
    assert summary["by_kind"]["project"]["useful"] >= 1

    from studio.db.models import SearchQueryEvent, SearchResultFeedback

    async with session_factory() as session:
        event = await session.scalar(
            sa.select(SearchQueryEvent).where(
                SearchQueryEvent.id == uuid.UUID(payload["interaction_id"])
            )
        )
        assert event is not None
        assert len(event.query_digest) == 64
        assert event.query_digest != payload["query_hash"]
        feedback = await session.scalar(
            sa.select(SearchResultFeedback).where(
                SearchResultFeedback.query_event_id == event.id
            )
        )
        assert feedback.opened_at is not None
        assert feedback.judgment == "useful"
        assert feedback.result_entity_id == hit["entity_id"]


async def test_global_speaker_export(session_factory, storage, registry, settings, tmp_path):
    _, _, _, g_alice, _ = await _seed(session_factory, storage, tmp_path)
    async with session_factory() as session:
        job = await job_queue.enqueue(
            session,
            type=JobType.EXPORT_SPEAKERS,
            payload={"global_speaker_id": str(g_alice)},
        )
        await session.commit()
        job_id = job.id

    async with session_factory() as session:
        job = await session.get(Job, job_id)
        ctx = JobContext(
            job=job,
            session_factory=session_factory,
            storage=storage,
            engines=registry,
            settings=settings,
            work_dir=tmp_path / "w",
        )
        (tmp_path / "w").mkdir(exist_ok=True)
    await handle_export_speakers(ctx)

    async with session_factory() as session:
        from studio.db.models import Asset

        asset = (
            await session.execute(
                sa.select(Asset).where(Asset.kind == AssetKind.EXPORT_BUNDLE).limit(1)
            )
        ).scalar_one()
        # alice: 2 files × 7s = 14s of speech in the bundle
        assert asset.meta["seconds"] == 14.0
        assert len(asset.meta["sources"]) == 2
        with zipfile.ZipFile(storage.path_for(asset.uri)) as zf:
            names = zf.namelist()
            assert "manifest.json" in names
            assert any(n.endswith(".wav") for n in names)


async def test_attention_counts_only_unresolved_failures(api, session_factory):
    client, _application = api
    project = await client.post("/api/v1/projects", json={"name": "failure-count-project"})
    project_id = uuid.UUID(project.json()["id"])

    failed_ids = []
    async with session_factory() as session:
        for _ in range(2):
            job = await job_queue.enqueue(
                session,
                type=JobType.MATCH_SPEAKERS,
                project_id=project_id,
                payload={"project_id": str(project_id)},
                max_attempts=1,
            )
            failed_ids.append(job.id)
        await session.commit()
    for job_id in failed_ids:
        async with session_factory() as session:
            await job_queue.claim_next(session, Lane.CPU, "w")
        async with session_factory() as session:
            await job_queue.fail(session, job_id, "matching failed")
    async with session_factory() as session:
        await job_queue.dismiss_failure(session, failed_ids[0])

    overview = await client.get("/api/v1/workspace/overview")
    assert overview.json()["attention"]["failed_jobs"] == 1
    stats = await client.get(f"/api/v1/projects/{project_id}/stats")
    assert stats.json()["failed_jobs"] == 1
