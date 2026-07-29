import json

import pytest

from studio.engines.base import EngineTask, TranscriptSafetyFinding
from studio.engines.registry import build_default_registry
from studio.services import transcript_safety


def _segments():
    text = (
        "Email jane@example.com or call 312-555-0199. "
        "Damn, the diagnosis and card 4111 1111 1111 1111 are private."
    )
    tokens = text.split()
    words = []
    cursor = 0
    for index, token in enumerate(tokens):
        start = text.index(token, cursor)
        cursor = start + len(token)
        words.append(
            {
                "text": token,
                "start_ms": index * 100,
                "end_ms": (index + 1) * 100,
                "confidence": 0.9,
            }
        )
    return [
        {
            "id": "segment-1",
            "start_ms": 0,
            "end_ms": 5000,
            "speaker": "SPEAKER_00",
            "speaker_id": None,
            "text": text,
            "channel_index": None,
            "channel_label": None,
            "words": words,
        }
    ]


def test_detection_finds_structured_risks_without_storing_matches():
    segments = _segments()
    findings = transcript_safety.detect_findings(segments)
    categories = {finding.category for finding in findings}
    assert categories == {
        "email_address",
        "phone_number",
        "payment_card_number",
        "profanity",
        "medical_health",
    }
    assert all(finding.id.startswith("tsf_") for finding in findings)
    assert all(finding.timing_source == "word_timestamps" for finding in findings)
    assert all(finding.preview.startswith("[") for finding in findings)

    payload = transcript_safety.analysis_payload(
        media_file_id="media-1",
        revision_id="revision-1",
        segments=segments,
        findings=findings,
        provider={"id": "local", "version": "1"},
        parameters=transcript_safety.normalize_params({}),
    )
    serialized = json.dumps(payload)
    assert "jane@example.com" not in serialized
    assert "312-555-0199" not in serialized
    assert "4111 1111 1111 1111" not in serialized
    assert payload["summary"]["by_kind"] == {
        "pii": 3,
        "profanity": 1,
        "sensitive_topic": 1,
    }


def test_redaction_requires_review_of_remaining_findings_and_is_non_destructive():
    segments = _segments()
    findings = transcript_safety.detect_findings(segments)
    analysis = transcript_safety.analysis_payload(
        media_file_id="media-1",
        revision_id="revision-1",
        segments=segments,
        findings=findings,
        provider={"id": "local", "version": "1"},
        parameters=transcript_safety.normalize_params({}),
    )
    with pytest.raises(ValueError, match="unselected findings remain"):
        transcript_safety.redact_transcript(
            segments=segments,
            analysis=analysis,
            selected_finding_ids=[findings[0].id],
            replacement_style="category",
            allow_remaining_findings=False,
        )

    output, manifest = transcript_safety.redact_transcript(
        segments=segments,
        analysis=analysis,
        selected_finding_ids=[finding.id for finding in findings],
        replacement_style="category",
        allow_remaining_findings=False,
    )
    assert output[0]["text"] != segments[0]["text"]
    assert segments[0]["text"].startswith("Email jane@example.com")
    assert "jane@example.com" not in output[0]["text"]
    assert "312-555-0199" not in output[0]["text"]
    assert "4111 1111 1111 1111" not in output[0]["text"]
    assert output[0]["words"] == []
    assert manifest["selected_finding_count"] == 5
    assert manifest["remaining_finding_count"] == 0
    assert manifest["word_timestamps_removed"] is True
    # Default: identifying metadata is preserved unless explicitly redacted.
    assert output[0]["speaker"] == "SPEAKER_00"
    assert manifest["metadata_redacted"] is False


def _multi_speaker_segments():
    return [
        {
            "id": "segment-1",
            "start_ms": 0,
            "end_ms": 2000,
            "speaker": "SPEAKER_07",
            "speaker_id": "spk-uuid-a",
            "identity_id": "identity-uuid-a",
            "text": "Contact jane@example.com for the records.",
            "words": [],
        },
        {
            "id": "segment-2",
            "start_ms": 2000,
            "end_ms": 4000,
            "speaker": "SPEAKER_03",
            "speaker_id": "spk-uuid-b",
            "identity_id": "identity-uuid-b",
            "text": "Understood, thank you.",
            "words": [],
        },
        {
            "id": "segment-3",
            "start_ms": 4000,
            "end_ms": 6000,
            "speaker": "SPEAKER_07",
            "speaker_id": "spk-uuid-a",
            "identity_id": "identity-uuid-a",
            "text": "The card 4111 1111 1111 1111 is on file.",
            "words": [],
        },
    ]


def test_metadata_redaction_anonymizes_speakers_and_strips_identifiers():
    segments = _multi_speaker_segments()
    findings = transcript_safety.detect_findings(segments)
    analysis = transcript_safety.analysis_payload(
        media_file_id="media-1",
        revision_id="revision-1",
        segments=segments,
        findings=findings,
        provider={"id": "local", "version": "1"},
        parameters=transcript_safety.normalize_params({}),
    )
    output, manifest = transcript_safety.redact_transcript(
        segments=segments,
        analysis=analysis,
        selected_finding_ids=[finding.id for finding in findings],
        replacement_style="category",
        allow_remaining_findings=False,
        redact_metadata=True,
    )
    # Same source speaker -> same anonymized label; distinct speakers differ; structure kept.
    assert output[0]["speaker"] == "Speaker 1"
    assert output[1]["speaker"] == "Speaker 2"
    assert output[2]["speaker"] == "Speaker 1"
    # Identifying metadata fields are removed entirely.
    for segment in output:
        assert "speaker_id" not in segment
        assert "identity_id" not in segment
    # Original speaker identifiers do not leak into the redacted output.
    serialized = json.dumps(output)
    assert "SPEAKER_07" not in serialized
    assert "spk-uuid-a" not in serialized
    assert "identity-uuid-a" not in serialized
    assert manifest["metadata_redacted"] is True
    assert manifest["speakers_anonymized"] == 2


def test_changed_transcript_invalidates_the_analysis():
    segments = _segments()
    findings = transcript_safety.detect_findings(segments)
    analysis = transcript_safety.analysis_payload(
        media_file_id="media-1",
        revision_id="revision-1",
        segments=segments,
        findings=findings,
        provider={"id": "local", "version": "1"},
        parameters=transcript_safety.normalize_params({}),
    )
    changed = [{**segments[0], "text": segments[0]["text"] + " corrected"}]
    with pytest.raises(ValueError, match="transcript changed"):
        transcript_safety.redact_transcript(
            segments=changed,
            analysis=analysis,
            selected_finding_ids=[finding.id for finding in findings],
            replacement_style="generic",
            allow_remaining_findings=False,
        )


@pytest.mark.parametrize(
    "params",
    [
        {"detect_pii": "yes"},
        {"minimum_severity": "urgent"},
        {
            "detect_pii": False,
            "detect_profanity": False,
            "detect_sensitive_topics": False,
        },
        {"unknown": True},
    ],
)
def test_detector_parameters_fail_closed(params):
    with pytest.raises(ValueError):
        transcript_safety.normalize_params(params)


def test_provider_evidence_contract_rejects_invalid_time_and_confidence():
    segments = _segments()
    bad = TranscriptSafetyFinding(
        id="tsf_" + "a" * 24,
        segment_id="segment-1",
        segment_index=0,
        start_char=0,
        end_char=5,
        start_ms=0,
        end_ms=100,
        kind="pii",
        category="email",
        severity="high",
        confidence=2.0,
        preview="[EMAIL]",
        timing_source="word_timestamps",
    )
    with pytest.raises(ValueError, match="invalid transcript safety evidence"):
        transcript_safety.normalize_findings([bad], segments=segments)


def test_local_transcript_safety_provider_is_registered():
    providers = build_default_registry().for_task(EngineTask.TRANSCRIPT_SAFETY)
    assert [provider.id for provider in providers] == ["studio-transcript-safety"]
