"""Job type → handler dispatch table."""

from collections.abc import Awaitable, Callable

from studio.db.models import JobType
from studio.jobs.context import JobContext
from studio.jobs.handlers.diarize import handle_diarize, handle_diarize_transcribe
from studio.jobs.handlers.export import handle_export_speakers
from studio.jobs.handlers.ingest import handle_ingest
from studio.jobs.handlers.match import handle_match_speakers
from studio.jobs.handlers.replace import handle_replace_voice
from studio.jobs.handlers.separate import handle_separate
from studio.jobs.handlers.train_voice import handle_train_voice
from studio.jobs.handlers.transcribe import handle_transcribe
from studio.jobs.handlers.voice_lab import handle_voice_lab

Handler = Callable[[JobContext], Awaitable[None]]

HANDLERS: dict[JobType, Handler] = {
    JobType.INGEST: handle_ingest,
    JobType.SEPARATE: handle_separate,
    JobType.DIARIZE: handle_diarize,
    JobType.DIARIZE_TRANSCRIBE: handle_diarize_transcribe,
    JobType.TRANSCRIBE: handle_transcribe,
    JobType.MATCH_SPEAKERS: handle_match_speakers,
    JobType.EXPORT_SPEAKERS: handle_export_speakers,
    JobType.REPLACE_VOICE: handle_replace_voice,
    JobType.TRAIN_VOICE: handle_train_voice,
    JobType.VOICE_LAB: handle_voice_lab,
}
