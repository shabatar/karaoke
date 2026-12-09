"""Chord recognition from the accompaniment (bass + other instruments: no vocals, no drums).

1. Chroma: a log-magnitude spectrogram folded onto the 12 pitch classes (80-2000 Hz), plus a
   separate bass chroma (35-200 Hz) that helps tell e.g. C from Am.
2. Every frame is scored against 24 triad templates (12 major, 12 minor) and a "no chord" state
   that wins when the music is quiet.
3. A Viterbi pass (HMM with a strong preference to stay on the same chord) turns the noisy
   frame scores into stable chord segments; very short segments are merged into neighbours.
4. The key is estimated from the chords (Krumhansl-Schmuckler) to spell chords with sharps or flats.

Simplified chords (major/minor triads) on purpose: they are what most people play along with,
and recognising 7ths/sus chords from a mix is much less reliable.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

SR = 11025
N_FFT = 8192
HOP = 2048  # ~0.19 s per frame
BETA = 14.0  # how strongly frame scores count against the transition penalty
STAY = 0.93  # HMM self-transition probability per frame
MIN_CHORD = 0.75  # seconds; shorter segments are merged into a neighbour
FILL_GAP = 2.5  # short "no chord" gaps are bridged by extending the previous chord

SHARP = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
FLAT = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
_FLAT_MAJOR = {5, 10, 3, 8, 1, 6}  # F Bb Eb Ab Db Gb
_FLAT_MINOR = {2, 7, 0, 5, 10, 3}  # Dm Gm Cm Fm Bbm Ebm
QUALITIES = (("", (0, 4, 7)), ("m", (0, 3, 7)))

# Krumhansl-Kessler key profiles
_KK_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_KK_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


@dataclass
class Chord:
    start: float
    end: float
    root: int  # pitch class, 0 = C
    quality: str  # "" major, "m" minor
    name: str = ""

    @property
    def notes(self) -> list[int]:
        return [(self.root + i) % 12 for i in dict(QUALITIES)[self.quality]]


@dataclass
class ChordTrack:
    chords: list[Chord]
    key: str  # e.g. "G", "Em"


def load_mono(path: Path) -> np.ndarray:
    import soundfile as sf
    import torch
    import torchaudio

    y, sr = sf.read(str(path), dtype="float32", always_2d=True)
    y = torch.from_numpy(np.ascontiguousarray(y.mean(1)))
    return torchaudio.functional.resample(y, sr, SR).numpy()


def _fold(freqs: np.ndarray, lo: float, hi: float) -> np.ndarray:
    m = np.zeros((12, len(freqs)), np.float32)
    idx = np.nonzero((freqs >= lo) & (freqs <= hi))[0]
    midi = 69 + 12 * np.log2(freqs[idx] / 440.0)
    near = np.round(midi)
    m[near.astype(int) % 12, idx] = np.clip(1 - 2 * np.abs(midi - near), 0, 1)  # weight bins near a semitone centre
    return m


def features(y: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return treble chroma (12, T), bass chroma (12, T) and frame RMS (T,)."""
    if len(y) < N_FFT:
        y = np.pad(y, (0, N_FFT - len(y)))
    frames = np.lib.stride_tricks.sliding_window_view(y, N_FFT)[::HOP]
    freqs = np.fft.rfftfreq(N_FFT, 1 / SR)
    treble_map, bass_map = _fold(freqs, 80, 2000), _fold(freqs, 35, 200)
    win = np.hanning(N_FFT).astype(np.float32)
    t = len(frames)
    treble, bass, rms = np.empty((12, t), np.float32), np.empty((12, t), np.float32), np.empty(t, np.float32)
    for a in range(0, t, 256):  # chunked to keep memory flat
        chunk = frames[a:a + 256]
        spec = np.log1p(np.abs(np.fft.rfft(chunk * win, axis=1)).astype(np.float32))
        treble[:, a:a + 256] = treble_map @ spec.T
        bass[:, a:a + 256] = bass_map @ spec.T
        rms[a:a + 256] = np.sqrt(np.mean(chunk ** 2, axis=1))
    # light temporal smoothing (3 frames)
    kernel = np.ones(3, np.float32) / 3
    treble = np.apply_along_axis(lambda r: np.convolve(r, kernel, mode="same"), 1, treble)
    return treble, bass, rms


def _templates() -> tuple[np.ndarray, list[tuple[int, str]]]:
    rows, labels = [], []
    for quality, iv in QUALITIES:
        for root in range(12):
            v = np.zeros(12)
            for k, weight in zip(iv, (1.0, 0.85, 0.9)):
                v[(root + k) % 12] = weight
            rows.append(v / np.linalg.norm(v))
            labels.append((root, quality))
    return np.array(rows, np.float32), labels


def frame_scores(treble: np.ndarray, bass: np.ndarray, rms: np.ndarray) -> np.ndarray:
    """(25, T) scores: 24 triads + "no chord" (last row)."""
    tmpl, labels = _templates()
    chroma = treble - treble.min(0, keepdims=True)  # drop the broadband floor
    chroma /= np.linalg.norm(chroma, axis=0, keepdims=True) + 1e-6
    scores = tmpl @ chroma
    bass_n = bass / (bass.max(0, keepdims=True) + 1e-6)
    roots = np.array([r for r, _ in labels])
    scores += 0.12 * bass_n[roots]  # a matching bass note supports the chord's root
    loud = np.percentile(rms, 80) if len(rms) else 0.0
    quiet = np.clip(1 - rms / (0.12 * loud + 1e-9), 0, 1)
    none = 0.45 + 0.6 * quiet
    return np.vstack([scores, none[None]])


def viterbi(scores: np.ndarray) -> np.ndarray:
    n, t = scores.shape
    if t == 0:
        return np.zeros(0, int)
    log_a = np.full((n, n), np.log((1 - STAY) / (n - 1)))
    np.fill_diagonal(log_a, np.log(STAY))
    em = BETA * scores
    prob = em[:, 0].copy()
    back = np.zeros((n, t), np.int16)
    for i in range(1, t):
        cand = prob[:, None] + log_a  # from (rows) -> to (cols)
        back[:, i] = cand.argmax(0)
        prob = cand.max(0) + em[:, i]
    path = np.empty(t, int)
    path[-1] = int(prob.argmax())
    for i in range(t - 1, 0, -1):
        path[i - 1] = back[path[i], i]
    return path


def _segments(path: np.ndarray, duration: float) -> list[tuple[float, float, int]]:
    hop = HOP / SR
    offset = N_FFT / 2 / SR - hop / 2
    segs: list[tuple[float, float, int]] = []
    start = 0
    for i in range(1, len(path) + 1):
        if i == len(path) or path[i] != path[start]:
            a = max(0.0, start * hop + offset) if start else 0.0
            b = min(duration, i * hop + offset) if i < len(path) else duration
            segs.append((a, b, int(path[start])))
            start = i
    return segs


def _clean(segs: list[tuple[float, float, int]], none: int) -> list[tuple[float, float, int]]:
    segs = list(segs)
    changed = True
    while changed and len(segs) > 1:  # merge the shortest too-short segment into its longer neighbour
        changed = False
        k = min(range(len(segs)), key=lambda i: segs[i][1] - segs[i][0])
        a, b, s = segs[k]
        if b - a < MIN_CHORD:
            left = segs[k - 1] if k else None
            right = segs[k + 1] if k + 1 < len(segs) else None
            if right is None or (left is not None and left[1] - left[0] >= right[1] - right[0]):
                segs[k - 1] = (left[0], b, left[2])
            else:
                segs[k + 1] = (a, right[1], right[2])
            segs.pop(k)
            changed = True
        merged: list[tuple[float, float, int]] = []
        for seg in segs:  # join equal neighbours
            if merged and merged[-1][2] == seg[2]:
                merged[-1] = (merged[-1][0], seg[1], seg[2])
            else:
                merged.append(seg)
        segs = merged
    out: list[tuple[float, float, int]] = []
    for a, b, s in segs:  # bridge short silences: the previous chord keeps ringing
        if s == none:
            if out and b - a < FILL_GAP:
                out[-1] = (out[-1][0], b, out[-1][2])
            continue
        if out and out[-1][2] == s:
            out[-1] = (out[-1][0], b, s)
        else:
            out.append((a, b, s))
    return out


def estimate_key(chords: list[Chord]) -> tuple[int, bool]:
    """(tonic pitch class, is_minor) from chord tones weighted by duration."""
    hist = np.zeros(12)
    for c in chords:
        for i, n in enumerate(c.notes):
            hist[n] += (c.end - c.start) * (1.5 if i == 0 else 1.0)
    if not hist.any():
        return 0, False
    best, key = -2.0, (0, False)
    for tonic in range(12):
        for minor, prof in ((False, _KK_MAJOR), (True, _KK_MINOR)):
            r = float(np.corrcoef(hist, np.roll(prof, tonic))[0, 1])
            if r > best:
                best, key = r, (tonic, minor)
    return key


def spell(root: int, quality: str, flats: bool) -> str:
    return (FLAT if flats else SHARP)[root % 12] + quality


def from_segments(segs: list[tuple[float, float, int]]) -> ChordTrack:
    _, labels = _templates()
    chords = [Chord(a, b, *labels[s]) for a, b, s in segs]
    tonic, minor = estimate_key(chords)
    flats = tonic in (_FLAT_MINOR if minor else _FLAT_MAJOR)
    for c in chords:
        c.name = spell(c.root, c.quality, flats)
    return ChordTrack(chords, spell(tonic, "m" if minor else "", flats))


def detect(path: Path, duration: float) -> ChordTrack:
    y = load_mono(path)
    treble, bass, rms = features(y)
    scores = frame_scores(treble, bass, rms)
    path_ = viterbi(scores)
    return from_segments(_clean(_segments(path_, duration), none=scores.shape[0] - 1))
