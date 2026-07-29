"""Pure semantic-search disclosure, contract, and ranking tests."""

import numpy as np
import pytest

from studio.api.routes.discover import _hybrid_rank
from studio.services import provider_routing, semantic_search


def test_semantic_metadata_extraction_is_allowlisted_bounded_and_time_aware():
    entries = semantic_search.allowlisted_metadata_entries(
        {
            "enrichment": {
                "description": {
                    "text": "A crimson automobile beside the river",
                    "start_ms": 1250,
                    "end_ms": 4200,
                    "private_email": "hidden@example.test",
                },
                "objects": [{"label": "red bicycle"}],
                "private_note": {"text": "internal secret"},
            },
            "private_note": "top-level secret",
        }
    )

    assert [(row.category, row.text, row.start_ms, row.end_ms) for row in entries] == [
        (
            "description",
            "A crimson automobile beside the river",
            1250,
            4200,
        ),
        ("object", "red bicycle", None, None),
    ]
    assert all("hidden@example" not in row.text for row in entries)
    assert all("secret" not in row.text for row in entries)


def test_semantic_embedding_contract_normalizes_and_rejects_invalid_batches():
    values = np.zeros((2, 384), dtype=np.float32)
    values[0, 0] = 2
    values[1, 1] = 4
    normalized = semantic_search.validate_embedding_batch(values, 2)
    assert normalized.shape == (2, 384)
    assert np.linalg.norm(normalized, axis=1) == pytest.approx([1, 1])

    with pytest.raises(
        semantic_search.SemanticSearchUnavailable,
        match="incompatible embedding shape",
    ):
        semantic_search.validate_embedding_batch(np.ones((1, 12)), 1)
    with pytest.raises(semantic_search.SemanticSearchUnavailable, match="zero vector"):
        semantic_search.validate_embedding_batch(np.zeros((1, 384)), 1)
    invalid = np.ones((1, 384))
    invalid[0, 4] = np.nan
    with pytest.raises(
        semantic_search.SemanticSearchUnavailable,
        match="non-finite",
    ):
        semantic_search.validate_embedding_batch(invalid, 1)


def test_hybrid_ranking_exposes_reciprocal_identity_and_recency_signals():
    lexical = [
        {
            "kind": "media",
            "entity_id": "media-lexical",
            "media_file_id": "media-lexical",
            "score": 0.9,
            "title": "Lexical",
        },
        {
            "kind": "identity",
            "entity_id": "identity-both",
            "identity_id": "identity-both",
            "score": 0.5,
            "title": "Identity",
        },
    ]
    semantic = [
        {
            "kind": "identity",
            "entity_id": "identity-both",
            "identity_id": "identity-both",
            "score": 0.95,
            "semantic_similarity": 0.95,
            "semantic_type": "identity_description",
            "title": "Identity",
        },
        {
            "kind": "metadata",
            "entity_id": "semantic-only",
            "media_file_id": "recent-media",
            "score": 0.8,
            "semantic_similarity": 0.8,
            "title": "Semantic",
        },
    ]

    ranked = _hybrid_rank(
        lexical,
        semantic,
        mode="hybrid",
        recency={"recent-media": 1.0},
    )
    identity = next(row for row in ranked if row["entity_id"] == "identity-both")
    semantic_only = next(row for row in ranked if row["entity_id"] == "semantic-only")
    assert identity["ranking_signals"] == {
        "keyword_rank": 2,
        "semantic_rank": 1,
        "semantic_similarity": 0.95,
        "identity": 1.0,
        "recency": 0.0,
    }
    assert semantic_only["ranking_signals"]["keyword_rank"] is None
    assert semantic_only["ranking_signals"]["recency"] == 1.0
    assert identity["score"] > semantic_only["score"]


def test_semantic_provider_evaluation_requires_retrieval_and_human_evidence():
    requirement = provider_routing.evaluation_requirement("semantic_embedding")
    assert {
        "ndcg_at_10",
        "recall_at_10",
        "mrr_at_10",
        "zero_relevant_false_positive_rate",
        "latency_ms_p95",
        "peak_memory_mb",
    } <= set(requirement["required_metrics"])
    assert requirement["required_human_rubric_dimensions"] == [
        "relevance",
        "factual_grounding",
        "sensitive_content_handling",
    ]
    assert requirement["minimum_human_reviewers"] == 2
