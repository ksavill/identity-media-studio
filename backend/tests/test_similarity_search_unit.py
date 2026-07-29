"""Pure visibility and vector-boundary tests for similarity discovery."""

import uuid
from types import SimpleNamespace

import pytest

from studio.db.models import (
    Identity,
    IdentityScope,
    IdentityStatus,
    ObservationModality,
    UserRole,
)
from studio.services import identities as identities_svc
from studio.services import similarity_search


def test_similarity_identity_disclosure_never_exposes_restricted_names_to_members():
    project_id = uuid.uuid4()
    assert similarity_search.identity_is_disclosed(
        None,
        actor_role=UserRole.MEMBER,
        project_id=project_id,
    )
    for scope, member_visible in (
        (IdentityScope.WORKSPACE, True),
        (IdentityScope.PROJECT, True),
        (IdentityScope.RESTRICTED, False),
        (IdentityScope.PRIVATE, False),
    ):
        identity = Identity(
            display_name=scope.value,
            scope=scope,
            status=IdentityStatus.ACTIVE,
        )
        assert (
            similarity_search.identity_is_disclosed(
                identity,
                actor_role=UserRole.MEMBER,
                project_id=project_id,
            )
            is member_visible
        )
        assert similarity_search.identity_is_disclosed(
            identity,
            actor_role=UserRole.ADMIN,
            project_id=project_id,
        )


def test_similarity_cosine_contract_rejects_bad_vectors_and_bounds_exact_matches():
    assert similarity_search._cosine_distance([1, 0], [1, 0]) == pytest.approx(0)
    assert similarity_search._cosine_distance([1, 0], [0, 1]) == pytest.approx(1)
    assert similarity_search._cosine_distance([1], [1, 0]) is None
    assert similarity_search._cosine_distance([0, 0], [1, 0]) is None
    assert similarity_search._cosine_distance([float("nan")], [1]) is None
@pytest.mark.asyncio
async def test_manual_embedding_cannot_spoof_worker_route_provenance():
    class RecordingSession:
        def __init__(self):
            self.added = []

        def add(self, value):
            self.added.append(value)

        async def flush(self):
            return None

    session = RecordingSession()
    observation = SimpleNamespace(
        id=uuid.uuid4(),
        modality=ObservationModality.PHOTO_FACE,
    )
    embedding = await identities_svc.add_observation_embedding(
        session,
        observation,
        model_id="manual-face",
        model_version="1",
        vector=[1.0, 0.0],
        normalized=True,
        meta={
            "provenance": "evaluated_worker",
            "producer_job_id": str(uuid.uuid4()),
            "route_decision_id": str(uuid.uuid4()),
            "review_note": "allowed caller metadata",
        },
    )

    assert embedding.meta == {
        "review_note": "allowed caller metadata",
        "provenance": "manual_api",
    }
