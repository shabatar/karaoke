"""Word-level lyric recognition on the isolated vocal stem with faster-whisper."""
from __future__ import annotations

import threading
from pathlib import Path

from .lyrics import Word, is_hallucination

_lock = threading.Lock()
_models: dict[tuple[str, str], object] = {}


def get_model(name: str, device: str):
    from faster_whisper import WhisperModel

    key = (name, device)
    with _lock:
        if key not in _models:
            compute = "float16" if device == "cuda" else "int8"
            _models[key] = WhisperModel(name, device=device, compute_type=compute)
        return _models[key]


def transcribe(vocals: Path, *, model_name: str, language: str, device: str, duration: float, report) -> tuple[list[Word], str]:
    model = get_model(model_name, device)
    segments, info = model.transcribe(
        str(vocals),
        language=language or None,
        word_timestamps=True,
        beam_size=5,
        condition_on_previous_text=False,  # avoids repetition loops on choruses
        vad_filter=True,
        # singing is "less speech-like" than talking: be permissive
        vad_parameters={"threshold": 0.3, "min_silence_duration_ms": 800, "speech_pad_ms": 300},
        no_speech_threshold=0.6,
    )
    words: list[Word] = []
    for seg in segments:
        report("transcribing", seg.end / duration if duration else 0)
        if is_hallucination(seg.text) or not seg.words:
            continue
        seg_words = [Word(w.word, float(w.start), float(w.end)) for w in seg.words]
        seg_words[-1].seg_end = True
        words.extend(seg_words)
    return words, info.language
