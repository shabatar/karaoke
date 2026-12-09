"""Process-level configuration, read once from environment variables (.env supported)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover - dotenv is optional
    pass


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Env:
    bot_token: str
    admin_password: str
    admin_user: str
    public_url: str | None  # public HTTPS base URL, needed for the Mini App
    host: str
    port: int
    data_dir: Path
    work_dir: Path | None
    telegram_api_url: str | None  # optional local Bot API server (lifts the 50 MB upload limit)
    workers: int
    device: str
    fonts_dir: str
    cookies_file: str | None
    debug: bool
    local: bool = False  # browser-only test mode (no Telegram)

    @property
    def upload_limit_mb(self) -> int:
        # Cloud Bot API allows 50 MB uploads; a local Bot API server allows 2000 MB.
        return 1900 if self.telegram_api_url else 49


def _detect_device() -> str:
    wanted = os.getenv("DEVICE", "auto").lower()
    if wanted != "auto":
        return wanted
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def load_env(local: bool = False) -> Env:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token and not local:
        raise SystemExit("BOT_TOKEN is not set (see .env.example)")
    data_dir = Path(os.getenv("DATA_DIR", "./data")).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    work_dir = os.getenv("WORK_DIR")
    if work_dir:
        Path(work_dir).mkdir(parents=True, exist_ok=True)
    public_url = os.getenv("PUBLIC_URL", "").strip().rstrip("/") or None
    return Env(
        bot_token=token,
        admin_password=os.getenv("ADMIN_PASSWORD", ""),
        admin_user=os.getenv("ADMIN_USER", "admin"),
        public_url=public_url,
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8080")),
        data_dir=data_dir,
        work_dir=Path(work_dir).resolve() if work_dir else None,
        telegram_api_url=os.getenv("TELEGRAM_API_URL", "").strip() or None,
        workers=max(1, int(os.getenv("WORKERS", "1"))),
        device=_detect_device(),
        fonts_dir=os.getenv("FONTS_DIR", "/usr/share/fonts"),
        cookies_file=os.getenv("YTDLP_COOKIES_FILE") or None,
        debug=_bool("DEBUG"),
        local=local,
    )
