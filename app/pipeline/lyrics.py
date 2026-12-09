"""Pure-python lyric post-processing: clean word timings and group words into karaoke lines."""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class Word:
    text: str
    start: float
    end: float
    seg_end: bool = False  # last word of an ASR segment (a natural phrase boundary)


@dataclass
class Line:
    words: list[Word]

    @property
    def start(self) -> float:
        return self.words[0].start

    @property
    def end(self) -> float:
        return self.words[-1].end

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)


# Typical Whisper hallucinations on silence / music (it was trained on subtitled videos).
_HALLUCINATIONS = (
    "субтитры", "редактор субтитров", "корректор", "продолжение следует", "спасибо за просмотр",
    "подписывайтесь", "dimatorzok", "amara.org", "thanks for watching", "thank you for watching",
    "please subscribe", "subtitles by", "subtitled by", "transcribed by",
)
_HAS_LETTER = re.compile(r"\w", re.UNICODE)
_PHRASE_END = re.compile(r"[.!?…;:]$")

MIN_WORD = 0.08
MAX_FIRST_WORD = 2.0  # whisper tends to stretch the first word of a phrase back into the silence
MAX_WORD = 6.0


def is_hallucination(text: str) -> bool:
    t = text.lower().strip()
    return any(h in t for h in _HALLUCINATIONS)


def clean_words(words: list[Word]) -> list[Word]:
    """Strip text, merge punctuation-only tokens, enforce monotonic sane timings."""
    out: list[Word] = []
    for w in words:
        text = w.text.strip()
        if not text:
            continue
        if not _HAS_LETTER.search(text):
            if out:
                out[-1].text += text
                out[-1].seg_end = out[-1].seg_end or w.seg_end
            continue
        prev_end = out[-1].end if out else 0.0
        start = max(w.start, prev_end)
        end = max(w.end, start + MIN_WORD)
        after_gap = not out or start - prev_end > 1.0 or out[-1].seg_end
        if after_gap and end - start > MAX_FIRST_WORD:
            start = end - MAX_FIRST_WORD
        elif end - start > MAX_WORD:
            end = start + MAX_WORD
        out.append(Word(text, start, end, w.seg_end))
    return out


def build_lines(words: list[Word], max_chars: int = 32, gap_break: float = 1.4, min_words: int = 2) -> list[Line]:
    """Greedy line builder that prefers to break at pauses and phrase ends."""
    lines: list[Line] = []
    cur: list[Word] = []
    cur_len = 0
    for w in words:
        if cur:
            prev = cur[-1]
            new_len = cur_len + 1 + len(w.text)
            pause = w.start - prev.end
            phrase_end = prev.seg_end or bool(_PHRASE_END.search(prev.text))
            if (
                pause > gap_break
                or new_len > max_chars
                or (phrase_end and len(cur) >= min_words and cur_len >= max_chars * 0.35)
            ):
                lines.append(Line(cur))
                cur, cur_len = [], 0
        cur.append(w)
        cur_len = len(w.text) if len(cur) == 1 else cur_len + 1 + len(w.text)
    if cur:
        lines.append(Line(cur))
    return _merge_orphans(lines, max_chars)


def _merge_orphans(lines: list[Line], max_chars: int) -> list[Line]:
    """Glue a lone single word onto its neighbour when they're sung back to back."""
    out: list[Line] = []
    for line in lines:
        if (
            out
            and len(line.words) == 1
            and line.start - out[-1].end < 0.6
            and len(out[-1].text) + 1 + len(line.text) <= max_chars + 6
        ):
            out[-1].words.extend(line.words)
        else:
            out.append(line)
    return out
