"""Reference lyrics from LRCLIB (https://lrclib.net): a free, open lyrics database, no API key needed.

Only the song title, artist and duration are sent. Many entries include line-level
timestamps ("synced" LRC lyrics), which help place lines Whisper failed to hear.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

API = "https://lrclib.net/api"
USER_AGENT = "karaoke-bot/1.0"
MAX_DURATION_DIFF = 15  # seconds; versions differing more than this are a different cut of the song


@dataclass
class RefLine:
    text: str
    start: float | None = None  # seconds, from synced lyrics


@dataclass
class Candidate:
    track: str
    artist: str
    duration: float | None
    synced: bool
    lines: list[RefLine] = field(default_factory=list)


_LRC_STAMP = re.compile(r"\[(\d+):(\d+(?:[.:]\d+)?)\]")
_SECTION = re.compile(r"^\s*[\[(][^\])]{1,40}[\])]\s*$")  # [Chorus], (Verse 2), [Припев]
_REPEAT = re.compile(r"\s*[\[(]?\s*[xх×]\s*\d\s*[\])]?\s*$", re.I)  # trailing "x2"


def parse_lrc(text: str) -> list[RefLine]:
    lines = []
    for raw in text.splitlines():
        stamps = _LRC_STAMP.findall(raw)
        body = _LRC_STAMP.sub("", raw).strip()
        if not stamps or not body or _SECTION.match(body):
            continue
        for m, s in stamps:
            lines.append(RefLine(_REPEAT.sub("", body), int(m) * 60 + float(s.replace(":", "."))))
    return sorted(lines, key=lambda ln: ln.start or 0)


def parse_plain(text: str) -> list[RefLine]:
    return [RefLine(_REPEAT.sub("", ln.strip())) for ln in text.splitlines()
            if ln.strip() and not _SECTION.match(ln)]


def _get(path: str, params: dict, timeout: float):
    url = f"{API}/{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def _to_candidate(item: dict) -> Candidate | None:
    if item.get("instrumental"):
        return None
    synced, plain = item.get("syncedLyrics"), item.get("plainLyrics")
    lines = parse_lrc(synced) if synced else parse_plain(plain or "")
    if len(lines) < 3:
        return None
    return Candidate(track=item.get("trackName") or "", artist=item.get("artistName") or "",
                     duration=item.get("duration"), synced=bool(synced), lines=lines)


def search(track: str, artist: str | None, duration: float, *, timeout: float = 8, limit: int = 5) -> list[Candidate]:
    """Best-effort search; returns [] on any network problem."""
    queries: list[dict] = []
    if artist:
        queries.append({"track_name": track, "artist_name": artist})
    queries.append({"q": f"{artist} {track}" if artist else track})
    seen, found = set(), []
    for params in queries:
        try:
            items = _get("search", params, timeout)
        except Exception as e:  # offline, timeout, HTTP error
            log.info("lyrics lookup failed: %s", type(e).__name__)
            return found
        for item in items if isinstance(items, list) else []:
            if item.get("id") in seen:
                continue
            seen.add(item.get("id"))
            d = item.get("duration")
            if duration and d and abs(d - duration) > MAX_DURATION_DIFF:
                continue
            cand = _to_candidate(item)
            if cand:
                found.append(cand)
        if len(found) >= limit:
            break
    found.sort(key=lambda c: (abs((c.duration or duration) - duration), not c.synced))
    return found[:limit]
