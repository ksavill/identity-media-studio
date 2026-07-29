import json
from pathlib import Path

import pytest

from studio.tools.verify_roadmap import CapabilityLedgerError, verify


def test_repository_capability_ledger_matches_production_registry():
    root = Path(__file__).resolve().parents[2]

    messages = verify(root)

    assert "native_rvc: beta" in messages
    assert "face_replacement: unavailable" in messages
    assert "full_body_masks: unavailable" in messages


def test_capability_ledger_rejects_missing_evidence(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "capabilities.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "capabilities": [
                    {
                        "id": capability_id,
                        "status": "unavailable",
                        "evidence": ["missing.md"],
                    }
                    for capability_id in (
                        "speaker_diarization",
                        "diarized_transcript_export",
                        "speaker_audio_export",
                        "native_rvc",
                        "realtime_voice_conversion",
                        "realtime_voice_conversation",
                        "photo_face_detection",
                        "video_face_tracking",
                        "face_track_export",
                        "face_replacement",
                        "full_body_masks",
                    )
                ],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(CapabilityLedgerError, match="evidence path does not exist"):
        verify(tmp_path)
