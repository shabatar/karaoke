"""Precise word timing by forced alignment of the final lyrics against the vocal stem.

Whisper's word timestamps are approximate (often a few hundred ms off, worse on held notes).
Once we know the text, a CTC forced aligner can find exactly where each word is sung. We use
torchaudio's multilingual MMS_FA model (1100+ languages, via romanization with `unidecode`).

To stay robust, each lyric line is aligned only inside a window around its current timing,
and lines the aligner is unsure about keep their previous timing.
"""
from __future__ import annotations

import logging
import re
import threading
from pathlib import Path

from .lyrics import Line, Word

log = logging.getLogger(__name__)

_lock = threading.Lock()
_cache: dict[str, tuple] = {}

PAD = 1.0  # seconds of search window around a line's current timing
MIN_SCORE = 0.05  # mean token probability below which we distrust the alignment
CHUNK_SEC = 30


def romanize(word: str) -> str:
    from unidecode import unidecode

    return re.sub(r"[^a-z']", "", unidecode(word).lower())


def _load(device: str):
    import torchaudio

    with _lock:
        if device not in _cache:
            bundle = torchaudio.pipelines.MMS_FA
            model = bundle.get_model(with_star=False).to(device).eval()
            _cache[device] = (bundle, model, bundle.get_tokenizer(), bundle.get_aligner())
        return _cache[device]


def _emission(vocals: Path, device: str):
    import soundfile as sf
    import torch
    import torchaudio

    bundle, model, _tok, _al = _load(device)
    audio, sr = sf.read(vocals, dtype="float32", always_2d=True)
    wav = torch.from_numpy(audio.mean(axis=1))
    wav = torchaudio.functional.resample(wav, sr, bundle.sample_rate)
    step = CHUNK_SEC * bundle.sample_rate
    parts = []
    with torch.inference_mode():
        for s in range(0, wav.numel(), step):
            chunk = wav[s:s + step]
            if chunk.numel() < bundle.sample_rate // 10:
                break
            em, _ = model(chunk[None].to(device))
            parts.append(em[0].cpu())
    emission = torch.cat(parts)
    frame_sec = wav.numel() / bundle.sample_rate / emission.shape[0]
    return emission, frame_sec


def refine(lines: list[Line], vocals: Path, *, device: str = "cpu", duration: float) -> tuple[list[Line], int]:
    """Return (lines with refined timings, number of lines refined)."""
    _bundle, _model, tokenizer, aligner = _load(device)
    emission, frame_sec = _emission(vocals, device)
    n_frames = emission.shape[0]
    refined = 0
    for i, line in enumerate(lines):
        lo = lines[i - 1].end if i else 0.0
        hi = lines[i + 1].start + 0.3 if i + 1 < len(lines) else duration
        a = max(lo - 0.2, line.start - PAD, 0.0)
        b = min(hi, line.end + PAD, duration)
        f0, f1 = int(a / frame_sec), min(n_frames, int(b / frame_sec))
        keyed = [(w, romanize(w.text)) for w in line.words]
        keyed = [(w, r) for w, r in keyed if r]
        if not keyed:
            continue
        tokens = tokenizer([r for _, r in keyed])
        need = sum(len(t) for t in tokens) * 2
        if f1 - f0 < need:
            continue
        try:
            spans = aligner(emission[f0:f1], tokens)
        except Exception:
            continue
        scores = [s.score for word_spans in spans for s in word_spans]
        if not scores or sum(scores) / len(scores) < MIN_SCORE:
            continue
        for (w, _), word_spans in zip(keyed, spans):
            w.start = (f0 + word_spans[0].start) * frame_sec
            w.end = (f0 + word_spans[-1].end) * frame_sec
        _smooth(line, keyed)
        refined += 1
    return lines, refined


def _smooth(line: Line, keyed: list[tuple[Word, str]]) -> None:
    """CTC gives short 'spikes'; stretch words so the highlight sweep flows naturally."""
    aligned = {id(w) for w, _ in keyed}
    words = line.words
    # place words that couldn't be romanized (e.g. numbers) between their neighbours
    for k, w in enumerate(words):
        if id(w) not in aligned:
            prev_end = words[k - 1].end if k else w.start
            nxt = next((x.start for x in words[k + 1:] if id(x) in aligned), prev_end + 0.3)
            w.start, w.end = prev_end, max(prev_end + 0.08, min(nxt, prev_end + 0.4))
    for k, w in enumerate(words):
        if k + 1 < len(words):
            nxt = words[k + 1].start
            if nxt - w.end < 0.35:  # connected singing: fill the small gap
                w.end = max(w.end, nxt)
        w.end = max(w.end, w.start + 0.12)
    for k in range(1, len(words)):  # keep monotonic
        if words[k].start < words[k - 1].end:
            words[k - 1].end = max(words[k - 1].start + 0.08, words[k].start)
