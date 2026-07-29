"""Bounded batch voice-conversion planning helpers."""

import pytest

from studio.db.models import JobStatus, RenderStatus
from studio.services import render_batches


def test_batch_params_are_canonical_and_bounded():
    assert render_batches.normalize_params(None) == {
        "pitch_shift_semitones": 0,
        "index_rate": 0.5,
        "volume_envelope": 1.0,
        "protect": 0.5,
        "merge_gap_ms": 250,
        "pad_ms": 200,
        "min_span_ms": 300,
        "crossfade_ms": 40,
        "overlap_policy": "skip",
        "engine": None,
        "f0_method": "rmvpe",
    }
    normalized = render_batches.normalize_params(
        {
            "pitch_shift_semitones": -3,
            "index_rate": 0.75,
            "volume_envelope": 0.8,
            "protect": 0.2,
            "merge_gap_ms": 500,
            "pad_ms": 100,
            "min_span_ms": 250,
            "crossfade_ms": 25,
            "overlap_policy": "convert_anyway",
            "engine": "rvc-native",
        }
    )
    assert normalized["pitch_shift_semitones"] == -3
    assert normalized["overlap_policy"] == "convert_anyway"
    assert normalized["engine"] == "rvc-native"

    for invalid in (
        {"pitch_shift_semitones": 25},
        {"index_rate": True},
        {"protect": -0.1},
        {"crossfade_ms": 251},
        {"overlap_policy": "replace_all"},
        {"f0_method": "harvest"},
        {"unknown": 1},
    ):
        with pytest.raises(render_batches.RenderBatchError):
            render_batches.normalize_params(invalid)


def test_batch_aggregate_reports_partial_and_progress():
    summary = render_batches.aggregate(
        [
            {"status": "succeeded", "progress": 1},
            {"status": "failed", "progress": 0.6},
            {"status": "canceled", "progress": 0.2},
        ]
    )
    assert summary == {
        "status": "partial",
        "progress": 0.6,
        "total": 3,
        "pending": 0,
        "running": 0,
        "succeeded": 1,
        "failed": 1,
        "canceled": 1,
    }


def test_effective_item_status_prefers_job_cancellation_and_activity():
    assert (
        render_batches.effective_item_status(
            RenderStatus.PENDING,
            JobStatus.CANCELED,
        )
        == "canceled"
    )
    assert (
        render_batches.effective_item_status(
            RenderStatus.PENDING,
            JobStatus.RUNNING,
        )
        == "running"
    )
    assert (
        render_batches.effective_item_status(
            RenderStatus.SUCCEEDED,
            JobStatus.SUCCEEDED,
        )
        == "succeeded"
    )


def test_canonical_hash_is_order_stable():
    assert render_batches.canonical_hash({"a": 1, "b": [2, 3]}) == (
        render_batches.canonical_hash({"b": [2, 3], "a": 1})
    )
