import uuid
from datetime import UTC, datetime

import httpx
import pytest
import sqlalchemy as sa

from studio.db.models import (
    AuditEvent,
    FaceNameSuggestion,
    FaceNameSuggestionStatus,
    Identity,
    IdentityExternalId,
    IdentityMatchAssertion,
    IdentityObservation,
    IdentityObservationEmbedding,
    IdentityPin,
    IdentityReference,
    Job,
    JobStatus,
    JobType,
    Lane,
    MediaFile,
    MediaKind,
    ModelProvider,
    ObservationModality,
    ObservationStatus,
    Project,
    RouteDecision,
    VideoIdentityCorrection,
)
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


async def test_identity_observation_assertion_and_reference_api(session_factory):
    application, lifespan, client = await _logged_in_client()
    try:
        first = await client.post(
            "/api/v1/identities",
            json={
                "display_name": "Alice Example",
                "description": "Primary subject",
                "scope": "restricted",
                "tags": ["talent", "talent"],
                "aliases": ["Alice E."],
            },
        )
        assert first.status_code == 201, first.text
        first_body = first.json()
        first_id = first_body["id"]
        assert first_body["tags"] == ["talent"]
        assert [row["value"] for row in first_body["aliases"]] == [
            "Alice Example",
            "Alice E.",
        ]

        second = await client.post(
            "/api/v1/identities",
            json={"display_name": "Bob Example"},
        )
        assert second.status_code == 201, second.text
        second_id = second.json()["id"]

        observation = await client.post(
            "/api/v1/identity-observations",
            json={
                "modality": "photo_face",
                "region": {"x": 0.1, "y": 0.2, "width": 0.3, "height": 0.4},
                "quality_score": 0.91,
                "engine_id": "test-face-detector",
            },
        )
        assert observation.status_code == 201, observation.text
        observation_id = observation.json()["id"]
        assert observation.json()["identity_id"] is None

        confirmed = await client.post(
            f"/api/v1/identity-observations/{observation_id}/assertions",
            json={
                "candidate_identity_id": first_id,
                "decision": "confirmed",
                "confidence": 0.98,
                "threshold": 0.9,
                "model_id": "test-face-embedding",
                "reason": "Reviewer compared the confirmed references",
            },
        )
        assert confirmed.status_code == 201, confirmed.text
        assert confirmed.json()["source"] == "human"
        assert confirmed.json()["actor"] == "admin@studio.test"

        reference = await client.post(
            f"/api/v1/identities/{first_id}/references",
            json={"observation_id": observation_id, "quality_score": 0.91},
        )
        assert reference.status_code == 201, reference.text
        assert reference.json()["modality"] == "photo_face"

        not_same = await client.post(
            f"/api/v1/identities/{first_id}/not-same",
            json={
                "other_identity_id": second_id,
                "reason": "Confirmed as different people",
            },
        )
        assert not_same.status_code == 201, not_same.text
        assert not_same.json()["decision"] == "not_same"

        page = await client.get("/api/v1/identities", params={"limit": 1})
        assert page.status_code == 200, page.text
        assert len(page.json()["items"]) == 1
        assert page.json()["next_cursor"] is not None
        next_page = await client.get(
            "/api/v1/identities",
            params={"limit": 1, "cursor": page.json()["next_cursor"]},
        )
        assert next_page.status_code == 200, next_page.text
        assert len(next_page.json()["items"]) == 1

        detail = await client.get(f"/api/v1/identities/{first_id}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["observation_count"] == 1
        assert detail.json()["reference_count"] == 1

        async with session_factory() as session:
            assert (await session.execute(sa.select(sa.func.count(Identity.id)))).scalar_one() == 2
            assert (
                await session.execute(sa.select(sa.func.count(IdentityObservation.id)))
            ).scalar_one() == 1
            assert (
                await session.execute(sa.select(sa.func.count(IdentityReference.id)))
            ).scalar_one() == 1
            assert (
                await session.execute(sa.select(sa.func.count(IdentityMatchAssertion.id)))
            ).scalar_one() == 2
            actions = set(
                (
                    await session.execute(
                        sa.select(AuditEvent.action).where(
                            AuditEvent.entity_type.in_(["identity", "identity_observation"])
                        )
                    )
                ).scalars()
            )
            assert {
                "identity_created",
                "identity_observation_created",
                "identity_match_asserted",
                "identity_reference_confirmed",
                "identities_marked_not_same",
            } <= actions
    finally:
        await client.aclose()
        await lifespan.__aexit__(None, None, None)
        del application


async def test_identity_constraints_reject_invalid_operations(session_factory):
    application, lifespan, client = await _logged_in_client()
    try:
        identity = await client.post("/api/v1/identities", json={"display_name": "Constraint Test"})
        assert identity.status_code == 201
        identity_id = identity.json()["id"]

        invalid_span = await client.post(
            "/api/v1/identity-observations",
            json={"modality": "video_face_track", "start_ms": 200, "end_ms": 100},
        )
        assert invalid_span.status_code == 400

        self_negative = await client.post(
            f"/api/v1/identities/{identity_id}/not-same",
            json={"other_identity_id": identity_id},
        )
        assert self_negative.status_code == 400

        unknown_reference = await client.post(
            f"/api/v1/identities/{identity_id}/references",
            json={"observation_id": "00000000-0000-0000-0000-000000000001"},
        )
        assert unknown_reference.status_code == 404
    finally:
        await client.aclose()
        await lifespan.__aexit__(None, None, None)
        del application


async def test_identity_pins_are_principal_scoped_idempotent_and_audited(
    session_factory,
):
    application, lifespan, client = await _logged_in_client()
    try:
        created = await client.post(
            "/api/v1/identities",
            json={"display_name": "Pinned presenter"},
        )
        assert created.status_code == 201, created.text
        identity_id = created.json()["id"]

        first = await client.put(f"/api/v1/identities/{identity_id}/pin", json={})
        second = await client.put(f"/api/v1/identities/{identity_id}/pin", json={})
        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text
        assert first.json()["id"] == second.json()["id"]
        assert first.json()["principal"] == "admin@studio.test"

        listed = await client.get("/api/v1/identity-pins")
        assert listed.status_code == 200, listed.text
        assert [row["identity_id"] for row in listed.json()] == [identity_id]

        removed = await client.delete(f"/api/v1/identities/{identity_id}/pin")
        repeated = await client.delete(f"/api/v1/identities/{identity_id}/pin")
        assert removed.status_code == 204
        assert repeated.status_code == 204
        assert (await client.get("/api/v1/identity-pins")).json() == []

        async with session_factory() as session:
            assert (
                await session.scalar(sa.select(sa.func.count(IdentityPin.id)))
            ) == 0
            actions = list(
                (
                    await session.execute(
                        sa.select(AuditEvent.action)
                        .where(
                            AuditEvent.entity_type == "identity",
                            AuditEvent.entity_id == identity_id,
                            AuditEvent.action.in_(
                                ["identity_pinned", "identity_unpinned"]
                            ),
                        )
                        .order_by(AuditEvent.created_at, AuditEvent.id)
                    )
                ).scalars()
            )
            assert actions == ["identity_pinned", "identity_unpinned"]
    finally:
        await client.aclose()
        await lifespan.__aexit__(None, None, None)
        del application


async def test_namespaced_external_identity_ids_resolve_verify_merge_reverse_and_remove(
    session_factory,
):
    application, lifespan, client = await _logged_in_client()
    try:
        source = await client.post(
            "/api/v1/identities",
            json={"display_name": "External Source"},
        )
        target = await client.post(
            "/api/v1/identities",
            json={"display_name": "External Target"},
        )
        assert source.status_code == 201 and target.status_code == 201
        source_id = source.json()["id"]
        target_id = target.json()["id"]

        created = await client.post(
            f"/api/v1/identities/{source_id}/external-ids",
            json={
                "system": "casting",
                "namespace": "north-america",
                "value": "TALENT-0042",
                "url": "https://casting.example.test/talent/TALENT-0042",
                "metadata_json": {"agency": "Example"},
                "verified": True,
            },
        )
        assert created.status_code == 201, created.text
        external_id = created.json()["id"]
        assert created.json()["verified_by"] == "admin@studio.test"
        assert created.json()["normalized_value"] == "TALENT-0042"

        detail = await client.get(f"/api/v1/identities/{source_id}")
        assert [row["id"] for row in detail.json()["external_ids"]] == [external_id]
        resolved = await client.get(
            "/api/v1/identity-external-ids/resolve",
            params={
                "system": "casting",
                "namespace": "north-america",
                "value": "TALENT-0042",
            },
        )
        assert resolved.status_code == 200, resolved.text
        assert resolved.json()["id"] == source_id
        searched = await client.get(
            "/api/v1/search/v2",
            params={"q": "TALENT-0042", "kinds": "identity"},
        )
        assert searched.status_code == 200, searched.text
        assert [row["identity_id"] for row in searched.json()["items"]] == [source_id]
        catalog_page = await client.get(
            "/api/v1/identities/page",
            params={"q": "TALENT-0042"},
        )
        assert catalog_page.status_code == 200, catalog_page.text
        assert [row["id"] for row in catalog_page.json()["items"]] == [source_id]

        duplicate = await client.post(
            f"/api/v1/identities/{target_id}/external-ids",
            json={
                "system": "casting",
                "namespace": "north-america",
                "value": "TALENT-0042",
            },
        )
        assert duplicate.status_code == 409

        patched = await client.patch(
            f"/api/v1/identities/{source_id}/external-ids/{external_id}",
            json={
                "metadata_json": {"agency": "Example", "territory": "US"},
                "url": "https://casting.example.test/people/TALENT-0042",
            },
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["metadata_json"]["territory"] == "US"

        unverified = await client.post(
            f"/api/v1/identities/{source_id}/external-ids/{external_id}/verify",
            json={"verified": False, "reason": "Source record is being reconciled"},
        )
        assert unverified.status_code == 200, unverified.text
        assert unverified.json()["verified_at"] is None

        merged = await client.post(
            f"/api/v1/identities/{target_id}/merge",
            json={"absorb_identity_id": source_id},
        )
        assert merged.status_code == 201, merged.text
        operation_id = merged.json()["operation"]["id"]
        resolved = await client.get(
            "/api/v1/identity-external-ids/resolve",
            params={
                "system": "casting",
                "namespace": "north-america",
                "value": "TALENT-0042",
            },
        )
        assert resolved.status_code == 200
        assert resolved.json()["id"] == target_id

        reversed_merge = await client.post(f"/api/v1/identity-operations/{operation_id}/reverse")
        assert reversed_merge.status_code == 200, reversed_merge.text
        resolved = await client.get(
            "/api/v1/identity-external-ids/resolve",
            params={
                "system": "casting",
                "namespace": "north-america",
                "value": "TALENT-0042",
            },
        )
        assert resolved.status_code == 200
        assert resolved.json()["id"] == source_id

        missing_confirmation = await client.post(
            f"/api/v1/identities/{source_id}/external-ids/{external_id}/remove",
            json={"reason": "Casting record was retired"},
        )
        assert missing_confirmation.status_code == 422
        removed = await client.post(
            f"/api/v1/identities/{source_id}/external-ids/{external_id}/remove",
            json={
                "confirmation": "remove-external-identity-id",
                "reason": "Casting record was retired",
            },
        )
        assert removed.status_code == 204, removed.text
        assert (
            await client.get(
                "/api/v1/identity-external-ids/resolve",
                params={
                    "system": "casting",
                    "namespace": "north-america",
                    "value": "TALENT-0042",
                },
            )
        ).status_code == 404

        async with session_factory() as session:
            assert (
                await session.execute(sa.select(sa.func.count(IdentityExternalId.id)))
            ).scalar_one() == 0
            actions = set(
                (
                    await session.execute(
                        sa.select(AuditEvent.action).where(
                            AuditEvent.entity_type == "identity_external_id"
                        )
                    )
                ).scalars()
            )
            assert {
                "identity_external_id_added",
                "identity_external_id_updated",
                "identity_external_id_verification_removed",
                "identity_external_id_removed",
            } <= actions
    finally:
        await client.aclose()
        await lifespan.__aexit__(None, None, None)
        del application


async def test_identity_embeddings_candidates_negative_evidence_and_reference_lifecycle(
    session_factory,
):
    application, lifespan, client = await _logged_in_client()
    try:

        async def create_identity(name: str) -> str:
            response = await client.post("/api/v1/identities", json={"display_name": name})
            assert response.status_code == 201, response.text
            return response.json()["id"]

        async def create_reference_observation(
            identity_id: str, vector: list[float]
        ) -> tuple[str, str]:
            observation = await client.post(
                "/api/v1/identity-observations",
                json={
                    "identity_id": identity_id,
                    "modality": "photo_face",
                    "quality_score": 0.95,
                },
            )
            assert observation.status_code == 201, observation.text
            observation_id = observation.json()["id"]
            embedding = await client.post(
                f"/api/v1/identity-observations/{observation_id}/embeddings",
                json={
                    "model_id": "face-test",
                    "model_version": "1",
                    "vector": vector,
                },
            )
            assert embedding.status_code == 201, embedding.text
            assert embedding.json()["dimension"] == len(vector)
            reference = await client.post(
                f"/api/v1/identities/{identity_id}/references",
                json={"observation_id": observation_id, "quality_score": 0.95},
            )
            assert reference.status_code == 201, reference.text
            return observation_id, reference.json()["id"]

        first_id = await create_identity("Candidate One")
        second_id = await create_identity("Candidate Two")
        first_observation_id, _ = await create_reference_observation(first_id, [1.0, 0.0, 0.0])
        second_observation_id, _ = await create_reference_observation(second_id, [0.99, 0.1, 0.0])

        duplicates = await client.get(f"/api/v1/identities/{second_id}/duplicates")
        assert duplicates.status_code == 200, duplicates.text
        assert [row["identity_id"] for row in duplicates.json()] == [first_id]
        assert duplicates.json()[0]["confidence"] > 0.99
        assert duplicates.json()[0]["subject_observation_id"] == second_observation_id
        assert duplicates.json()[0]["reference_observation_id"] == first_observation_id
        assert duplicates.json()[0]["reference_quality_score"] == 0.95

        negative = await client.post(
            f"/api/v1/identities/{second_id}/not-same",
            json={"other_identity_id": first_id, "reason": "Human verified"},
        )
        assert negative.status_code == 201, negative.text
        duplicates = await client.get(f"/api/v1/identities/{second_id}/duplicates")
        assert duplicates.status_code == 200
        assert duplicates.json() == []

        references = await client.get(f"/api/v1/identities/{first_id}/references")
        assert references.status_code == 200, references.text
        reference_id = references.json()[0]["id"]
        demoted = await client.patch(
            f"/api/v1/identity-references/{reference_id}",
            json={"status": "inactive", "note": "Superseded reference"},
        )
        assert demoted.status_code == 200, demoted.text
        assert demoted.json()["status"] == "inactive"

        detail = await client.get(f"/api/v1/identities/{first_id}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["quality"]["reference_count"] == 0
        assert detail.json()["quality"]["grade"] == "limited"
    finally:
        await client.aclose()
        await lifespan.__aexit__(None, None, None)
        del application


async def test_bulk_observation_review_is_atomic_attributed_and_reversible():
    application, lifespan, client = await _logged_in_client()
    try:
        identity = await client.post(
            "/api/v1/identities",
            json={"display_name": "Bulk Review Person"},
        )
        identity_id = identity.json()["id"]
        observation_ids = []
        for index in range(2):
            observation = await client.post(
                "/api/v1/identity-observations",
                json={
                    "modality": "manual",
                    "quality_score": 0.8 + index * 0.1,
                },
            )
            assert observation.status_code == 201, observation.text
            observation_ids.append(observation.json()["id"])

        missing = await client.post(
            "/api/v1/identity-observations/bulk",
            json={
                "ids": [observation_ids[0], str(uuid.uuid4())],
                "action": "add_tags",
                "tags": ["priority"],
            },
        )
        assert missing.status_code == 409, missing.text

        dry_run = await client.post(
            "/api/v1/identity-observations/bulk",
            json={
                "ids": observation_ids,
                "action": "add_tags",
                "tags": ["priority"],
                "dry_run": True,
            },
        )
        assert dry_run.status_code == 200, dry_run.text
        assert dry_run.json()["changed"] == 2
        before = (
            await client.get("/api/v1/identity-observations?unassigned=true&limit=20")
        ).json()["items"]
        assert all(not row["review_tags"] for row in before if row["id"] in observation_ids)

        tagged = await client.post(
            "/api/v1/identity-observations/bulk",
            json={
                "ids": observation_ids,
                "action": "add_tags",
                "tags": ["priority"],
            },
        )
        assert tagged.status_code == 200, tagged.text
        assigned = await client.post(
            "/api/v1/identity-observations/bulk",
            json={
                "ids": observation_ids,
                "action": "assign",
                "assigned_to": "reviewer@example.com",
            },
        )
        assert assigned.status_code == 200, assigned.text

        confirmed = await client.post(
            "/api/v1/identity-observations/bulk",
            json={
                "ids": observation_ids,
                "action": "confirm",
                "candidate_identity_id": identity_id,
                "reason": "The selected manual records represent the same person",
                "confirmation": "confirm-identity-observations",
            },
        )
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["changed"] == 2
        detail = await client.get(f"/api/v1/identities/{identity_id}")
        assert detail.json()["observation_count"] == 2

        rejected = await client.post(
            "/api/v1/identity-observations/bulk",
            json={
                "ids": observation_ids,
                "action": "reject",
                "candidate_identity_id": identity_id,
                "reason": "A second review found the manual grouping was incorrect",
                "confirmation": "reject-identity-observations",
            },
        )
        assert rejected.status_code == 200, rejected.text
        after = (await client.get("/api/v1/identity-observations?unassigned=true&limit=20")).json()[
            "items"
        ]
        selected = [row for row in after if row["id"] in observation_ids]
        assert len(selected) == 2
        assert all(row["review_tags"] == ["priority"] for row in selected)
        assert all(row["review_assigned_to"] == "reviewer@example.com" for row in selected)

        cleared = await client.post(
            "/api/v1/identity-observations/bulk",
            json={
                "ids": observation_ids,
                "action": "assign",
                "clear_assignment": True,
            },
        )
        assert cleared.status_code == 200, cleared.text
        removed = await client.post(
            "/api/v1/identity-observations/bulk",
            json={
                "ids": observation_ids,
                "action": "remove_tags",
                "tags": ["priority"],
            },
        )
        assert removed.status_code == 200, removed.text

        assertions = await client.get(
            "/api/v1/identity-match-assertions",
            params={"identity_id": identity_id, "limit": 20},
        )
        assert assertions.status_code == 200, assertions.text
        assert [row["decision"] for row in assertions.json()].count("confirmed") == 2
        assert [row["decision"] for row in assertions.json()].count("rejected") == 2
    finally:
        await client.aclose()
        await lifespan.__aexit__(None, None, None)
        del application


async def test_identity_split_merge_and_reversal_are_audited(session_factory):
    application, lifespan, client = await _logged_in_client()
    try:
        source = await client.post("/api/v1/identities", json={"display_name": "Source Person"})
        keep = await client.post("/api/v1/identities", json={"display_name": "Keep Person"})
        assert source.status_code == 201 and keep.status_code == 201
        source_id = source.json()["id"]
        keep_id = keep.json()["id"]

        observation_ids: list[str] = []
        for quality in (0.8, 0.9):
            response = await client.post(
                "/api/v1/identity-observations",
                json={
                    "identity_id": source_id,
                    "modality": "photo_face",
                    "quality_score": quality,
                },
            )
            assert response.status_code == 201, response.text
            observation_ids.append(response.json()["id"])

        reference = await client.post(
            f"/api/v1/identities/{source_id}/references",
            json={"observation_id": observation_ids[0], "quality_score": 0.8},
        )
        assert reference.status_code == 201, reference.text
        reference_id = reference.json()["id"]

        split = await client.post(
            f"/api/v1/identities/{source_id}/split",
            json={
                "observation_ids": [observation_ids[0]],
                "display_name": "Split Person",
            },
        )
        assert split.status_code == 201, split.text
        split_body = split.json()
        split_id = split_body["created"]["id"]
        split_operation = split_body["operation"]
        assert split_operation["actor"] == "admin@studio.test"
        assert split_body["source"]["observation_count"] == 1
        assert split_body["created"]["observation_count"] == 1

        moved_references = await client.get(f"/api/v1/identities/{split_id}/references")
        assert moved_references.status_code == 200
        assert moved_references.json()[0]["id"] == reference_id

        reversed_split = await client.post(
            f"/api/v1/identity-operations/{split_operation['id']}/reverse"
        )
        assert reversed_split.status_code == 200, reversed_split.text
        assert reversed_split.json()["status"] == "reversed"
        assert reversed_split.json()["reversed_by"] == "admin@studio.test"
        split_detail = await client.get(f"/api/v1/identities/{split_id}")
        assert split_detail.json()["status"] == "archived"
        source_detail = await client.get(f"/api/v1/identities/{source_id}")
        assert source_detail.json()["observation_count"] == 2

        merged = await client.post(
            f"/api/v1/identities/{keep_id}/merge",
            json={"absorb_identity_id": source_id},
        )
        assert merged.status_code == 201, merged.text
        merge_operation = merged.json()["operation"]
        assert merge_operation["actor"] == "admin@studio.test"
        assert merged.json()["identity"]["observation_count"] == 2
        source_detail = await client.get(f"/api/v1/identities/{source_id}")
        assert source_detail.json()["status"] == "merged"
        assert source_detail.json()["merged_into_id"] == keep_id

        reversed_merge = await client.post(
            f"/api/v1/identity-operations/{merge_operation['id']}/reverse"
        )
        assert reversed_merge.status_code == 200, reversed_merge.text
        assert reversed_merge.json()["status"] == "reversed"
        source_detail = await client.get(f"/api/v1/identities/{source_id}")
        assert source_detail.json()["status"] == "active"
        assert source_detail.json()["observation_count"] == 2

        operations = await client.get(f"/api/v1/identities/{source_id}/operations")
        assert operations.status_code == 200, operations.text
        assert {row["type"] for row in operations.json()} == {"split", "merge"}

        activity = await client.get(f"/api/v1/identities/{source_id}/activity")
        assert activity.status_code == 200, activity.text
        assert {
            "identity_created",
            "identity_split",
            "identity_operation_reversed",
        } <= {row["action"] for row in activity.json()}

        report = await client.get(f"/api/v1/identities/{source_id}/report")
        assert report.status_code == 200, report.text
        report_body = report.json()
        assert report_body["schema_version"] == "identity-media-studio.identity-report.v1"
        assert report_body["generated_by"] == "admin@studio.test"
        assert report_body["identity"]["id"] == source_id
        assert len(report_body["observations"]) == 2
        assert len(report_body["references"]) == 1
        assert "vector" not in report.text
        assert "uri" not in report.text

        async with session_factory() as session:
            operation_events = list(
                (
                    await session.execute(
                        sa.select(AuditEvent).where(
                            AuditEvent.action.in_(
                                [
                                    "identity_split",
                                    "identity_merged",
                                    "identity_operation_reversed",
                                ]
                            )
                        )
                    )
                ).scalars()
            )
            assert len(operation_events) == 4
            assert {event.actor for event in operation_events} == {"admin@studio.test"}
            report_event = await session.scalar(
                sa.select(AuditEvent).where(
                    AuditEvent.action == "identity_report_exported",
                    AuditEvent.entity_id == source_id,
                )
            )
            assert report_event is not None
            assert report_event.details["observation_count"] == 2
    finally:
        await client.aclose()
        await lifespan.__aexit__(None, None, None)
        del application


async def test_visual_similarity_is_model_compatible_project_scoped_and_audited(
    session_factory,
):
    application, lifespan, client = await _logged_in_client()
    try:
        # Biometric similarity requires evaluated-worker embeddings: each observation's
        # embedding must trace to a SUCCEEDED job and a promoted, passing-evaluation
        # provider. Build that evaluated chain directly for four observations.
        vectors = ([1.0, 0.0], [0.99, 0.1], [0.8, 0.6], [1.0, 0.0])
        modalities = (
            ObservationModality.PHOTO_FACE,
            ObservationModality.VIDEO_FACE_TRACK,
            ObservationModality.PHOTO_FACE,
            ObservationModality.PHOTO_FACE,
        )
        async with session_factory() as session:
            provider = await session.scalar(
                sa.select(ModelProvider).where(ModelProvider.key == "stub-face-detection")
            )
            assert provider is not None and provider.promoted_evaluation_run_id is not None

            project = Project(name=f"visual-similarity-{uuid.uuid4().hex}")
            outside_project = Project(name=f"outside-similarity-{uuid.uuid4().hex}")
            identity = Identity(display_name="Known Visual Identity")
            session.add_all([project, outside_project, identity])
            await session.flush()
            project_ids = [project.id, project.id, project.id, outside_project.id]

            observation_ids = []
            for index in range(4):
                target_project = project_ids[index]
                media = MediaFile(
                    project_id=target_project,
                    display_name=f"face-{index}.jpg",
                    original_filename=f"face-{index}.jpg",
                    kind=MediaKind.IMAGE,
                    mime_type="image/jpeg",
                    sha256=str(index) * 64,
                    size_bytes=100,
                )
                route = RouteDecision(
                    request_id=f"test:visual-similarity:{index}",
                    context_hash=str(index) * 64,
                    project_id=target_project,
                    capability="detection",
                    selected_provider_id=provider.id,
                    evaluation_run_id=provider.promoted_evaluation_run_id,
                    mode="preferred",
                    candidates=[],
                    reasons=["test_evaluated_route"],
                    context={},
                )
                session.add_all([media, route])
                await session.flush()
                job = Job(
                    type=JobType.ANALYZE_PHOTO,
                    status=JobStatus.SUCCEEDED,
                    lane=Lane.CPU,
                    project_id=target_project,
                    media_file_id=media.id,
                    route_decision_ids=[str(route.id)],
                    finished_at=datetime.now(UTC),
                )
                session.add(job)
                await session.flush()
                observation = IdentityObservation(
                    project_id=target_project,
                    media_file_id=media.id,
                    modality=modalities[index],
                    source_entity_type=modalities[index].value,
                    identity_id=identity.id if index == 1 else None,
                    status=ObservationStatus.ACTIVE,
                )
                session.add(observation)
                await session.flush()
                session.add(
                    IdentityObservationEmbedding(
                        observation_id=observation.id,
                        modality=observation.modality,
                        model_id="stub-face-detection",
                        model_version=provider.version,
                        dimension=2,
                        vector=vectors[index],
                        normalized=True,
                        meta={
                            "provenance": "evaluated_worker",
                            "producer_job_id": str(job.id),
                            "route_decision_id": str(route.id),
                        },
                    )
                )
                observation_ids.append(observation.id)

            await session.commit()
            identity_id = str(identity.id)
            project_id = str(project.id)

        response = await client.get(
            f"/api/v1/identity-observations/{observation_ids[0]}/similar",
            params={"max_distance": 0.5},
        )
        assert response.status_code == 200, response.text
        rows = response.json()
        assert [row["observation"]["id"] for row in rows] == [
            str(observation_ids[1]),
            str(observation_ids[2]),
        ]
        assert rows[0]["assigned_identity_id"] == identity_id
        assert rows[0]["assigned_display_name"] == "Known Visual Identity"
        assert rows[1]["assigned_identity_id"] is None
        assert rows[1]["assigned_display_name"] is None
        assert rows[0]["distance"] < rows[1]["distance"]
        assert all(row["observation"]["project_id"] == project_id for row in rows)

        async with session_factory() as session:
            audit = await session.scalar(
                sa.select(AuditEvent).where(
                    AuditEvent.action == "identity_visual_similarity_viewed",
                    AuditEvent.entity_id == str(observation_ids[0]),
                )
            )
            assert audit is not None
            assert audit.details["result_count"] == 2
    finally:
        await client.aclose()
        await lifespan.__aexit__(None, None, None)
        del application


async def test_aggregate_face_match_monitoring_tracks_rejection_and_rollback_rates(
    session_factory,
):
    application, lifespan, client = await _logged_in_client()
    try:
        project = await client.post(
            "/api/v1/projects", json={"name": f"face-monitor-{uuid.uuid4().hex}"}
        )
        identity = await client.post(
            "/api/v1/identities", json={"display_name": "Monitoring Candidate"}
        )
        observations = []
        for confidence in (0.72, 0.82, 0.91, 0.97):
            observation = await client.post(
                "/api/v1/identity-observations",
                json={
                    "project_id": project.json()["id"],
                    "modality": "photo_face",
                    "quality_score": confidence,
                },
            )
            observations.append(observation.json())
        statuses = (
            FaceNameSuggestionStatus.APPLIED,
            FaceNameSuggestionStatus.APPLIED,
            FaceNameSuggestionStatus.DISMISSED,
            FaceNameSuggestionStatus.ROLLED_BACK,
        )
        async with session_factory() as session:
            for observation, confidence, status in zip(
                observations,
                (0.72, 0.82, 0.91, 0.97),
                statuses,
                strict=True,
            ):
                session.add(
                    FaceNameSuggestion(
                        observation_id=uuid.UUID(observation["id"]),
                        candidate_identity_id=uuid.UUID(identity.json()["id"]),
                        status=status,
                        distance=1 - confidence,
                        confidence=confidence,
                        threshold=0.7,
                        model_id="face-monitor-model",
                        model_version="1",
                        rollback_reason=(
                            "Reviewer corrected applied match"
                            if status == FaceNameSuggestionStatus.ROLLED_BACK
                            else ""
                        ),
                    )
                )
            await session.commit()

        report = await client.get(
            "/api/v1/identity-monitoring/face-matches",
            params={
                "project_id": project.json()["id"],
                "minimum_sample": 1,
                "warning_rate": 0.2,
                "critical_rate": 0.3,
            },
        )
        assert report.status_code == 200, report.text
        body = report.json()
        assert body["total_suggestions"] == 4
        assert body["reviewed"] == 4
        assert body["applied"] == 2
        assert body["dismissed"] == 1
        assert body["rolled_back"] == 1
        assert body["proposal_dismissal_rate"] == 0.25
        assert body["post_application_false_match_rate"] == pytest.approx(1 / 3)
        assert body["alert_state"] == "critical"
        assert body["by_model"][0]["key"] == "face-monitor-model@1"
        assert len(body["by_confidence"]) == 4
        assert len(body["daily"]) == 1

        async with session_factory() as session:
            audit = await session.scalar(
                sa.select(AuditEvent).where(AuditEvent.action == "face_match_monitoring_viewed")
            )
            assert audit is not None
            assert audit.details["alert_state"] == "critical"
    finally:
        await client.aclose()
        await lifespan.__aexit__(None, None, None)
        del application


async def test_video_identity_range_correction_splits_and_reverts(
    session_factory,
):
    application, lifespan, client = await _logged_in_client()
    try:
        project = await client.post(
            "/api/v1/projects",
            json={"name": f"track-correction-{uuid.uuid4().hex}"},
        )
        project_id = project.json()["id"]
        upload = await client.post(
            f"/api/v1/projects/{project_id}/media",
            files={"file": ("track.mp4", b"test-only-track", "video/mp4")},
        )
        assert upload.status_code == 201, upload.text
        media_id = upload.json()["id"]
        detail = (await client.get(f"/api/v1/media/{media_id}")).json()
        source_asset_id = next(
            asset["id"] for asset in detail["assets"] if asset["kind"] == "source"
        )
        original_identity = await client.post(
            "/api/v1/identities",
            json={"display_name": "Original track identity"},
        )
        corrected_identity = await client.post(
            "/api/v1/identities",
            json={"display_name": "Corrected range identity"},
        )
        original_identity_id = original_identity.json()["id"]
        corrected_identity_id = corrected_identity.json()["id"]
        observation = await client.post(
            "/api/v1/identity-observations",
            json={
                "identity_id": original_identity_id,
                "project_id": project_id,
                "media_file_id": media_id,
                "asset_id": source_asset_id,
                "modality": "video_face_track",
                "source_entity_type": "test_video_face_track",
                "source_entity_id": str(uuid.uuid4()),
                "start_ms": 0,
                "end_ms": 10_000,
                "region": {
                    "normalized": {
                        "x": 0.1,
                        "y": 0.1,
                        "width": 0.3,
                        "height": 0.4,
                    }
                },
                "quality_score": 0.9,
                "engine_id": "test-tracker",
                "engine_version": "1",
                "meta": {
                    "sampled_observations": [
                        {"start_ms": 0, "end_ms": 2_000},
                        {"start_ms": 4_000, "end_ms": 6_000},
                        {"start_ms": 8_000, "end_ms": 10_000},
                    ]
                },
            },
        )
        assert observation.status_code == 201, observation.text
        observation_id = observation.json()["id"]
        embedding = await client.post(
            f"/api/v1/identity-observations/{observation_id}/embeddings",
            json={
                "model_id": "track-face-vector",
                "model_version": "1",
                "vector": [1.0, 0.0, 0.0],
                "normalized": True,
            },
        )
        assert embedding.status_code == 201, embedding.text
        async with session_factory() as session:
            session.add(
                FaceNameSuggestion(
                    observation_id=uuid.UUID(observation_id),
                    candidate_identity_id=uuid.UUID(corrected_identity_id),
                    status=FaceNameSuggestionStatus.PENDING,
                    distance=0.1,
                    confidence=0.9,
                    threshold=0.8,
                    model_id="track-face-vector",
                    model_version="1",
                )
            )
            await session.commit()

        corrected = await client.post(
            f"/api/v1/identity-observations/{observation_id}/correct-range",
            json={
                "start_ms": 3_000,
                "end_ms": 7_000,
                "corrected_identity_id": corrected_identity_id,
                "reason": "Tracker switched to another person",
            },
        )
        assert corrected.status_code == 201, corrected.text
        result = corrected.json()
        correction_id = result["correction"]["id"]
        fragments = sorted(result["observations"], key=lambda row: row["start_ms"])
        assert [
            (row["start_ms"], row["end_ms"], row["identity_id"]) for row in fragments
        ] == [
            (0, 3_000, original_identity_id),
            (3_000, 7_000, corrected_identity_id),
            (7_000, 10_000, original_identity_id),
        ]
        assert [
            len(row["meta"]["sampled_observations"]) for row in fragments
        ] == [1, 1, 1]
        assert [
            row["meta"]["range_correction"]["fragment_role"] for row in fragments
        ] == ["before", "corrected", "after"]

        async with session_factory() as session:
            original = await session.get(IdentityObservation, uuid.UUID(observation_id))
            assert original.status == ObservationStatus.INVALIDATED
            suggestion = await session.scalar(
                sa.select(FaceNameSuggestion).where(
                    FaceNameSuggestion.observation_id == uuid.UUID(observation_id)
                )
            )
            assert suggestion.status == FaceNameSuggestionStatus.SUPERSEDED
            embedded_fragments = list(
                (
                    await session.execute(
                        sa.select(IdentityObservationEmbedding).where(
                            IdentityObservationEmbedding.observation_id.in_(
                                [uuid.UUID(row["id"]) for row in fragments]
                            )
                        )
                    )
                ).scalars()
            )
            assert {
                str(row.observation_id) for row in embedded_fragments
            } == {fragments[0]["id"], fragments[2]["id"]}
            assertions = list(
                (
                    await session.execute(
                        sa.select(IdentityMatchAssertion).where(
                            IdentityMatchAssertion.observation_id
                            == uuid.UUID(fragments[1]["id"])
                        )
                    )
                ).scalars()
            )
            assert {
                (row.decision.value, str(row.candidate_identity_id))
                for row in assertions
            } == {
                ("rejected", original_identity_id),
                ("confirmed", corrected_identity_id),
            }

        corrected_search = await client.get(
            "/api/v1/search/v2",
            params={
                "q": "Corrected range identity",
                "project_id": project_id,
                "kinds": "appearance",
            },
        )
        assert corrected_search.status_code == 200, corrected_search.text
        assert [
            (row["entity_id"], row["start_ms"], row["end_ms"])
            for row in corrected_search.json()["items"]
            if row["identity_id"] == corrected_identity_id
        ] == [(fragments[1]["id"], 3_000, 7_000)]
        original_search = await client.get(
            "/api/v1/search/v2",
            params={
                "q": "Original track identity",
                "project_id": project_id,
                "kinds": "appearance",
            },
        )
        assert original_search.status_code == 200, original_search.text
        assert {
            (row["entity_id"], row["start_ms"], row["end_ms"])
            for row in original_search.json()["items"]
            if row["identity_id"] == original_identity_id
        } == {
            (fragments[0]["id"], 0, 3_000),
            (fragments[2]["id"], 7_000, 10_000),
        }
        assert all(
            row["entity_id"] != observation_id
            for row in original_search.json()["items"]
        )

        nested = await client.post(
            f"/api/v1/identity-observations/{fragments[0]['id']}/correct-range",
            json={
                "start_ms": 1_000,
                "end_ms": 2_000,
                "corrected_identity_id": None,
                "reason": "No person is visible in this interval",
            },
        )
        assert nested.status_code == 201, nested.text
        blocked_parent = await client.post(
            f"/api/v1/video-identity-corrections/{correction_id}/revert",
            json={"reason": "Attempt out of dependency order"},
        )
        assert blocked_parent.status_code == 409
        nested_revert = await client.post(
            f"/api/v1/video-identity-corrections/{nested.json()['correction']['id']}/revert",
            json={"reason": "Restore parent fragment first"},
        )
        assert nested_revert.status_code == 200, nested_revert.text
        reverted = await client.post(
            f"/api/v1/video-identity-corrections/{correction_id}/revert",
            json={"reason": "Reviewer restored the original track"},
        )
        assert reverted.status_code == 200, reverted.text
        assert reverted.json()["correction"]["status"] == "reverted"
        listed = await client.get(f"/api/v1/media/{media_id}/identity-corrections")
        assert listed.status_code == 200, listed.text
        assert {row["status"] for row in listed.json()} == {"reverted"}
        original_search = await client.get(
            "/api/v1/search/v2",
            params={
                "q": "Original track identity",
                "project_id": project_id,
                "kinds": "appearance",
            },
        )
        assert [
            (row["entity_id"], row["start_ms"], row["end_ms"])
            for row in original_search.json()["items"]
            if row["identity_id"] == original_identity_id
        ] == [(observation_id, 0, 10_000)]
        corrected_search = await client.get(
            "/api/v1/search/v2",
            params={
                "q": "Corrected range identity",
                "project_id": project_id,
                "kinds": "appearance",
            },
        )
        assert corrected_search.status_code == 200, corrected_search.text
        assert not any(
            row["identity_id"] == corrected_identity_id
            for row in corrected_search.json()["items"]
        )
        async with session_factory() as session:
            original = await session.get(IdentityObservation, uuid.UUID(observation_id))
            assert original.status == ObservationStatus.ACTIVE
            assert str(original.identity_id) == original_identity_id
            correction = await session.get(
                VideoIdentityCorrection,
                uuid.UUID(correction_id),
            )
            assert correction.reverted_by == "admin@studio.test"
            audit = await session.scalar(
                sa.select(AuditEvent).where(
                    AuditEvent.action == "video_identity_range_corrected",
                    AuditEvent.entity_id == correction_id,
                )
            )
            assert audit.details["superseded_suggestion_ids"] == [str(suggestion.id)]
    finally:
        await client.aclose()
        await lifespan.__aexit__(None, None, None)
        del application
