"""Merge reference lyrics (trusted text) with recognized words (approximate timing).

The reference lyrics are treated as the truth; recognition only tells us *when* words are sung.

1. Global alignment (Needleman-Wunsch with fuzzy word similarity) of reference words to
   recognized words, so misheard words still line up.
2. With synced lyrics, the offset between the lyrics file and this recording is measured, and
   matches that contradict the synced line times are discarded.
3. Matched reference words take the recognized timing; the rest are placed using the synced
   line times or interpolated between neighbours.
4. Recognized passages that the reference doesn't cover are matched against reference *lines*
   (e.g. a repeated chorus written once): the reference text is used with the heard timing.
   Short unmatched fragments are dropped as mishearings; only long ones are kept.
5. Lines follow the reference line breaks, split further only if too long.
"""
from __future__ import annotations

import re
import statistics
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

from .lyrics import Line, Word, build_lines, clean_words
from .lyrics_lookup import RefLine

FUZZY = 0.67  # minimum character similarity for a fuzzy word match
WORD_SLOT = 0.45  # typical seconds per word when we have to guess
GAP = -0.4  # alignment gap penalty
MISMATCH = -0.6  # alignment penalty for pairing two dissimilar words
SYNC_TOLERANCE = 3.0  # seconds a match may deviate from its synced line window
LINE_MATCH = 0.6  # similarity needed to map an unmatched recognized line onto a reference line
KEEP_UNMATCHED_WORDS = 8  # unmatched recognized passages at least this long (and 4 s) are kept


def norm(token: str) -> str:
    s = unicodedata.normalize("NFKD", token.lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"[\W_]", "", s)


class _Sim:
    def __init__(self) -> None:
        self.cache: dict[tuple[str, str], float] = {}

    def __call__(self, a: str, b: str) -> float:
        if a == b:
            return 1.0
        la, lb = len(a), len(b)
        if not la or not lb or min(la, lb) / max(la, lb) < 0.5:
            return 0.0
        key = (a, b)
        if key not in self.cache:
            self.cache[key] = SequenceMatcher(None, a, b).ratio()
        return self.cache[key]


@dataclass
class Alignment:
    lines: list[Line]
    matched: int
    ref_words: int
    asr_words: int

    @property
    def score(self) -> float:
        """Share of recognized words confirmed by the reference (low = probably a different song)."""
        return self.matched / max(1, self.asr_words)

    @property
    def coverage(self) -> float:
        return self.matched / max(1, self.ref_words)


def _tokens(ref: list[RefLine]) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    for li, line in enumerate(ref):
        for tok in line.text.split():
            if norm(tok):
                out.append((li, tok))
            elif out and out[-1][0] == li:  # punctuation-only token: glue to previous word
                out[-1] = (li, out[-1][1] + tok)
    return out


def global_align(rn: list[str], an: list[str], sim: _Sim | None = None) -> list[int | None]:
    """Needleman-Wunsch; returns for each reference token the index of its recognized match (or None)."""
    sim = sim or _Sim()
    n, m = len(rn), len(an)
    if not n or not m:
        return [None] * n
    prev = [j * GAP for j in range(m + 1)]
    back = [[0] * (m + 1) for _ in range(n + 1)]  # 0 diag, 1 up (skip ref), 2 left (skip asr)
    for j in range(1, m + 1):
        back[0][j] = 2
    for i in range(1, n + 1):
        cur = [i * GAP] + [0.0] * m
        back[i][0] = 1
        r = rn[i - 1]
        bi = back[i]
        for j in range(1, m + 1):
            s = sim(r, an[j - 1])
            diag = prev[j - 1] + (2 * s if s >= FUZZY else MISMATCH)
            up = prev[j] + GAP
            left = cur[j - 1] + GAP
            if diag >= up and diag >= left:
                cur[j], bi[j] = diag, 0
            elif up >= left:
                cur[j], bi[j] = up, 1
            else:
                cur[j], bi[j] = left, 2
        prev = cur
    match: list[int | None] = [None] * n
    i, j = n, m
    while i > 0 and j > 0:
        step = back[i][j]
        if step == 0:
            if sim(rn[i - 1], an[j - 1]) >= FUZZY:
                match[i - 1] = j - 1
            i, j = i - 1, j - 1
        elif step == 1:
            i -= 1
        else:
            j -= 1
    return match


def _spread(weights: list[int], lo: float, hi: float) -> list[tuple[float, float]]:
    total = sum(weights)
    out, t = [], lo
    for w in weights:
        slot = (hi - lo) * w / total
        out.append((t, t + max(0.08, slot * 0.9)))
        t += slot
    return out


REF_LINE_SLACK = 1.3  # official lyric lines may run 30% over the limit (the font shrinks a bit) before splitting


def _split(words: list[Word], max_chars: int) -> list[list[Word]]:
    text_len = len(" ".join(w.text for w in words))
    if text_len <= max_chars * REF_LINE_SLACK or len(words) < 2:
        return [words]
    best_k, best_cost, pos = 1, float("inf"), 0
    for k in range(1, len(words)):
        pos += len(words[k - 1].text) + 1
        cost = abs(pos - (text_len - pos))
        if words[k - 1].text[-1:] in ",;:—-":
            cost -= max_chars * 0.25  # prefer breaking after punctuation
        if cost < best_cost:
            best_k, best_cost = k, cost
    return _split(words[:best_k], max_chars) + _split(words[best_k:], max_chars)


def _sync_offset(toks, ref, match, asr) -> float | None:
    diffs = [asr[match[i]].start - ref[li].start for i, (li, _) in enumerate(toks)
             if match[i] is not None and ref[li].start is not None and (i == 0 or toks[i - 1][0] != li)]
    return statistics.median(diffs) if len(diffs) >= 3 else None


def align(asr: list[Word], ref: list[RefLine], *, duration: float, max_chars: int = 32) -> Alignment:
    sim = _Sim()
    toks = _tokens(ref)
    rn = [norm(t) for _, t in toks]
    an = [norm(w.text) for w in asr]
    match = global_align(rn, an, sim)
    synced = any(r.start is not None for r in ref)
    first_of_line = [i == 0 or toks[i - 1][0] != toks[i][0] for i in range(len(toks))]

    offset: float | None = None
    if synced:
        offset = _sync_offset(toks, ref, match, asr)
        if offset is None and not asr:
            offset = 0.0

    def line_start(li: int) -> float | None:
        s = ref[li].start
        return None if s is None or offset is None else s + offset

    def next_line_start(li: int) -> float | None:
        return next((line_start(x) for x in range(li + 1, len(ref)) if line_start(x) is not None), None)

    # discard matches that contradict the synced timeline (e.g. matched to the wrong chorus)
    if offset is not None:
        for i, (li, _) in enumerate(toks):
            s = line_start(li)
            if match[i] is None or s is None:
                continue
            e = next_line_start(li)
            t = asr[match[i]].start
            if t < s - SYNC_TOLERANCE or (e is not None and t > e + SYNC_TOLERANCE):
                match[i] = None

    matched = sum(m is not None for m in match)
    times: list[tuple[float, float] | None] = [(asr[m].start, asr[m].end) if m is not None else None for m in match]

    # place unmatched reference words
    i, n = 0, len(toks)
    while i < n:
        if times[i]:
            i += 1
            continue
        j = i
        while j < n and not times[j]:
            j += 1
        lo = times[i - 1][1] if i > 0 else 0.0
        hi = times[j][0] if j < n else duration
        k = i
        while k < j:  # one line-group at a time
            li = toks[k][0]
            g = k
            while g < j and toks[g][0] == li:
                g += 1
            weights = [len(toks[x][1]) + 2 for x in range(k, g)]
            need = WORD_SLOT * (g - k)
            s = line_start(li)
            if s is not None and first_of_line[k]:
                nxt = next_line_start(li)
                a = min(max(s, lo), hi)
                b = min(hi, nxt if nxt is not None else a + need * 1.5)
                if b - a < 0.15 * (g - k):
                    b = min(hi, a + need)
            elif g == j and j < n and first_of_line[k]:
                b, a = hi, max(lo, hi - need)  # new line right before the next anchor
            else:
                a = lo
                b = min(hi, lo + need) if hi - lo > need * 2 else hi
            if b <= a:
                b = a + 0.1 * (g - k)
            for x, slot in zip(range(k, g), _spread(weights, a, b)):
                times[x] = slot
            lo = times[g - 1][1]
            k = g
        i = j

    words_by_line: dict[int, list[Word]] = {}
    for x, (li, tok) in enumerate(toks):
        words_by_line.setdefault(li, []).append(Word(tok, *times[x]))
    lines = [Line(part) for li in sorted(words_by_line) for part in _split(words_by_line[li], max_chars)]

    # recognized passages the reference didn't absorb
    used = {m for m in match if m is not None}
    extra: list[Line] = []
    run: list[Word] = []

    def occupied(s: float, e: float) -> bool:
        return any(w.start < e and w.end > s for ln in lines for w in ln.words)

    def flush() -> None:
        if run and not occupied(run[0].start, run[-1].end):
            heard_lines = build_lines([Word(w.text.strip(), w.start, w.end, w.seg_end) for w in run], max_chars)
            for hl in heard_lines:
                mapped = _map_to_reference(hl, ref, sim, max_chars)
                if mapped:
                    extra.extend(mapped)  # e.g. a repeated chorus: reference text, heard timing
                elif len(run) >= KEEP_UNMATCHED_WORDS and run[-1].end - run[0].start >= 4:
                    extra.append(hl)  # long passage missing from the reference: keep what was heard
        run.clear()

    for idx, w in enumerate(asr):
        if idx in used or (run and w.start - run[-1].end > 2.0):  # a pause also ends a passage
            flush()
        if idx not in used:
            run.append(w)
    flush()

    lines = sorted(lines + extra, key=lambda ln: ln.start)
    flat = clean_words([w for ln in lines for w in ln.words])
    out, k = [], 0
    for ln in lines:
        part = flat[k:k + len(ln.words)]
        k += len(ln.words)
        if part:
            out.append(Line(part))
    return Alignment(lines=out, matched=matched, ref_words=len(toks), asr_words=len(asr))


def _map_to_reference(heard: Line, ref: list[RefLine], sim: _Sim, max_chars: int) -> list[Line] | None:
    """Find the reference line(s) this recognized line most likely is; return them timed by `heard`."""
    target = norm(heard.text)
    if len(target) < 4:
        return None
    best, best_li, span = 0.0, -1, 1
    for li in range(len(ref)):
        for width in (1, 2):  # a heard line may cover two short reference lines
            if li + width > len(ref):
                continue
            cand = norm(" ".join(r.text for r in ref[li:li + width]))
            ratio = SequenceMatcher(None, target, cand).ratio() if cand else 0.0
            if ratio > best:
                best, best_li, span = ratio, li, width
    if best < LINE_MATCH:
        return None
    sub = [RefLine(r.text) for r in ref[best_li:best_li + span]]
    toks = _tokens(sub)
    m = global_align([norm(t) for _, t in toks], [norm(w.text) for w in heard.words], sim)
    a, b = heard.start, heard.end
    times: list[tuple[float, float] | None] = [(heard.words[j].start, heard.words[j].end) if j is not None else None for j in m]
    # interpolate the gaps inside this short passage
    for x in range(len(times)):
        if times[x] is None:
            lo = next((times[y][1] for y in range(x - 1, -1, -1) if times[y]), a)
            hi = next((times[y][0] for y in range(x + 1, len(times)) if times[y]), b)
            times[x] = (lo, max(lo + 0.08, min(hi, lo + WORD_SLOT)))
    by_line: dict[int, list[Word]] = {}
    for x, (li, tok) in enumerate(toks):
        by_line.setdefault(li, []).append(Word(tok, *times[x]))
    return [Line(part) for li in sorted(by_line) for part in _split(by_line[li], max_chars)]
