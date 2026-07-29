import csv
import io
import uuid

from studio.db.models import IdentityObservation, ObservationModality
from studio.services.face_track_export import csv_text, document, track_record


def _observation():
    return IdentityObservation(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        media_file_id=uuid.uuid4(),
        modality=ObservationModality.VIDEO_FACE_TRACK,
        start_ms=100,
        end_ms=1100,
        region={
            "x": 10,
            "y": 20,
            "width": 30,
            "height": 40,
            "normalized": {"x": 0.1, "y": 0.2, "width": 0.3, "height": 0.4},
        },
        quality_score=0.8,
        engine_id="face-track",
        engine_version="1",
        meta={
            "track_confidence": 0.91,
            "attributes": {"sample_interval_ms": 500, "association_distance": 0.4},
            "sampled_observations": [
                {
                    "start_ms": 100,
                    "end_ms": 600,
                    "region": {
                        "x": 10,
                        "y": 20,
                        "width": 30,
                        "height": 40,
                        "normalized": {
                            "x": 0.1,
                            "y": 0.2,
                            "width": 0.3,
                            "height": 0.4,
                        },
                    },
                    "confidence": 0.93,
                    "active_speaker_score": 0.2,
                },
                {
                    "start_ms": 600,
                    "end_ms": 1100,
                    "region": {
                        "x": 12,
                        "y": 21,
                        "width": 30,
                        "height": 40,
                        "normalized": {
                            "x": 0.12,
                            "y": 0.21,
                            "width": 0.3,
                            "height": 0.4,
                        },
                    },
                    "confidence": 0.95,
                    "active_speaker_score": 0.7,
                },
            ],
        },
    )


def test_face_track_export_preserves_keyframes_without_embeddings():
    observation = _observation()

    track = track_record(observation, identity_display_name="Example Person")
    payload = document(observation.media_file_id, [track])

    assert payload["track_count"] == 1
    assert payload["sample_count"] == 2
    assert track["identity_display_name"] == "Example Person"
    assert track["samples"][1]["region"]["normalized"]["x"] == 0.12
    assert "embedding" not in str(payload).lower()


def test_face_track_csv_has_one_row_per_sample_and_escapes_names():
    track = track_record(_observation(), identity_display_name="Person, Example")

    rows = list(csv.DictReader(io.StringIO(csv_text([track]))))

    assert len(rows) == 2
    assert rows[0]["identity_display_name"] == "Person, Example"
    assert rows[1]["sample_start_ms"] == "600"
    assert rows[1]["active_speaker_score"] == "0.7"
