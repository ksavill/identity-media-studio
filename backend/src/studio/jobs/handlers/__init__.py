"""Job type → handler dispatch table."""

from collections.abc import Awaitable, Callable

from studio.db.models import JobType
from studio.jobs.context import JobContext
from studio.jobs.handlers.appearance_reel import handle_render_appearance_reel
from studio.jobs.handlers.audio_events import handle_analyze_audio_events
from studio.jobs.handlers.diarize import handle_diarize, handle_diarize_transcribe
from studio.jobs.handlers.dubbing import handle_dubbing
from studio.jobs.handlers.editor import handle_render_sequence
from studio.jobs.handlers.export import handle_export_speakers
from studio.jobs.handlers.face_replacement import handle_face_replacement
from studio.jobs.handlers.ingest import handle_ingest
from studio.jobs.handlers.match import handle_match_speakers
from studio.jobs.handlers.model_cache import handle_prewarm_model
from studio.jobs.handlers.normalize_audio import handle_normalize_audio
from studio.jobs.handlers.photo import handle_analyze_photo, handle_redact_photo
from studio.jobs.handlers.replace import handle_replace_voice
from studio.jobs.handlers.restore_audio import handle_restore_audio
from studio.jobs.handlers.semantic_search import handle_index_semantic_search
from studio.jobs.handlers.separate import handle_separate
from studio.jobs.handlers.train_voice import handle_train_voice
from studio.jobs.handlers.transcribe import handle_transcribe
from studio.jobs.handlers.transcript_safety import (
    handle_analyze_transcript_safety,
    handle_redact_transcript,
)
from studio.jobs.handlers.translate_transcript import handle_translate_transcript
from studio.jobs.handlers.video import handle_analyze_video, handle_redact_video
from studio.jobs.handlers.voice_lab import handle_voice_lab
from studio.jobs.handlers.voice_training_data import (
    handle_analyze_voice_training_data,
    handle_build_voice_reference,
)

Handler = Callable[[JobContext], Awaitable[None]]

HANDLERS: dict[JobType, Handler] = {
    JobType.INGEST: handle_ingest,
    JobType.SEPARATE: handle_separate,
    JobType.DIARIZE: handle_diarize,
    JobType.DIARIZE_TRANSCRIBE: handle_diarize_transcribe,
    JobType.TRANSCRIBE: handle_transcribe,
    JobType.RESTORE_AUDIO: handle_restore_audio,
    JobType.NORMALIZE_AUDIO: handle_normalize_audio,
    JobType.ANALYZE_AUDIO_EVENTS: handle_analyze_audio_events,
    JobType.ANALYZE_TRANSCRIPT_SAFETY: handle_analyze_transcript_safety,
    JobType.REDACT_TRANSCRIPT: handle_redact_transcript,
    JobType.TRANSLATE_TRANSCRIPT: handle_translate_transcript,
    JobType.DUB_MEDIA: handle_dubbing,
    JobType.ANALYZE_VOICE_TRAINING_DATA: handle_analyze_voice_training_data,
    JobType.BUILD_VOICE_REFERENCE: handle_build_voice_reference,
    JobType.MATCH_SPEAKERS: handle_match_speakers,
    JobType.INDEX_SEMANTIC_SEARCH: handle_index_semantic_search,
    JobType.EXPORT_SPEAKERS: handle_export_speakers,
    JobType.REPLACE_VOICE: handle_replace_voice,
    JobType.TRAIN_VOICE: handle_train_voice,
    JobType.VOICE_LAB: handle_voice_lab,
    JobType.ANALYZE_PHOTO: handle_analyze_photo,
    JobType.REDACT_PHOTO: handle_redact_photo,
    JobType.ANALYZE_VIDEO: handle_analyze_video,
    JobType.RENDER_SEQUENCE: handle_render_sequence,
    JobType.RENDER_APPEARANCE_REEL: handle_render_appearance_reel,
    JobType.FACE_REPLACEMENT: handle_face_replacement,
    JobType.REDACT_VIDEO: handle_redact_video,
    JobType.PREWARM_MODEL: handle_prewarm_model,
}
