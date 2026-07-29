"""Validated project pipeline settings shared by API and job handlers."""

from typing import Literal

from pydantic import BaseModel, Field, model_validator


class ProjectPipelineSettings(BaseModel):
    isolate_vocals: bool = False
    detect_overlaps: bool = True
    channel_mode: Literal["auto", "mixdown", "per_channel"] = "auto"
    transcribe: bool = True
    force_alignment: bool = False
    speaker_count: int | None = Field(default=None, ge=1, le=100)
    language: str | None = Field(
        default=None,
        min_length=2,
        max_length=16,
        pattern=r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$",
    )

    @model_validator(mode="after")
    def alignment_requires_transcription(self):
        if self.force_alignment and not self.transcribe:
            raise ValueError("forced alignment requires transcription")
        return self
