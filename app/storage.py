"""SQLite storage for admin settings and *aggregate* statistics.

Privacy by design: nothing here identifies a user or a video. No URLs, titles,
user ids or chat ids are written - only daily counters.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from datetime import date, timedelta
from pathlib import Path
from typing import Any

_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

class Range(tuple):
    """Inclusive numeric range rule (distinct from a tuple of allowed choices)."""


# key -> (type, default, rule). rule: Range(lo, hi) | tuple of choices | regex | None
SETTINGS_SCHEMA: dict[str, tuple[type, Any, Any]] = {
    "bot_enabled": (bool, True, None),
    "max_duration_sec": (int, 600, Range((30, 1800))),
    "max_queue": (int, 20, Range((1, 500))),
    "per_user_limit": (int, 1, Range((1, 10))),
    "allowed_user_ids": (str, "", None),  # comma separated; empty = everyone
    "separation_model": (str, "htdemucs", ("htdemucs", "htdemucs_ft", "mdx_extra")),
    "whisper_model": (str, "small", ("tiny", "base", "small", "medium", "large-v3", "large-v3-turbo")),
    "language": (str, "", None),  # "" = auto detect, otherwise ISO code like "ru", "en"
    "lyrics_lookup": (bool, True, None),  # fetch official lyrics from lrclib.net (sends title + artist only)
    "precise_timing": (bool, True, None),  # forced alignment of the final lyrics against the vocals
    "video_height": (int, 720, (480, 720, 1080)),
    "background_mode": (str, "procedural", ("procedural", "ai")),
    "ai_image_provider": (str, "pollinations", ("pollinations", "openai")),
    "ai_image_style": (str, "dreamy", ("dreamy", "cinematic", "watercolor", "anime", "oil", "minimal")),
    "ai_max_images": (int, 8, Range((2, 16))),
    "background_scene": (str, "mix", ("mix", "nebula", "aurora", "landscape", "bokeh", "geometric", "ambient")),
    "background_particles": (bool, True, None),
    "chords": (str, "off", ("off", "names", "guitar", "ukulele", "piano")),
    "chord_color": (str, "#8FD3FF", _COLOR),
    "user_options": (bool, True, None),  # users may pick background / chords per video (bot card, Mini App)
    "user_ai": (bool, True, None),  # ...including AI images (costs API calls / is slower)
    "background_style": (str, "thumbnail", ("thumbnail", "midnight", "ocean", "dusk", "forest", "ember", "aurora", "random")),
    "font_name": (str, "Noto Sans", None),
    "font_size": (int, 60, Range((30, 120))),
    "text_color": (str, "#FFFFFF", _COLOR),
    "highlight_color": (str, "#FFD34D", _COLOR),
    "outline_color": (str, "#14121F", _COLOR),
    "max_line_chars": (int, 32, Range((16, 60))),
    "welcome_text": (str, "", None),  # overrides built-in welcome if set
}


class SettingsError(ValueError):
    pass


def validate_setting(key: str, value: Any) -> Any:
    if key not in SETTINGS_SCHEMA:
        raise SettingsError(f"unknown setting: {key}")
    typ, _default, rule = SETTINGS_SCHEMA[key]
    try:
        if typ is bool:
            if isinstance(value, str):
                value = value.lower() in {"1", "true", "yes", "on"}
            value = bool(value)
        else:
            value = typ(value)
    except (TypeError, ValueError) as e:
        raise SettingsError(f"{key}: invalid value") from e
    if typ is str:
        value = value.strip()
    if isinstance(rule, Range):
        lo, hi = rule
        if not lo <= value <= hi:
            raise SettingsError(f"{key}: must be between {lo} and {hi}")
    elif isinstance(rule, tuple):
        if value not in rule:
            raise SettingsError(f"{key}: must be one of {', '.join(map(str, rule))}")
    elif isinstance(rule, re.Pattern) and not rule.match(value):
        raise SettingsError(f"{key}: invalid format")
    if key == "allowed_user_ids" and value:
        parts = [p.strip() for p in value.split(",") if p.strip()]
        if not all(p.lstrip("-").isdigit() for p in parts):
            raise SettingsError("allowed_user_ids: comma separated numeric ids")
        value = ",".join(parts)
    if key == "language" and value and not re.fullmatch(r"[a-z]{2,3}", value):
        raise SettingsError("language: ISO code like 'ru' or empty for auto")
    return value


class Storage:
    def __init__(self, path: Path):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS stats_daily (
                day TEXT PRIMARY KEY,
                ok INTEGER NOT NULL DEFAULT 0,
                failed INTEGER NOT NULL DEFAULT 0,
                cancelled INTEGER NOT NULL DEFAULT 0,
                proc_sec REAL NOT NULL DEFAULT 0,
                audio_sec REAL NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS failures_daily (
                day TEXT NOT NULL, kind TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (day, kind)
            );
            """
        )
        self._db.commit()

    # ---- settings -------------------------------------------------------
    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            rows = dict(self._db.execute("SELECT key, value FROM settings").fetchall())
        out = {}
        for key, (_typ, default, _rule) in SETTINGS_SCHEMA.items():
            out[key] = json.loads(rows[key]) if key in rows else default
        return out

    def update_settings(self, changes: dict[str, Any]) -> dict[str, Any]:
        clean = {k: validate_setting(k, v) for k, v in changes.items()}
        with self._lock:
            self._db.executemany(
                "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                [(k, json.dumps(v)) for k, v in clean.items()],
            )
            self._db.commit()
        return self.get_settings()

    # ---- stats ----------------------------------------------------------
    def record_job(self, outcome: str, proc_sec: float = 0.0, audio_sec: float = 0.0, failure_kind: str | None = None) -> None:
        assert outcome in {"ok", "failed", "cancelled"}
        day = date.today().isoformat()
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO stats_daily(day) VALUES (?)", (day,))
            self._db.execute(
                f"UPDATE stats_daily SET {outcome} = {outcome} + 1, proc_sec = proc_sec + ?, audio_sec = audio_sec + ? WHERE day = ?",
                (proc_sec if outcome == "ok" else 0.0, audio_sec if outcome == "ok" else 0.0, day),
            )
            if failure_kind:
                self._db.execute(
                    "INSERT INTO failures_daily(day, kind, count) VALUES (?, ?, 1) "
                    "ON CONFLICT(day, kind) DO UPDATE SET count = count + 1",
                    (day, failure_kind),
                )
            self._db.commit()

    def stats(self, days: int = 14) -> dict[str, Any]:
        since = (date.today() - timedelta(days=days - 1)).isoformat()
        with self._lock:
            tot = self._db.execute(
                "SELECT COALESCE(SUM(ok),0), COALESCE(SUM(failed),0), COALESCE(SUM(cancelled),0), "
                "COALESCE(SUM(proc_sec),0), COALESCE(SUM(audio_sec),0) FROM stats_daily"
            ).fetchone()
            daily = self._db.execute(
                "SELECT day, ok, failed, cancelled FROM stats_daily WHERE day >= ? ORDER BY day", (since,)
            ).fetchall()
            fails = self._db.execute(
                "SELECT kind, SUM(count) FROM failures_daily WHERE day >= ? GROUP BY kind ORDER BY 2 DESC", (since,)
            ).fetchall()
        by_day = {d: (ok, f, c) for d, ok, f, c in daily}
        series = []
        for i in range(days):
            d = (date.today() - timedelta(days=days - 1 - i)).isoformat()
            ok, f, c = by_day.get(d, (0, 0, 0))
            series.append({"day": d, "ok": ok, "failed": f, "cancelled": c})
        ok, failed, cancelled, proc, audio = tot
        return {
            "total_ok": ok,
            "total_failed": failed,
            "total_cancelled": cancelled,
            "avg_processing_sec": round(proc / ok, 1) if ok else None,
            "total_audio_min": round(audio / 60, 1),
            "daily": series,
            "failures": [{"kind": k, "count": n} for k, n in fails],
        }
