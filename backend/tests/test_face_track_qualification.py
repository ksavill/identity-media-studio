import pytest

from studio.services.face_track_qualification import evaluate, qualify


def _document(track_ids=("prediction-a",), *, offset=0.0):
    tracks = []
    for track_index, track_id in enumerate(track_ids):
        tracks.append(
            {
                "observation_id": track_id,
                "identity_id": f"person-{track_index}",
                "samples": [
                    {
                        "start_ms": sample_index * 100,
                        "end_ms": (sample_index + 1) * 100,
                        "region": {
                            "normalized": {
                                "x": 0.1 + offset + track_index * 0.4,
                                "y": 0.1,
                                "width": 0.2,
                                "height": 0.3,
                            }
                        },
                    }
                    for sample_index in range(2)
                ],
            }
        )
    return {"schema": "identity-media-studio.video-face-tracks.v1", "tracks": tracks}


def test_perfect_face_track_evaluation_passes_release_thresholds():
    report = evaluate(
        _document(),
        _document(("truth-a",)),
        latency_ms_p95=120,
        peak_memory_mb=512,
    )
    qualified = qualify(
        report,
        min_tracking_idf1=0.9,
        max_fragmentation_rate=0.1,
        max_latency_ms_p95=500,
        max_peak_memory_mb=1024,
    )

    assert qualified["passed"] is True
    assert qualified["metrics"]["tracking_idf1"] == 1.0
    assert qualified["metrics"]["track_fragmentation_rate"] == 0.0


def test_split_prediction_track_is_reported_as_fragmentation():
    prediction = _document(("prediction-a",))
    prediction["tracks"] = [
        {
            **prediction["tracks"][0],
            "observation_id": "prediction-a",
            "samples": prediction["tracks"][0]["samples"][:1],
        },
        {
            **prediction["tracks"][0],
            "observation_id": "prediction-b",
            "samples": prediction["tracks"][0]["samples"][1:],
        },
    ]
    report = evaluate(
        prediction,
        _document(("truth-a",)),
        latency_ms_p95=120,
        peak_memory_mb=512,
    )

    assert report["counts"]["identity_switches"] == 1
    assert report["metrics"]["track_fragmentation_rate"] == 1.0
    assert report["metrics"]["tracking_idf1"] == pytest.approx(0.5)


def test_face_track_evaluation_rejects_nonportable_documents():
    with pytest.raises(ValueError, match="must use schema"):
        evaluate(
            {"schema": "unknown", "tracks": []},
            _document(),
            latency_ms_p95=1,
            peak_memory_mb=1,
        )
