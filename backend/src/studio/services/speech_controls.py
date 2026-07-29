"""Provider-aware speech controls and provenance.

Studio exposes a stable, provider-neutral request shape. Engines declare how
each control is implemented so a render never mistakes prompt-guided behavior
for a deterministic native parameter.
"""

from __future__ import annotations

import hashlib
from copy import deepcopy

SCHEMA = "identity-media-studio.speech-controls.v1"

EMOTIONS = (
    "neutral",
    "calm",
    "warm",
    "joyful",
    "empathetic",
    "serious",
    "excited",
    "sad",
    "angry",
)
STYLES = (
    "conversational",
    "narration",
    "documentary",
    "commercial",
    "news",
    "audiobook",
    "character",
    "meditation",
)
INTONATIONS = ("flat", "restrained", "natural", "expressive", "dramatic")
TONES = ("neutral", "soft", "warm", "bright", "dark", "authoritative")

OPENAI_CAPABILITIES = {
    "schema": SCHEMA,
    "provider": "openai-tts",
    "model": "gpt-4o-mini-tts",
    "controls": {
        "pace": {
            "mode": "native",
            "provider_parameter": "speed",
            "minimum": 0.25,
            "maximum": 4.0,
            "default": 1.0,
        },
        "emotion": {
            "mode": "instruction_guided",
            "options": list(EMOTIONS),
        },
        "style": {
            "mode": "instruction_guided",
            "options": list(STYLES),
        },
        "intonation": {
            "mode": "instruction_guided",
            "options": list(INTONATIONS),
        },
        "tone": {
            "mode": "instruction_guided",
            "options": list(TONES),
        },
        "custom_instructions": {
            "mode": "instruction_guided",
            "maximum_characters": 1_000,
        },
        "pronunciation": {
            "mode": "studio_dictionary_aliases",
            "provider_phoneme_alphabets": [],
        },
    },
    "guidance": (
        "Pace is sent as the provider's native speed parameter. Emotion, style, "
        "intonation, tone, and custom delivery direction are instruction-guided "
        "and may vary between generations."
    ),
}

_ALLOWED = {"pace", "emotion", "style", "intonation", "tone"}


class SpeechControlError(ValueError):
    pass


def normalize_request(raw: dict | None) -> dict:
    values = dict(raw or {})
    unknown = sorted(set(values) - _ALLOWED)
    if unknown:
        raise SpeechControlError(f"unknown speech control(s): {', '.join(unknown)}")

    normalized: dict = {}
    if values.get("pace") is not None:
        pace = values["pace"]
        if isinstance(pace, bool):
            raise SpeechControlError("pace must be a number from 0.25 to 4.0")
        try:
            pace = float(pace)
        except (TypeError, ValueError):
            raise SpeechControlError("pace must be a number from 0.25 to 4.0") from None
        if not 0.25 <= pace <= 4.0:
            raise SpeechControlError("pace must be a number from 0.25 to 4.0")
        normalized["pace"] = pace

    for key, options in (
        ("emotion", EMOTIONS),
        ("style", STYLES),
        ("intonation", INTONATIONS),
        ("tone", TONES),
    ):
        value = values.get(key)
        if value is None or str(value).strip() == "":
            continue
        value = str(value).strip().lower()
        if value not in options:
            raise SpeechControlError(
                f"{key} must be one of: {', '.join(options)}"
            )
        normalized[key] = value
    return normalized


def public_capabilities(engine) -> dict:
    capabilities = deepcopy(getattr(engine, "speech_control_capabilities", {}) or {})
    if not capabilities:
        return {
            "schema": SCHEMA,
            "provider": getattr(engine, "id", "unknown"),
            "model": getattr(engine, "version", "unknown"),
            "controls": {},
            "guidance": "This provider has not declared structured speech controls.",
        }
    return capabilities


def resolve(
    request: dict | None,
    *,
    custom_instructions: str,
    engine,
) -> dict:
    requested = normalize_request(request)
    custom = str(custom_instructions or "").strip()
    if len(custom) > 1_000:
        raise SpeechControlError("custom instructions cannot exceed 1,000 characters")

    capabilities = public_capabilities(engine)
    supported = dict(capabilities.get("controls") or {})
    applied: dict = {}
    unapplied: list[dict] = []
    provider_parameters: dict = {}
    instruction_parts: list[str] = []

    pace = requested.get("pace")
    if pace is not None:
        capability = supported.get("pace")
        if capability and capability.get("mode") == "native":
            parameter = str(capability.get("provider_parameter") or "speed")
            provider_parameters[parameter] = pace
            applied["pace"] = {
                "mode": "native",
                "provider_parameter": parameter,
                "value": pace,
            }
        else:
            unapplied.append({"control": "pace", "reason": "provider does not support pace"})

    phrases = {
        "emotion": lambda value: f"Use a {value} emotional delivery.",
        "style": lambda value: f"Use a {value} speaking style.",
        "intonation": lambda value: f"Use {value} intonation.",
        "tone": lambda value: f"Use the {value} tone.",
    }
    for key in ("emotion", "style", "intonation", "tone"):
        value = requested.get(key)
        if value is None:
            continue
        capability = supported.get(key)
        if capability and capability.get("mode") == "instruction_guided":
            instruction_parts.append(phrases[key](value))
            applied[key] = {
                "mode": "instruction_guided",
                "value": value,
                "deterministic": False,
            }
        else:
            unapplied.append(
                {"control": key, "reason": f"provider does not support {key}"}
            )

    if custom:
        capability = supported.get("custom_instructions")
        if capability and capability.get("mode") == "instruction_guided":
            instruction_parts.append(custom)
            applied["custom_instructions"] = {
                "mode": "instruction_guided",
                "sha256": hashlib.sha256(custom.encode()).hexdigest(),
                "deterministic": False,
            }
        else:
            unapplied.append(
                {
                    "control": "custom_instructions",
                    "reason": "provider does not support delivery instructions",
                }
            )

    compiled = " ".join(part.strip() for part in instruction_parts if part.strip())
    if compiled:
        provider_parameters["instructions"] = compiled
    return {
        "schema": SCHEMA,
        "provider": {
            "id": getattr(engine, "id", "unknown"),
            "version": getattr(engine, "version", "unknown"),
        },
        "requested": {
            **requested,
            "custom_instructions": custom or None,
        },
        "applied": applied,
        "unapplied": unapplied,
        "provider_parameters": provider_parameters,
        "compiled_instructions": compiled or None,
        "compiled_instructions_sha256": (
            hashlib.sha256(compiled.encode()).hexdigest() if compiled else None
        ),
        "capability_modes": {
            key: value.get("mode")
            for key, value in supported.items()
            if isinstance(value, dict)
        },
    }


def require_supported(resolution: dict) -> None:
    unapplied = list(resolution.get("unapplied") or [])
    if unapplied:
        summary = "; ".join(
            f"{item.get('control')}: {item.get('reason')}" for item in unapplied
        )
        raise SpeechControlError(f"selected speech provider cannot apply controls: {summary}")
