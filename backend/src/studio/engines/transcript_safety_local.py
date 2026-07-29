"""Dependency-free structured PII, profanity, and topic screening adapter."""

from studio.engines.base import (
    RELEASE_CONFORMANCE,
    Secrets,
    TranscriptSafetyEngine,
    TranscriptSafetyFinding,
)
from studio.services import transcript_safety


class LocalTranscriptSafety(TranscriptSafetyEngine):
    id = "studio-transcript-safety"
    display_name = "Studio transcript safety"
    description = (
        "Local structured-PII, profanity, and lexical sensitive-topic screening"
    )
    version = "1"
    local = True
    release_evaluation = RELEASE_CONFORMANCE

    def analyze(
        self,
        segments: list[dict],
        params: dict,
        secrets: Secrets,
    ) -> list[TranscriptSafetyFinding]:
        del secrets
        return transcript_safety.detect_findings(segments, params)
