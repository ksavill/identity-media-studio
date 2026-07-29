"""Binary stdin/stdout adapter for Studio-native realtime SOLA RVC."""

from __future__ import annotations

import contextlib
import sys


def _log(*values: object) -> None:
    print(*values, file=sys.stderr, flush=True)


def _resample(np, audio, source_rate: int, target_rate: int):
    if source_rate == target_rate or len(audio) == 0:
        return audio.astype(np.float32)
    length = round(len(audio) * target_rate / source_rate)
    return np.interp(np.linspace(0, len(audio) - 1, length), np.arange(len(audio)), audio).astype(
        np.float32
    )


def run(
    model_path: str,
    index_path: str,
    input_rate: int,
    output_rate: int,
    block_ms: int,
    f0_method: str,
) -> None:
    # Imported neural code occasionally prints. Keep stdout binary-clean.
    with contextlib.redirect_stdout(sys.stderr):
        import numpy as np
        import torch

        from studio.rvc_native.realtime.core import AUDIO_SAMPLE_RATE, VoiceChanger

    input_samples = input_rate * block_ms // 1000
    output_samples = output_rate * block_ms // 1000
    native_samples = AUDIO_SAMPLE_RATE * block_ms // 1000
    read_chunk_size = max(1, round(native_samples / 128))
    _log(f"loading native RVC model on {'cuda' if torch.cuda.is_available() else 'cpu'}")
    with contextlib.redirect_stdout(sys.stderr):
        changer = VoiceChanger(
            read_chunk_size=read_chunk_size,
            cross_fade_overlap_size=0.08,
            extra_convert_size=2.5,
            model_path=model_path,
            index_path=index_path or None,
            f0_method=f0_method,
            embedder_model="contentvec",
            silent_threshold=-90,
            vad_enabled=False,
        )
        if changer.block_frame != native_samples:
            changer.block_frame = native_samples
            changer.vc_model.realloc(
                changer.block_frame,
                changer.extra_frame,
                changer.crossfade_frame,
                changer.sola_search_frame,
            )
        zeros = np.zeros(native_samples, dtype=np.float32)
        for _ in range(max(changer.vc_model.warmup_blocks + 1, 1)):
            changer.process_audio(zeros, index_rate=0.5 if index_path else 0.0)
    _log("READY")

    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    while True:
        raw = stdin.read(input_samples * 2)
        if not raw or len(raw) < input_samples * 2:
            break
        audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        native = _resample(np, audio, input_rate, AUDIO_SAMPLE_RATE)
        if len(native) < native_samples:
            native = np.pad(native, (0, native_samples - len(native)))
        else:
            native = native[:native_samples]
        with contextlib.redirect_stdout(sys.stderr):
            converted, _ = changer.process_audio(
                native,
                index_rate=0.5 if index_path else 0.0,
                protect=0.5,
                volume_envelope=1.0,
            )
        output = _resample(np, converted, AUDIO_SAMPLE_RATE, output_rate)
        if len(output) < output_samples:
            output = np.pad(output, (0, output_samples - len(output)))
        else:
            output = output[:output_samples]
        stdout.write(np.clip(output * 32767, -32768, 32767).astype(np.int16).tobytes())
        stdout.flush()


if __name__ == "__main__":
    try:
        run(
            sys.argv[1],
            "" if sys.argv[2] in ("", "-") else sys.argv[2],
            int(sys.argv[3]),
            int(sys.argv[4]),
            int(sys.argv[5]),
            sys.argv[6] if len(sys.argv) > 6 else "rmvpe",
        )
    except Exception as exc:
        _log(f"FATAL: {type(exc).__name__}: {exc}")
        raise
