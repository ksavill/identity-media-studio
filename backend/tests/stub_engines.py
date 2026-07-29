"""Deterministic, dependency-free engine doubles used only by the test suite."""

import hashlib
import shutil
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf

from studio.db.models import EMBEDDING_DIM
from studio.engines.base import (
    RELEASE_CONFORMANCE,
    AlignmentEngine,
    AsrEngine,
    AudioEventDraft,
    AudioEventEngine,
    DetectionDraft,
    DetectionEngine,
    DiarizationEngine,
    EmbeddingEngine,
    FusedDiarizeTranscribeEngine,
    ReplacementEngine,
    Secrets,
    SegmentDraft,
    SemanticEmbeddingEngine,
    SeparationEngine,
    TrackDraft,
    TrackingEngine,
    TranscriptTranslationEngine,
    TranslationDraft,
    VcEngine,
    VoiceProfileData,
    WordTimingDraft,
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
    if params.get("stub_overlap") and total >= 1000:
        out.append(
            SegmentDraft(
                max(0, total // 2 - 250),
                min(total, total // 2 + 250),
                "SPEAKER_OVERLAP",
                confidence=0.8,
            )
        )
        out.sort(key=lambda segment: (segment.start_ms, segment.end_ms))
    return out


def _set_stub_transcript(
    segment: SegmentDraft,
    text: str,
    *,
    confidence: float,
    engine_id: str,
) -> None:
    segment.text = text
    segment.transcription_confidence = confidence
    tokens = text.split()
    duration = segment.end_ms - segment.start_ms
    segment.words = [
        WordTimingDraft(
            text=token,
            start_ms=segment.start_ms + round(index * duration / len(tokens)),
            end_ms=segment.start_ms + round((index + 1) * duration / len(tokens)),
            confidence=confidence,
            alignment="model_timestamp",
            engine_id=engine_id,
        )
        for index, token in enumerate(tokens)
    ]


class StubSeparation(SeparationEngine):
    release_evaluation = RELEASE_CONFORMANCE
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
    release_evaluation = RELEASE_CONFORMANCE
    id = "stub-diarization"
    display_name = "Stub diarization"

    def diarize(self, wav: Path, params: dict, secrets: Secrets) -> list[SegmentDraft]:
        return _stub_segments(wav, params)


class StubAudioEvents(AudioEventEngine):
    release_evaluation = RELEASE_CONFORMANCE
    id = "stub-audio-events"
    display_name = "Stub audio events"

    def detect_events(
        self,
        source_wav: Path,
        params: dict,
        secrets: Secrets,
    ) -> list[AudioEventDraft]:
        del params, secrets
        duration = _duration_ms(source_wav)
        third = max(1, duration // 3)
        return [
            AudioEventDraft(0, third, "silence", "Silence", 1.0),
            AudioEventDraft(third, third * 2, "music", "Music", 0.9),
            AudioEventDraft(third * 2, duration, "applause", "Applause", 0.8),
        ]


class StubTranslation(TranscriptTranslationEngine):
    release_evaluation = RELEASE_CONFORMANCE
    id = "stub-translation"
    display_name = "Stub translation"

    def translate(
        self,
        units: list[dict],
        params: dict,
        secrets: Secrets,
    ) -> list[TranslationDraft]:
        del secrets
        return [
            TranslationDraft(
                segment_id=str(unit["segment_id"]),
                text=f"[{params['target_language']}] {unit['text']}",
                confidence=0.99,
                attributes={"stub": True},
            )
            for unit in units
        ]


class StubAsr(AsrEngine):
    release_evaluation = RELEASE_CONFORMANCE
    id = "stub-asr"
    display_name = "Stub transcription"
    cache_loaded_attribute = "_prewarmed"
    cache_identity_attribute = "id"
    supports_prewarm = True

    def __init__(self) -> None:
        self._prewarmed = None

    def prewarm(self, secrets: Secrets, params: dict):
        del secrets
        if params:
            raise ValueError("stub prewarm params must be empty")
        self._prewarmed = True
        status = self.cache_status()
        assert status is not None
        return status

    def unload(self) -> None:
        self._prewarmed = None

    def transcribe(
        self, wav: Path, segments: list[SegmentDraft], params: dict, secrets: Secrets
    ) -> list[SegmentDraft]:
        if not segments:
            segments = _stub_segments(wav, params)
        for i, seg in enumerate(segments):
            _set_stub_transcript(
                seg,
                f"stub transcript segment {i}",
                confidence=float(params.get("stub_transcription_confidence", 0.95)),
                engine_id=self.id,
            )
        return segments


class StubAlignment(AlignmentEngine):
    release_evaluation = RELEASE_CONFORMANCE
    id = "stub-alignment"
    display_name = "Stub forced alignment"

    def align(
        self,
        wav: Path,
        segments: list[SegmentDraft],
        params: dict,
        secrets: Secrets,
    ) -> list[SegmentDraft]:
        del wav, params, secrets
        for segment in segments:
            _set_stub_transcript(
                segment,
                segment.text or "",
                confidence=segment.transcription_confidence or 0.95,
                engine_id=self.id,
            )
            for word in segment.words:
                word.alignment = "forced_alignment"
        return segments


class StubFused(FusedDiarizeTranscribeEngine):
    release_evaluation = RELEASE_CONFORMANCE
    id = "stub-diarize-transcribe"
    display_name = "Stub diarize+transcribe"

    def diarize_transcribe(self, wav: Path, params: dict, secrets: Secrets) -> list[SegmentDraft]:
        segments = _stub_segments(wav, params)
        for i, seg in enumerate(segments):
            _set_stub_transcript(
                seg,
                f"stub fused segment {i}",
                confidence=float(params.get("stub_transcription_confidence", 0.95)),
                engine_id=self.id,
            )
        return segments


class StubEmbedding(EmbeddingEngine):
    release_evaluation = RELEASE_CONFORMANCE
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


class StubSemanticEmbedding(SemanticEmbeddingEngine):
    release_evaluation = RELEASE_CONFORMANCE
    id = "stub-semantic-embedding"
    display_name = "Stub semantic embeddings"
    version = "test-concepts-v1"

    _concepts = {
        "automobile": 0,
        "car": 0,
        "vehicle": 0,
        "crimson": 1,
        "red": 1,
        "river": 2,
        "stream": 2,
        "water": 2,
        "interview": 3,
        "conversation": 3,
        "bicycle": 4,
        "bike": 4,
    }

    def embed_texts(
        self,
        texts: list[str],
        params: dict,
        secrets: Secrets,
    ) -> np.ndarray:
        del params, secrets
        rows = np.zeros((len(texts), self.dimension), dtype=np.float32)
        for row, text in zip(rows, texts, strict=True):
            for token in text.casefold().replace("-", " ").split():
                normalized = token.strip(".,!?;:()[]{}\"'")
                concept = self._concepts.get(normalized)
                if concept is not None:
                    row[concept] += 1
                else:
                    digest = hashlib.sha256(normalized.encode()).digest()
                    row[16 + int.from_bytes(digest[:2], "big") % (self.dimension - 16)] += 0.1
            norm = float(np.linalg.norm(row))
            if norm:
                row /= norm
            else:
                row[-1] = 1
        return rows


class StubVc(VcEngine):
    release_evaluation = RELEASE_CONFORMANCE
    id = "stub-vc"
    display_name = "Stub voice conversion"

    def convert(
        self,
        src_wav: Path,
        out_wav: Path,
        profile: VoiceProfileData,
        params: dict,
        secrets: Secrets,
    ) -> None:
        data, sr = sf.read(str(src_wav), dtype="float32", always_2d=True)
        gain = float(params.get("stub_gain", 0.5))
        sf.write(str(out_wav), np.clip(data * gain, -1.0, 1.0), sr, subtype="PCM_16")


class StubFaceDetection(DetectionEngine):
    release_evaluation = RELEASE_CONFORMANCE
    id = "stub-face-detection"
    display_name = "Stub face detection"
    version = "1"

    def detect(
        self,
        media: Path,
        params: dict,
        secrets: Secrets,
    ) -> list[DetectionDraft]:
        del media, secrets
        embedding = params.get("stub_embedding") or [1.0, 0.0, 0.0, 0.0]
        return [
            DetectionDraft(
                start_ms=None,
                end_ms=None,
                region={
                    "x": 20,
                    "y": 20,
                    "width": 80,
                    "height": 80,
                    "normalized": {
                        "x": 0.1,
                        "y": 0.1,
                        "width": 0.4,
                        "height": 0.4,
                    },
                },
                label="face",
                confidence=0.98,
                attributes={
                    "embedding": embedding,
                    "embedding_model": StubFaceDetection.id,
                    "embedding_version": StubFaceDetection.version,
                    "quality_score": 0.95,
                    "landmarks": [],
                },
            )
        ]


class StubFaceTracking(TrackingEngine):
    release_evaluation = RELEASE_CONFORMANCE
    id = "stub-face-tracking"
    display_name = "Stub face tracking"
    version = "1"

    def track(
        self,
        video: Path,
        params: dict,
        secrets: Secrets,
    ) -> list[TrackDraft]:
        del video, secrets
        embedding = params.get("stub_embedding") or [1.0, 0.0, 0.0, 0.0]
        detections = [
            DetectionDraft(
                start_ms=start,
                end_ms=end,
                region={
                    "x": 20,
                    "y": 10,
                    "width": 60,
                    "height": 60,
                    "normalized": {
                        "x": 0.125,
                        "y": 0.111111,
                        "width": 0.375,
                        "height": 0.666667,
                    },
                },
                label="face",
                confidence=0.98,
                attributes={"quality_score": 0.95},
            )
            for start, end in ((0, 500), (500, 1000))
        ]
        return [
            TrackDraft(
                start_ms=0,
                end_ms=1000,
                observations=detections,
                confidence=0.98,
                attributes={
                    "embedding": embedding,
                    "embedding_model": StubFaceDetection.id,
                    "embedding_version": StubFaceDetection.version,
                    "representative_time_ms": 500,
                    "representative_region": detections[1].region,
                    "quality_score": 0.95,
                    "sample_interval_ms": 500,
                    "association_distance": 0.4,
                },
            )
        ]


class StubFaceReplacement(ReplacementEngine):
    release_evaluation = RELEASE_CONFORMANCE
    id = "stub-face-replacement"
    display_name = "Stub face replacement"
    version = "1"
    supported_media_kinds = frozenset({"image", "video"})

    def replace(
        self,
        source: Path,
        target_reference: Path,
        output: Path,
        params: dict,
        secrets: Secrets,
    ) -> dict:
        del target_reference, secrets
        from PIL import Image, ImageDraw

        with Image.open(source) as image:
            rendered = image.convert("RGB")
            region = params.get("source_region") or {}
            normalized = region.get("normalized") or {}
            if normalized:
                left = round(float(normalized["x"]) * rendered.width)
                top = round(float(normalized["y"]) * rendered.height)
                right = round(
                    (float(normalized["x"]) + float(normalized["width"])) * rendered.width
                )
                bottom = round(
                    (float(normalized["y"]) + float(normalized["height"])) * rendered.height
                )
                ImageDraw.Draw(rendered).rectangle(
                    (left, top, right, bottom),
                    outline="magenta",
                    width=4,
                )
            rendered.save(output, "JPEG", quality=92)
        return {
            "synthetic": True,
            "watermark": "stub-test-only",
            "disclosure_embedded": True,
        }

    def replace_video(
        self,
        source: Path,
        target_reference: Path,
        output: Path,
        params: dict,
        secrets: Secrets,
    ) -> dict:
        del target_reference, secrets
        regions = list(params.get("track_regions") or [])
        filters = []
        for region in regions:
            start = int(region["start_ms"]) / 1000
            end = int(region["end_ms"]) / 1000
            filters.append(
                "drawbox="
                f"x={int(region['x'])}:y={int(region['y'])}:"
                f"w={int(region['width'])}:h={int(region['height'])}:"
                f"color=magenta@0.8:t=fill:enable='between(t,{start:.6f},{end:.6f})'"
            )
        executable = shutil.which("ffmpeg")
        if executable is None:
            raise RuntimeError("ffmpeg is required by the video replacement test adapter")
        command = [
            executable,
            "-y",
            "-v",
            "error",
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
        ]
        if filters:
            command.extend(["-vf", ",".join(filters)])
        command.extend(
            [
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "copy",
                "-movflags",
                "+faststart",
                str(output),
            ]
        )
        subprocess.run(command, check=True, capture_output=True, timeout=60)
        return {
            "synthetic": True,
            "watermark": "stub-test-only",
            "disclosure_embedded": True,
            "temporal_consistency_attested": True,
        }
