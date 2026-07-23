"""Deterministic, dependency-free engine doubles used only by the test suite."""

import shutil
from pathlib import Path

import numpy as np
import soundfile as sf

from studio.db.models import EMBEDDING_DIM
from studio.engines.base import (
    AsrEngine,
    DiarizationEngine,
    EmbeddingEngine,
    FusedDiarizeTranscribeEngine,
    Secrets,
    SegmentDraft,
    SeparationEngine,
    VcEngine,
    VoiceProfileData,
)


def _duration_ms(wav: Path) -> int:
    with sf.SoundFile(str(wav)) as f:
        return int(f.frames / f.samplerate * 1000)


def _stub_segments(wav: Path, params: dict) -> list[SegmentDraft]:
    seg_ms = int(params.get("stub_segment_ms", 2000))
    speakers = int(params.get("stub_speakers", 2))
    total = _duration_ms(wav)
    out = []
    for i, start in enumerate(range(0, total, seg_ms)):
        end = min(start + seg_ms, total)
        if end - start < 100:
            break
        out.append(SegmentDraft(start, end, f"SPEAKER_{i % speakers:02d}", confidence=0.9))
    return out


class StubSeparation(SeparationEngine):
    id = "stub-separation"
    display_name = "Stub separation"

    def separate(self, wav: Path, out_dir: Path, params: dict, secrets: Secrets) -> dict[str, Path]:
        vocals = out_dir / "vocals.wav"
        instrumental = out_dir / "instrumental.wav"
        shutil.copyfile(wav, vocals)
        data, sr = sf.read(str(wav), dtype="float32", always_2d=True)
        sf.write(str(instrumental), np.zeros_like(data), sr, subtype="PCM_16")
        return {"vocals": vocals, "instrumental": instrumental}


class StubDiarization(DiarizationEngine):
    id = "stub-diarization"
    display_name = "Stub diarization"

    def diarize(self, wav: Path, params: dict, secrets: Secrets) -> list[SegmentDraft]:
        return _stub_segments(wav, params)


class StubAsr(AsrEngine):
    id = "stub-asr"
    display_name = "Stub transcription"

    def transcribe(
        self, wav: Path, segments: list[SegmentDraft], params: dict, secrets: Secrets
    ) -> list[SegmentDraft]:
        if not segments:
            segments = _stub_segments(wav, params)
        for i, seg in enumerate(segments):
            seg.text = f"stub transcript segment {i}"
        return segments


class StubFused(FusedDiarizeTranscribeEngine):
    id = "stub-diarize-transcribe"
    display_name = "Stub diarize+transcribe"

    def diarize_transcribe(self, wav: Path, params: dict, secrets: Secrets) -> list[SegmentDraft]:
        segments = _stub_segments(wav, params)
        for i, seg in enumerate(segments):
            seg.text = f"stub fused segment {i}"
        return segments


class StubEmbedding(EmbeddingEngine):
    id = "stub-embedding"
    display_name = "Stub embeddings"

    def embed_spans(
        self, wav: Path, spans_ms: list[tuple[int, int]], params: dict, secrets: Secrets
    ) -> np.ndarray | None:
        if not spans_ms:
            return None
        data, sr = sf.read(str(wav), dtype="float32", always_2d=True)
        mono = data.mean(axis=1)
        parts = []
        for start_ms, end_ms in spans_ms:
            a, b = int(start_ms / 1000 * sr), int(end_ms / 1000 * sr)
            parts.append(mono[a:b])
        joined = np.concatenate(parts) if parts else np.zeros(1, dtype=np.float32)
        bucket = round(float(np.abs(joined).mean()) / 0.05)
        vec = np.zeros(EMBEDDING_DIM, dtype=np.float32)
        vec[bucket % EMBEDDING_DIM] = 1.0
        return vec


class StubVc(VcEngine):
    id = "stub-vc"
    display_name = "Stub voice conversion"

    def convert(
        self, src_wav: Path, out_wav: Path, profile: VoiceProfileData, params: dict, secrets: Secrets
    ) -> None:
        data, sr = sf.read(str(src_wav), dtype="float32", always_2d=True)
        gain = float(params.get("stub_gain", 0.5))
        sf.write(str(out_wav), np.clip(data * gain, -1.0, 1.0), sr, subtype="PCM_16")
