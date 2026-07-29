"""Fail-closed transcript safety findings and non-destructive redaction."""

from __future__ import annotations

import hashlib
import json
import math
import re
import string
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Any

SCHEMA = "identity-media-studio.transcript-safety.v1"
REDACTION_SCHEMA = "identity-media-studio.redacted-transcript.v1"
KINDS = {"pii", "profanity", "sensitive_topic"}
SEVERITIES = {"low", "medium", "high", "critical"}
_SEVERITY_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}


@dataclass(frozen=True)
class TranscriptSafetyFinding:
    id: str
    segment_id: str
    segment_index: int
    start_char: int
    end_char: int
    start_ms: int
    end_ms: int
    kind: str
    category: str
    severity: str
    confidence: float
    preview: str
    timing_source: str


_PII_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "email_address",
        "high",
        re.compile(r"(?<![\w.+-])[\w.+-]+@(?:[\w-]+\.)+[A-Za-z]{2,63}(?![\w.-])"),
    ),
    (
        "us_social_security_number",
        "critical",
        re.compile(r"(?<!\d)(?!000|666|9\d\d)\d{3}[- ]?\d{2}[- ]?\d{4}(?!\d)"),
    ),
    (
        "phone_number",
        "high",
        re.compile(
            r"(?<!\d)(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]\d{3}[-.\s]\d{4}(?!\d)"
        ),
    ),
    (
        "ip_address",
        "medium",
        re.compile(
            r"(?<![\d.])(?:25[0-5]|2[0-4]\d|1?\d?\d)"
            r"(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3}(?![\d.])"
        ),
    ),
    (
        "payment_card_number",
        "critical",
        re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)"),
    ),
)

_PROFANITY = (
    "asshole",
    "bastard",
    "bitch",
    "damn",
    "fuck",
    "shit",
)

_SENSITIVE_TOPICS: dict[str, tuple[str, tuple[str, ...]]] = {
    "medical_health": (
        "high",
        (
            "cancer",
            "diagnosis",
            "hiv",
            "mental health",
            "pregnant",
            "prescription",
            "therapy",
        ),
    ),
    "financial_distress": (
        "high",
        ("bankruptcy", "debt collection", "foreclosure", "tax return"),
    ),
    "legal_privilege": (
        "high",
        ("attorney-client", "criminal charge", "lawsuit", "legal settlement"),
    ),
    "sexual_content": (
        "high",
        ("intimate image", "pornography", "sexual assault"),
    ),
    "violence_or_self_harm": (
        "critical",
        ("abuse", "murder", "self-harm", "suicide", "weapon"),
    ),
    "substance_use": (
        "high",
        ("addiction", "cocaine", "heroin", "overdose"),
    ),
}


def _luhn_valid(value: str) -> bool:
    digits = [int(char) for char in value if char.isdigit()]
    if not 13 <= len(digits) <= 19 or len(set(digits)) == 1:
        return False
    total = 0
    parity = len(digits) % 2
    for index, digit in enumerate(digits):
        if index % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def transcript_fingerprint(segments: list[dict[str, Any]]) -> str:
    canonical = [
        {
            "id": str(segment["id"]),
            "start_ms": int(segment["start_ms"]),
            "end_ms": int(segment["end_ms"]),
            "speaker": str(segment.get("speaker") or ""),
            "text": str(segment.get("text") or ""),
            "words": list(segment.get("words") or []),
        }
        for segment in segments
    ]
    encoded = json.dumps(
        canonical,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def normalize_params(params: dict | None) -> dict[str, Any]:
    values = dict(params or {})
    allowed = {"detect_pii", "detect_profanity", "detect_sensitive_topics", "minimum_severity"}
    unknown = sorted(set(values) - allowed)
    if unknown:
        raise ValueError(f"unknown transcript safety parameter(s): {', '.join(unknown)}")
    normalized: dict[str, Any] = {}
    for name in ("detect_pii", "detect_profanity", "detect_sensitive_topics"):
        value = values.get(name, True)
        if not isinstance(value, bool):
            raise ValueError(f"{name} must be a boolean")
        normalized[name] = value
    minimum = str(values.get("minimum_severity", "low")).strip().lower()
    if minimum not in SEVERITIES:
        raise ValueError("minimum_severity must be low, medium, high, or critical")
    if not any(normalized.values()):
        raise ValueError("at least one transcript safety detector must be enabled")
    normalized["minimum_severity"] = minimum
    return normalized


def _word_char_spans(text: str, words: list[dict]) -> list[tuple[int, int, int, int]]:
    spans: list[tuple[int, int, int, int]] = []
    cursor = 0
    folded = text.casefold()
    for word in words:
        token = str(word.get("text") or "").strip()
        token = token.strip(string.punctuation + "“”‘’")
        if not token:
            continue
        start = folded.find(token.casefold(), cursor)
        if start < 0:
            continue
        end = start + len(token)
        try:
            start_ms = int(word["start_ms"])
            end_ms = int(word["end_ms"])
        except (KeyError, TypeError, ValueError):
            continue
        if end_ms <= start_ms:
            continue
        spans.append((start, end, start_ms, end_ms))
        cursor = end
    return spans


def _finding_time(
    segment: dict[str, Any],
    start_char: int,
    end_char: int,
) -> tuple[int, int, str]:
    words = _word_char_spans(
        str(segment.get("text") or ""),
        list(segment.get("words") or []),
    )
    overlapping = [
        span for span in words if span[0] < end_char and span[1] > start_char
    ]
    if overlapping:
        return (
            min(span[2] for span in overlapping),
            max(span[3] for span in overlapping),
            "word_timestamps",
        )
    return int(segment["start_ms"]), int(segment["end_ms"]), "segment_bounds"


def _finding(
    *,
    fingerprint: str,
    segment: dict[str, Any],
    segment_index: int,
    start_char: int,
    end_char: int,
    kind: str,
    category: str,
    severity: str,
    confidence: float,
) -> TranscriptSafetyFinding:
    segment_id = str(segment["id"])
    material = (
        f"{fingerprint}:{segment_id}:{kind}:{category}:{start_char}:{end_char}"
    )
    finding_id = "tsf_" + hashlib.sha256(material.encode()).hexdigest()[:24]
    start_ms, end_ms, timing_source = _finding_time(segment, start_char, end_char)
    return TranscriptSafetyFinding(
        id=finding_id,
        segment_id=segment_id,
        segment_index=segment_index,
        start_char=start_char,
        end_char=end_char,
        start_ms=start_ms,
        end_ms=end_ms,
        kind=kind,
        category=category,
        severity=severity,
        confidence=confidence,
        preview=f"[{category.replace('_', ' ').upper()}]",
        timing_source=timing_source,
    )


def detect_findings(
    segments: list[dict[str, Any]],
    params: dict | None = None,
) -> list[TranscriptSafetyFinding]:
    normalized = normalize_params(params)
    fingerprint = transcript_fingerprint(segments)
    findings: list[TranscriptSafetyFinding] = []
    minimum = _SEVERITY_ORDER[normalized["minimum_severity"]]
    for segment_index, segment in enumerate(segments):
        text = str(segment.get("text") or "")
        if not text:
            continue
        if normalized["detect_pii"]:
            for category, severity, pattern in _PII_PATTERNS:
                if _SEVERITY_ORDER[severity] < minimum:
                    continue
                for match in pattern.finditer(text):
                    if category == "payment_card_number" and not _luhn_valid(match.group()):
                        continue
                    findings.append(
                        _finding(
                            fingerprint=fingerprint,
                            segment=segment,
                            segment_index=segment_index,
                            start_char=match.start(),
                            end_char=match.end(),
                            kind="pii",
                            category=category,
                            severity=severity,
                            confidence=1.0,
                        )
                    )
        if normalized["detect_profanity"] and minimum <= _SEVERITY_ORDER["medium"]:
            profanity_pattern = re.compile(
                r"\b(?:" + "|".join(map(re.escape, _PROFANITY)) + r")\b",
                re.IGNORECASE,
            )
            for match in profanity_pattern.finditer(text):
                findings.append(
                    _finding(
                        fingerprint=fingerprint,
                        segment=segment,
                        segment_index=segment_index,
                        start_char=match.start(),
                        end_char=match.end(),
                        kind="profanity",
                        category="profanity",
                        severity="medium",
                        confidence=1.0,
                    )
                )
        if normalized["detect_sensitive_topics"]:
            for category, (severity, phrases) in _SENSITIVE_TOPICS.items():
                if _SEVERITY_ORDER[severity] < minimum:
                    continue
                pattern = re.compile(
                    r"\b(?:" + "|".join(map(re.escape, phrases)) + r")\b",
                    re.IGNORECASE,
                )
                for match in pattern.finditer(text):
                    findings.append(
                        _finding(
                            fingerprint=fingerprint,
                            segment=segment,
                            segment_index=segment_index,
                            start_char=match.start(),
                            end_char=match.end(),
                            kind="sensitive_topic",
                            category=category,
                            severity=severity,
                            confidence=0.8,
                        )
                    )
    return normalize_findings(findings, segments=segments)


def normalize_findings(
    findings: list[TranscriptSafetyFinding],
    *,
    segments: list[dict[str, Any]],
) -> list[TranscriptSafetyFinding]:
    segment_by_id = {str(segment["id"]): segment for segment in segments}
    seen: set[str] = set()
    normalized: list[TranscriptSafetyFinding] = []
    for finding in findings:
        segment = segment_by_id.get(str(finding.segment_id))
        if segment is None:
            raise ValueError("finding references an unknown transcript segment")
        text = str(segment.get("text") or "")
        if (
            finding.kind not in KINDS
            or finding.severity not in SEVERITIES
            or not finding.category
            or not 0 <= finding.start_char < finding.end_char <= len(text)
            or not int(segment["start_ms"])
            <= finding.start_ms
            < finding.end_ms
            <= int(segment["end_ms"])
            or isinstance(finding.confidence, bool)
            or not math.isfinite(float(finding.confidence))
            or not 0 <= float(finding.confidence) <= 1
        ):
            raise ValueError("provider emitted invalid transcript safety evidence")
        if finding.id in seen:
            raise ValueError("provider emitted duplicate transcript safety finding IDs")
        seen.add(finding.id)
        normalized.append(finding)
    return sorted(
        normalized,
        key=lambda row: (
            row.segment_index,
            row.start_char,
            row.end_char,
            row.kind,
            row.category,
            row.id,
        ),
    )


def analysis_payload(
    *,
    media_file_id: str,
    revision_id: str,
    segments: list[dict[str, Any]],
    findings: list[TranscriptSafetyFinding],
    provider: dict[str, str],
    parameters: dict[str, Any],
) -> dict[str, Any]:
    by_kind = Counter(finding.kind for finding in findings)
    by_category = Counter(finding.category for finding in findings)
    return {
        "schema": SCHEMA,
        "media_file_id": media_file_id,
        "revision_id": revision_id,
        "transcript_fingerprint": transcript_fingerprint(segments),
        "provider": provider,
        "parameters": parameters,
        "summary": {
            "finding_count": len(findings),
            "by_kind": dict(sorted(by_kind.items())),
            "by_category": dict(sorted(by_category.items())),
        },
        "findings": [asdict(finding) for finding in findings],
    }


def _merge_selected_ranges(
    findings: list[dict[str, Any]],
    *,
    replacement_style: str,
) -> list[dict[str, Any]]:
    ordered = sorted(findings, key=lambda row: (row["start_char"], row["end_char"]))
    merged: list[dict[str, Any]] = []
    for finding in ordered:
        if merged and finding["start_char"] <= merged[-1]["end_char"]:
            current = merged[-1]
            current["end_char"] = max(current["end_char"], finding["end_char"])
            current["finding_ids"].append(finding["id"])
            current["categories"].add(finding["category"])
            current["kinds"].add(finding["kind"])
            current["start_ms"] = min(current["start_ms"], finding["start_ms"])
            current["end_ms"] = max(current["end_ms"], finding["end_ms"])
            continue
        merged.append(
            {
                "start_char": finding["start_char"],
                "end_char": finding["end_char"],
                "finding_ids": [finding["id"]],
                "categories": {finding["category"]},
                "kinds": {finding["kind"]},
                "start_ms": finding["start_ms"],
                "end_ms": finding["end_ms"],
            }
        )
    for item in merged:
        categories = sorted(item["categories"])
        item["categories"] = categories
        item["kinds"] = sorted(item["kinds"])
        item["replacement"] = (
            "[REDACTED]"
            if replacement_style == "generic"
            else "[REDACTED: " + " / ".join(
                category.replace("_", " ").upper() for category in categories
            ) + "]"
        )
    return merged


_IDENTIFYING_METADATA_FIELDS = (
    "speaker_id",
    "speaker_identity_id",
    "identity_id",
    "global_speaker_id",
)


def redact_transcript(
    *,
    segments: list[dict[str, Any]],
    analysis: dict[str, Any],
    selected_finding_ids: list[str],
    replacement_style: str,
    allow_remaining_findings: bool,
    redact_metadata: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if analysis.get("schema") != SCHEMA:
        raise ValueError("unsupported transcript safety analysis schema")
    if analysis.get("transcript_fingerprint") != transcript_fingerprint(segments):
        raise ValueError("transcript changed after safety analysis; analyze it again")
    if replacement_style not in {"generic", "category"}:
        raise ValueError("replacement_style must be generic or category")
    selected_ids = list(dict.fromkeys(selected_finding_ids))
    if not selected_ids:
        raise ValueError("select at least one finding to redact")
    findings = list(analysis.get("findings") or [])
    by_id = {str(finding.get("id")): finding for finding in findings}
    if len(by_id) != len(findings) or any(value not in by_id for value in selected_ids):
        raise ValueError("selected findings are missing or duplicated in the analysis")
    remaining = sorted(set(by_id) - set(selected_ids))
    if remaining and not allow_remaining_findings:
        raise ValueError(
            "unselected findings remain; select all or explicitly acknowledge remaining findings"
        )
    selected_by_segment: dict[str, list[dict[str, Any]]] = {}
    for finding_id in selected_ids:
        finding = by_id[finding_id]
        selected_by_segment.setdefault(str(finding["segment_id"]), []).append(finding)

    # Deterministic speaker anonymization (first-seen order) when metadata is redacted, so
    # conversational structure is preserved without disclosing who each speaker is.
    speaker_labels: dict[str, str] = {}

    def _anonymized_speaker(value: Any) -> str:
        key = str(value or "").strip()
        if not key:
            return ""
        if key not in speaker_labels:
            speaker_labels[key] = f"Speaker {len(speaker_labels) + 1}"
        return speaker_labels[key]

    output_segments: list[dict[str, Any]] = []
    manifest_rows: list[dict[str, Any]] = []
    for segment in segments:
        output = dict(segment)
        output["words"] = list(segment.get("words") or [])
        ranges = _merge_selected_ranges(
            selected_by_segment.get(str(segment["id"]), []),
            replacement_style=replacement_style,
        )
        text = str(segment.get("text") or "")
        for item in reversed(ranges):
            text = (
                text[: item["start_char"]]
                + item["replacement"]
                + text[item["end_char"] :]
            )
        output["text"] = text
        output["words"] = []
        if redact_metadata:
            if "speaker" in output:
                output["speaker"] = _anonymized_speaker(output.get("speaker"))
            for field in _IDENTIFYING_METADATA_FIELDS:
                output.pop(field, None)
        output_segments.append(output)
        for item in ranges:
            manifest_rows.append({"segment_id": str(segment["id"]), **item})
    return output_segments, {
        "selected_finding_ids": selected_ids,
        "selected_finding_count": len(selected_ids),
        "remaining_finding_ids": remaining,
        "remaining_finding_count": len(remaining),
        "replacement_style": replacement_style,
        "redactions": manifest_rows,
        "word_timestamps_removed": True,
        "metadata_redacted": redact_metadata,
        "speakers_anonymized": len(speaker_labels) if redact_metadata else 0,
    }
