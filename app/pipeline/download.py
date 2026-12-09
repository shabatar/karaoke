"""Download the audio track of a YouTube video with yt-dlp (no cache, nothing kept)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .errors import PipelineError

_URL = re.compile(
    r"(?:https?://)?(?:www\.|m\.|music\.)?"
    r"(?:youtube\.com/(?:watch\?[^\s]*v=|shorts/|live/|embed/)[\w-]{11}[^\s]*|youtu\.be/[\w-]{11}[^\s]*)",
    re.IGNORECASE,
)

_TITLE_NOISE = re.compile(
    r"\s*[\(\[]\s*(official\s*(music\s*)?(video|audio|lyric(s)?\s*video|visuali[sz]er)|lyric(s)?(\s*video)?|"
    r"audio|hd|hq|4k|mv|клип|премьера[^\)\]]*|official|(\d+k\s+)?(\d{4}\s+)?remaster(ed)?(\s+\d{4})?|"
    r"official\s+(hd\s+)?video\s*\(?\d*\)?|video\s+oficial|official\s+4k\s+video)\s*[\)\]]",
    re.IGNORECASE,
)


def extract_url(text: str | None) -> str | None:
    if not text:
        return None
    m = _URL.search(text)
    if not m:
        return None
    url = m.group(0)
    return url if url.lower().startswith("http") else "https://" + url


def clean_title(title: str) -> str:
    return _TITLE_NOISE.sub("", title).strip() or title


# yt-dlp error text -> specific error key (first match wins)
_REASONS = [
    ("bot_check", re.compile(r"not a bot|429|too many requests|HTTP Error 403|po.?token", re.I)),
    ("age_restricted", re.compile(r"confirm your age|age.restricted|inappropriate for some users", re.I)),
    ("private", re.compile(r"private video", re.I)),
    ("members_only", re.compile(r"members.only|join this channel", re.I)),
    ("region", re.compile(r"available in your country|blocked it in your country|geo.?restrict", re.I)),
    ("unavailable", re.compile(r"video unavailable|has been removed|no longer available|does not exist|terminated", re.I)),
]
_VIDEO_ID = re.compile(r"\[[\w:]+\] [\w-]{11}: ")


def classify_download_error(message: str) -> tuple[str, str]:
    """Return (error_key, short reason without the video id / ANSI codes)."""
    text = re.sub(r"\x1b\[[0-9;]*m", "", message or "")
    text = _VIDEO_ID.sub("", text).replace("ERROR: ", "").strip()
    text = text.split(". Use --cookies")[0].split(" See  https://")[0][:300]
    for key, rx in _REASONS:
        if rx.search(text):
            return key, text
    return "download", text


@dataclass
class Source:
    audio: Path
    thumbnail: Path | None
    title: str
    artist: str | None
    duration: float


class _QuietLogger:
    def debug(self, msg):  # noqa: D401 - yt-dlp logger protocol
        pass

    info = warning = debug

    def error(self, msg):
        pass


def fetch(url: str, workdir: Path, *, max_duration: int, report, cookies_file: str | None = None) -> Source:
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError

    def hook(d):
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total:
                report("downloading", d.get("downloaded_bytes", 0) / total)

    opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "logger": _QuietLogger(),
        "noplaylist": True,
        "cachedir": False,  # never persist anything between jobs
        "format": "bestaudio/best",
        "outtmpl": str(workdir / "source.%(ext)s"),
        "writethumbnail": True,
        "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "wav"}],
        "progress_hooks": [hook],
        "socket_timeout": 30,
        "retries": 3,
    }
    if cookies_file:
        opts["cookiefile"] = cookies_file

    try:
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if info.get("_type") == "playlist" or info.get("entries"):
                raise PipelineError("playlist")
            if info.get("is_live") or info.get("live_status") in {"is_live", "is_upcoming"}:
                raise PipelineError("live")
            duration = float(info.get("duration") or 0)
            if duration > max_duration:
                raise PipelineError("too_long", max_min=max_duration // 60)
            ydl.process_ie_result(info, download=True)
    except DownloadError as e:
        key, reason = classify_download_error(str(e))
        raise PipelineError(key, reason=reason) from e

    audio = workdir / "source.wav"
    if not audio.exists():
        raise PipelineError("download")
    thumb = next((p for p in workdir.glob("source.*") if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}), None)
    title, artist = guess_track_artist(info)
    return Source(audio=audio, thumbnail=thumb, title=title, artist=artist, duration=duration)


_FEAT = re.compile(r"\s*[\(\[]?\s*(feat\.?|ft\.?|featuring)\s[^\)\]]*[\)\]]?", re.I)
_DASH = re.compile(r"\s+[-–—|]\s+")


def guess_track_artist(info: dict) -> tuple[str, str | None]:
    """Song title and artist from YouTube metadata, falling back to an "Artist - Title" video title."""
    if info.get("track"):
        artist = info.get("artist") or info.get("creator") or info.get("uploader")
        return info["track"], (artist.split(",")[0].strip() if artist else None)
    title = clean_title(info.get("title") or "Karaoke")
    parts = _DASH.split(title, maxsplit=1)
    if len(parts) == 2 and all(p.strip() for p in parts):
        return _FEAT.sub("", parts[1]).strip() or parts[1], parts[0].strip()
    uploader = info.get("uploader") or ""
    if uploader.endswith(" - Topic"):
        uploader = uploader[: -len(" - Topic")]
    if uploader.upper().endswith("VEVO"):
        uploader = uploader[:-4]
    return _FEAT.sub("", title).strip() or title, uploader.strip() or None
