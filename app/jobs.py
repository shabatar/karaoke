"""In-memory job queue. Jobs never touch disk except a temporary working directory
which is removed as soon as the job finishes (successfully or not)."""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError
from aiogram.types import FSInputFile

from .config import Env
from .i18n import progress_bar, t
from .pipeline.errors import Cancelled, PipelineError
from .pipeline.run import Reporter, Result, run_pipeline
from .storage import SETTINGS_SCHEMA, SettingsError, Storage, validate_setting

log = logging.getLogger(__name__)

PURGE_AFTER = 600  # forget finished jobs after 10 minutes (seconds); subclasses may override


class Stage(str, Enum):
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    SEPARATING = "separating"
    TRANSCRIBING = "transcribing"
    ALIGNING = "aligning"
    BACKGROUND = "background"
    RENDERING = "rendering"
    SENDING = "sending"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


FINAL = {Stage.DONE, Stage.FAILED, Stage.CANCELLED}


@dataclass(eq=False)
class Job:
    user_id: int
    chat_id: int
    lang: str
    url: str | None
    source: str  # "chat" | "app"
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    stage: Stage = Stage.QUEUED
    progress: float = 0.0
    error: str | None = None
    error_params: dict = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    status_message_id: int | None = None
    cancel_requested: bool = False
    options: dict = field(default_factory=dict)  # per-video choices (background, chords), in memory only

    @property
    def active(self) -> bool:
        return self.stage not in FINAL

    def public(self, position: int) -> dict:
        """Status for the owner (Mini App)."""
        return {"id": self.id, "stage": self.stage.value, "progress": round(self.progress, 3), "position": position,
                "error": self.error, "detail": self.error_params.get("reason")}

    def anonymous(self, position: int) -> dict:
        """Status for the admin page: no user, chat or video information."""
        now = time.time()
        return {"id": self.id[:6], "full_id": self.id, "stage": self.stage.value, "progress": round(self.progress, 3),
                "position": position, "source": self.source,
                "waiting_sec": round((self.started_at or now) - self.created_at),
                "running_sec": round(now - self.started_at) if self.started_at and self.active else None}


class LimitError(Exception):
    def __init__(self, key: str, **params):
        super().__init__(key)
        self.key, self.params = key, params


# settings a user may choose per video
USER_OPTIONS = ("background_mode", "ai_image_style", "ai_max_images", "background_scene", "chords")
_AI_KEYS = ("ai_image_style", "ai_max_images")


def clean_options(raw: dict | None, settings: dict) -> dict:
    """Keep only valid, permitted per-video options (invalid values are silently dropped)."""
    if not raw or not settings.get("user_options", True):
        return {}
    out = {}
    for key, value in raw.items():
        if key not in USER_OPTIONS:
            continue
        try:
            out[key] = validate_setting(key, value)
        except SettingsError:
            continue
    if not settings.get("user_ai", True) and settings["background_mode"] != "ai":
        if out.get("background_mode") == "ai":
            out.pop("background_mode")
        for key in _AI_KEYS:
            out.pop(key, None)
    if "ai_max_images" in out:  # users can ask for fewer images than the admin limit, never more
        out["ai_max_images"] = min(out["ai_max_images"], settings["ai_max_images"])
    return out


def options_info(settings: dict) -> dict:
    """What the front-ends need to show the per-video options form."""
    ai = settings.get("user_ai", True) or settings["background_mode"] == "ai"
    choices = {k: list(SETTINGS_SCHEMA[k][2]) for k in USER_OPTIONS if isinstance(SETTINGS_SCHEMA[k][2], tuple)
               and k != "ai_max_images"}
    if not ai:
        choices["background_mode"] = ["procedural"]
    return {"enabled": bool(settings.get("user_options", True)), "ai": ai,
            "defaults": {k: settings[k] for k in USER_OPTIONS}, "choices": choices,
            "max_images": settings["ai_max_images"]}


def parse_ids(raw: str) -> set[int]:
    return {int(x) for x in re.split(r"[,\s]+", raw or "") if x.strip().lstrip("-").isdigit()}


class JobManager:
    def __init__(self, bot: Bot | None, storage: Storage, env: Env):
        self.bot, self.storage, self.env = bot, storage, env
        self.jobs: dict[str, Job] = {}
        self._pending: list[Job] = []
        self._cond = asyncio.Condition()
        self._tasks: list[asyncio.Task] = []
        self._last_text: dict[str, str] = {}
        self._running = 0
        self.purge_after = PURGE_AFTER

    # ---- lifecycle ------------------------------------------------------
    async def start(self) -> None:
        for _ in range(self.env.workers):
            self._tasks.append(asyncio.create_task(self._worker()))
        self._tasks.append(asyncio.create_task(self._status_loop()))
        self._tasks.append(asyncio.create_task(self._janitor()))

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for job in list(self.jobs.values()):
            job.cancel_requested = True

    # ---- queries --------------------------------------------------------
    def position(self, job: Job) -> int:
        try:
            return self._pending.index(job) + 1
        except ValueError:
            return 0

    def active_for_user(self, user_id: int) -> list[Job]:
        return [j for j in self.jobs.values() if j.user_id == user_id and j.active]

    def snapshot(self) -> dict:
        active = [j for j in self.jobs.values() if j.active]
        active.sort(key=lambda j: j.created_at)
        return {"queued": len(self._pending), "running": self._running, "workers": self.env.workers,
                "jobs": [j.anonymous(self.position(j)) for j in active]}

    # ---- commands -------------------------------------------------------
    async def submit(self, *, user_id: int, chat_id: int, url: str, lang: str, source: str,
                     reply_to: int | None = None, options: dict | None = None,
                     status_message_id: int | None = None) -> Job:
        s = self.storage.get_settings()
        if not s["bot_enabled"]:
            raise LimitError("disabled")
        allowed = parse_ids(s["allowed_user_ids"])
        if allowed and user_id not in allowed:
            raise LimitError("not_allowed")
        if len(self.active_for_user(user_id)) >= s["per_user_limit"]:
            raise LimitError("busy")
        if len(self._pending) >= s["max_queue"]:
            raise LimitError("queue_full")

        job = Job(user_id=user_id, chat_id=chat_id, lang=lang, url=url, source=source,
                  options=clean_options(options, s), status_message_id=status_message_id)
        await self._announce(job, reply_to)
        self.jobs[job.id] = job
        async with self._cond:
            self._pending.append(job)
            self._cond.notify()
        return job

    async def cancel(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if not job or not job.active:
            return False
        job.cancel_requested = True
        if job in self._pending:
            self._pending.remove(job)
            await self._finish(job, Stage.CANCELLED)
        return True

    # ---- delivery hooks (overridden by LocalJobManager) -------------------
    async def _announce(self, job: Job, reply_to: int | None) -> None:
        """Post the initial status message in the user's chat (or reuse the options card)."""
        if job.status_message_id:
            await self._push_status(job, text=t(job.lang, "queued", pos=len(self._pending) + 1))
            return
        try:
            msg = await self.bot.send_message(job.chat_id, t(job.lang, "queued", pos=len(self._pending) + 1),
                                              reply_to_message_id=reply_to)
        except TelegramForbiddenError as e:
            raise LimitError("start_bot") from e
        except TelegramBadRequest as e:  # e.g. chat not found: the user never started the bot
            raise LimitError("start_bot") from e
        job.status_message_id = msg.message_id

    async def _deliver(self, job: Job, result: Result) -> None:
        await self.bot.send_video(
            job.chat_id,
            FSInputFile(result.video, filename=video_filename(result)),
            caption=t(job.lang, "done_caption", title=_html(display_title(result))),
            duration=int(result.duration), width=result.width, height=result.height,
            supports_streaming=True, request_timeout=1200,
        )

    def _forget(self, job: Job) -> None:
        """Called when a finished job is purged from memory."""

    # ---- internals ------------------------------------------------------
    async def _worker(self) -> None:
        while True:
            async with self._cond:
                await self._cond.wait_for(lambda: bool(self._pending))
                job = self._pending.pop(0)
            self._running += 1
            try:
                await self._run(job)
            finally:
                self._running -= 1

    async def _run(self, job: Job) -> None:
        settings = self.storage.get_settings()
        settings.update(job.options)
        job.started_at = time.time()
        job.stage = Stage.DOWNLOADING
        workdir = Path(tempfile.mkdtemp(prefix="karaoke-", dir=self.env.work_dir))

        def on_update(stage: str, overall: float) -> None:
            job.stage = Stage(stage)
            job.progress = overall

        reporter = Reporter(on_update, lambda: job.cancel_requested)
        url, job.url = job.url, None  # the URL only lives on the worker's stack from now on
        try:
            result = await asyncio.to_thread(
                run_pipeline, url, workdir, settings, reporter, device=self.env.device, fonts_dir=self.env.fonts_dir,
                size_limit_mb=self.env.upload_limit_mb, cookies_file=self.env.cookies_file,
            )
            del url
            if job.cancel_requested:
                raise Cancelled()
            job.stage, job.progress = Stage.SENDING, 0.98
            await self._push_status(job)
            await self._deliver(job, result)
            await self._finish(job, Stage.DONE, audio_sec=result.duration)
        except Cancelled:
            await self._finish(job, Stage.CANCELLED)
        except PipelineError as e:
            if e.params.get("reason"):  # reason text has the video id stripped
                log.warning("job %s failed: %s - %s", job.id, e.key, e.params["reason"])
            await self._finish(job, Stage.FAILED, error=e.key, params=e.params)
        except TelegramForbiddenError:
            await self._finish(job, Stage.FAILED, error="start_bot")
        except Exception as e:  # never log the URL or user data
            log.error("job %s failed: %s", job.id, type(e).__name__, exc_info=self.env.debug)
            await self._finish(job, Stage.FAILED, error="internal")
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    async def _finish(self, job: Job, stage: Stage, *, error: str | None = None, params: dict | None = None,
                      audio_sec: float = 0.0) -> None:
        job.stage, job.error, job.error_params = stage, error, params or {}
        job.finished_at = time.time()
        job.url = None
        if stage == Stage.DONE:
            job.progress = 1.0
            self.storage.record_job("ok", proc_sec=job.finished_at - (job.started_at or job.created_at), audio_sec=audio_sec)
            await self._delete_status(job)
        else:
            self.storage.record_job("cancelled" if stage == Stage.CANCELLED else "failed", failure_kind=error)
            await self._push_status(job)

    def _status_text(self, job: Job) -> str:
        if job.stage == Stage.QUEUED:
            return t(job.lang, "queued", pos=max(1, self.position(job)))
        if job.stage == Stage.CANCELLED:
            return t(job.lang, "cancelled")
        if job.stage == Stage.FAILED:
            return t(job.lang, f"err_{job.error or 'internal'}", **job.error_params)
        return f"{t(job.lang, job.stage.value)}\n{progress_bar(job.progress)}"

    async def _push_status(self, job: Job, text: str | None = None) -> None:
        if not job.status_message_id:
            return
        text = text or self._status_text(job)
        if self._last_text.get(job.id) == text:
            return
        self._last_text[job.id] = text
        try:
            await self.bot.edit_message_text(text, chat_id=job.chat_id, message_id=job.status_message_id)
        except TelegramAPIError:
            pass  # not modified / message deleted / rate limited - progress is best effort

    async def _delete_status(self, job: Job) -> None:
        if job.status_message_id:
            try:
                await self.bot.delete_message(job.chat_id, job.status_message_id)
            except TelegramAPIError:
                pass

    async def _status_loop(self) -> None:
        while True:
            await asyncio.sleep(3)
            for job in [j for j in self.jobs.values() if j.active]:
                await self._push_status(job)

    async def _janitor(self) -> None:
        while True:
            await asyncio.sleep(60)
            now = time.time()
            for jid, job in list(self.jobs.items()):
                if not job.active and job.finished_at and now - job.finished_at > self.purge_after:
                    self.jobs.pop(jid, None)
                    self._last_text.pop(jid, None)
                    self._forget(job)


def display_title(result: Result) -> str:
    artist = result.artist
    return f"{artist} - {result.title}" if artist and artist.lower() not in result.title.lower() else result.title


def video_filename(result: Result) -> str:
    safe = re.sub(r"[^\w\s\-().,]", "", result.title, flags=re.UNICODE).strip()[:60] or "karaoke"
    return f"{safe} (karaoke).mp4"


def _html(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
