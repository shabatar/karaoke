"""Browser-only test mode: paste a YouTube link in a local web page and get the karaoke video back.

No Telegram involved. Run with:  python -m app.local   (then open http://localhost:8080)

The finished video is kept in a temporary folder only until you discard it, or for 30 minutes,
whichever comes first; all intermediate files are deleted as soon as the job finishes.
"""
from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
from pathlib import Path

import uvicorn
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, JSONResponse

from .config import Env, load_env
from .jobs import Job, JobManager, LimitError, display_title, options_info, video_filename
from .pipeline.download import extract_url
from .pipeline.run import Result
from .storage import Storage
from .web.server import STATIC, SubmitBody, create_app

LOCAL_USER = 0
HOLD_SEC = 1800


class LocalJobManager(JobManager):
    """Same queue and pipeline, but results are held for the browser instead of sent to Telegram."""

    def __init__(self, storage: Storage, env: Env):
        super().__init__(None, storage, env)
        self.purge_after = HOLD_SEC
        self.hold_dir = Path(tempfile.mkdtemp(prefix="karaoke-results-", dir=env.work_dir))
        self.results: dict[str, dict] = {}

    async def _announce(self, job: Job, reply_to: int | None) -> None:
        pass

    async def _deliver(self, job: Job, result: Result) -> None:
        dest = self.hold_dir / f"{job.id}.mp4"
        shutil.move(result.video, dest)
        self.results[job.id] = {"path": dest, "title": display_title(result), "filename": video_filename(result),
                                "duration": round(result.duration), "language": result.language, "lyrics": result.lyrics_source,
                                "precise_lines": result.precise_lines, "background": result.background,
                                "chords": result.chords,
                                "size_mb": round(dest.stat().st_size / 1e6, 1)}

    def _forget(self, job: Job) -> None:
        self.discard(job.id)

    def discard(self, job_id: str) -> bool:
        res = self.results.pop(job_id, None)
        if res:
            res["path"].unlink(missing_ok=True)
        return res is not None

    async def stop(self) -> None:
        await super().stop()
        shutil.rmtree(self.hold_dir, ignore_errors=True)


def local_router(jobs: LocalJobManager) -> APIRouter:
    r = APIRouter()

    def view(job: Job) -> dict:
        data = job.public(jobs.position(job))
        res = jobs.results.get(job.id)
        if res:
            data["result"] = {k: v for k, v in res.items() if k != "path"}
        return data

    @r.get("/")
    async def page() -> FileResponse:
        return FileResponse(STATIC / "local.html")

    @r.post("/api/local/jobs")
    async def submit(body: SubmitBody) -> JSONResponse:
        url = extract_url(body.url)
        if not url:
            return JSONResponse({"error": "no_link"}, status_code=400)
        try:
            job = await jobs.submit(user_id=LOCAL_USER, chat_id=LOCAL_USER, url=url, lang="en", source="local",
                                    options=body.options)
        except LimitError as e:
            return JSONResponse({"error": e.key, "params": e.params}, status_code=409)
        return JSONResponse(view(job))

    @r.get("/api/local/jobs")
    async def list_jobs() -> dict:
        mine = sorted(jobs.jobs.values(), key=lambda j: j.created_at, reverse=True)
        s = jobs.storage.get_settings()
        return {"jobs": [view(j) for j in mine], "max_duration_min": s["max_duration_sec"] // 60,
                "options": options_info(s)}

    @r.get("/api/local/jobs/{job_id}/video")
    async def video(job_id: str, download: bool = False) -> FileResponse:
        res = jobs.results.get(job_id)
        if not res or not res["path"].exists():
            raise HTTPException(404)
        return FileResponse(res["path"], media_type="video/mp4", filename=res["filename"],
                            content_disposition_type="attachment" if download else "inline")

    @r.post("/api/local/jobs/{job_id}/cancel")
    async def cancel(job_id: str) -> dict:
        return {"cancelled": await jobs.cancel(job_id)}

    @r.delete("/api/local/jobs/{job_id}")
    async def delete(job_id: str) -> dict:
        await jobs.cancel(job_id)
        jobs.discard(job_id)
        jobs.jobs.pop(job_id, None)
        return {"deleted": True}

    return r


async def main() -> None:
    env = load_env(local=True)
    logging.basicConfig(level=logging.DEBUG if env.debug else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    storage = Storage(env.data_dir / "karaoke.db")
    s = storage.get_settings()
    if s["per_user_limit"] < 3:  # one local "user" - allow queueing a few songs
        storage.update_settings({"per_user_limit": 3})
    jobs = LocalJobManager(storage, env)
    app = create_app(env, storage, jobs)
    app.include_router(local_router(jobs))
    await jobs.start()
    logging.getLogger("karaoke").info("local mode on http://localhost:%d (device=%s)", env.port, env.device)
    server = uvicorn.Server(uvicorn.Config(app, host=env.host, port=env.port, log_level="warning", access_log=False))
    try:
        await server.serve()
    finally:
        await jobs.stop()


if __name__ == "__main__":
    asyncio.run(main())
