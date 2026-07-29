"""Immutable built-in project starting points."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime

TEMPLATE_VERSION = 1
PIPELINE_DEFAULTS = {
    "isolate_vocals": False,
    "detect_overlaps": True,
    "channel_mode": "auto",
    # Matches ProjectPipelineSettings.transcribe: a first processing run should
    # produce a transcript unless a template deliberately opts out (archive).
    "transcribe": True,
    "force_alignment": False,
    "speaker_count": None,
    "language": None,
}

_TEMPLATES: tuple[dict, ...] = (
    {
        "id": "general_media",
        "name": "General media",
        "description": "A neutral catalog for mixed audio, photo, and video work.",
        "recommended_media": ["audio", "video", "image", "document"],
        "pipeline": {
            "isolate_vocals": False,
            # The default template must produce the artifact new users expect
            # from their first run: a transcript. Archive stays opt-in.
            "transcribe": True,
            "speaker_count": None,
            "language": None,
        },
        "workflow_name": None,
        "workflow_description": "",
        "workflow_steps": [],
        "review_focus": ["identity", "provenance"],
        "output_intents": ["catalog", "review", "archive"],
    },
    {
        "id": "interview",
        "name": "Interview",
        "description": "Two-person spoken-word review with transcript and identity matching.",
        "recommended_media": ["audio", "video"],
        "pipeline": {
            "isolate_vocals": False,
            "transcribe": True,
            "speaker_count": 2,
            "language": None,
        },
        "workflow_name": "Interview understanding",
        "workflow_description": "Create an attributed transcript, then refresh recurring speakers.",
        "workflow_steps": [
            {
                "key": "diarize_transcribe",
                "name": "Diarize and transcribe interview",
                "action": "process_media",
                "preset": "diarize_transcribe",
                "params": {"num_speakers": 2},
                "continue_on_error": False,
            },
            {
                "key": "match_speakers",
                "name": "Match recurring speakers",
                "action": "process_project",
                "preset": "match_speakers",
                "params": {},
                "continue_on_error": True,
            },
        ],
        "review_focus": ["transcript", "speaker_identity", "quote_clearance"],
        "output_intents": ["selects", "captions", "social"],
    },
    {
        "id": "podcast",
        "name": "Podcast",
        "description": "Voice isolation, speaker-attributed transcript, and reusable speaker matches.",
        "recommended_media": ["audio", "video"],
        "pipeline": {
            "isolate_vocals": True,
            "transcribe": True,
            "speaker_count": None,
            "language": None,
        },
        "workflow_name": "Podcast production",
        "workflow_description": "Isolate voices, transcribe speakers, and refresh identity matches.",
        "workflow_steps": [
            {
                "key": "isolate",
                "name": "Isolate voices",
                "action": "process_media",
                "preset": "isolate",
                "params": {},
                "continue_on_error": True,
            },
            {
                "key": "diarize_transcribe",
                "name": "Diarize and transcribe episode",
                "action": "process_media",
                "preset": "diarize_transcribe",
                "params": {},
                "continue_on_error": False,
            },
            {
                "key": "match_speakers",
                "name": "Match recurring guests",
                "action": "process_project",
                "preset": "match_speakers",
                "params": {},
                "continue_on_error": True,
            },
        ],
        "review_focus": ["transcript", "speaker_identity", "audio_quality"],
        "output_intents": ["episode", "clips", "captions"],
    },
    {
        "id": "archive",
        "name": "Archive",
        "description": "Preservation-first description and identity discovery for historical recordings.",
        "recommended_media": ["audio", "video"],
        "pipeline": {
            "isolate_vocals": False,
            "transcribe": True,
            "speaker_count": None,
            "language": None,
        },
        "workflow_name": "Archive description",
        "workflow_description": "Transcribe source recordings and find recurring speakers.",
        "workflow_steps": [
            {
                "key": "diarize_transcribe",
                "name": "Describe spoken record",
                "action": "process_media",
                "preset": "diarize_transcribe",
                "params": {},
                "continue_on_error": False,
            },
            {
                "key": "match_speakers",
                "name": "Find recurring speakers",
                "action": "process_project",
                "preset": "match_speakers",
                "params": {},
                "continue_on_error": True,
            },
        ],
        "review_focus": ["provenance", "identity", "metadata"],
        "output_intents": ["archive", "finding_aid", "access_copy"],
    },
    {
        "id": "casting",
        "name": "Casting",
        "description": "Human-reviewed visual identity organization for controlled casting media.",
        "recommended_media": ["image"],
        "pipeline": {
            "isolate_vocals": False,
            "transcribe": False,
            "speaker_count": None,
            "language": None,
        },
        "workflow_name": "Casting photo review",
        "workflow_description": "Detect anonymous faces for deliberate reviewer organization.",
        "workflow_steps": [
            {
                "key": "analyze_faces",
                "name": "Analyze photo faces",
                "action": "process_media",
                "preset": "analyze_faces",
                "params": {},
                "continue_on_error": False,
            }
        ],
        "review_focus": ["identity", "selection"],
        "output_intents": ["contact_sheet", "selects", "restricted_share"],
    },
    {
        "id": "localization",
        "name": "Localization",
        "description": "Source-language transcript and caption preparation for localization.",
        "recommended_media": ["audio", "video", "caption"],
        "pipeline": {
            "isolate_vocals": False,
            "transcribe": True,
            "speaker_count": None,
            "language": "en",
        },
        "workflow_name": "Localization source transcript",
        "workflow_description": "Create the source transcript used for caption and dubbing review.",
        "workflow_steps": [
            {
                "key": "transcribe",
                "name": "Transcribe source language",
                "action": "process_media",
                "preset": "transcribe",
                "params": {"language": "en"},
                "continue_on_error": False,
            }
        ],
        "review_focus": ["transcript", "caption_qa", "voice_quality"],
        "output_intents": ["captions", "translation", "dubbing"],
    },
    {
        "id": "brand_talent",
        "name": "Brand / talent",
        "description": "Cross-modal campaign media with talent and brand review.",
        "recommended_media": ["audio", "video", "image"],
        "pipeline": {
            "isolate_vocals": False,
            "transcribe": True,
            "speaker_count": None,
            "language": None,
        },
        "workflow_name": None,
        "workflow_description": "",
        "workflow_steps": [],
        "review_focus": ["brand_review", "identity", "render_quality"],
        "output_intents": ["campaign", "social", "restricted_share"],
    },
)

_BY_ID = {template["id"]: template for template in _TEMPLATES}


def list_templates() -> list[dict]:
    return [
        {"version": TEMPLATE_VERSION, **deepcopy(template)}
        for template in _TEMPLATES
    ]


def get_template(template_id: str) -> dict:
    try:
        template = _BY_ID[template_id]
    except KeyError:
        raise ValueError(f"unknown project template {template_id!r}") from None
    return {"version": TEMPLATE_VERSION, **deepcopy(template)}


def project_settings(template: dict, *, actor: str) -> dict:
    return {
        "pipeline": {**PIPELINE_DEFAULTS, **deepcopy(template["pipeline"])},
        "template": {
            "id": template["id"],
            "version": template["version"],
            "applied_by": actor,
            "applied_at": datetime.now(UTC).isoformat(),
        },
        "review_focus": list(template["review_focus"]),
        "output_intents": list(template["output_intents"]),
    }
