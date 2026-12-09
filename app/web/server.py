"""HTTP side: admin dashboard (HTTP Basic auth) and Telegram Mini App API (initData auth)."""
from __future__ import annotations

import asyncio
import os
import secrets
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel

from ..config import Env
from ..i18n import lang_of
from ..jobs import JobManager, LimitError, options_info
from ..pipeline.download import extract_url
from ..pipeline.preview import render_preview
from ..storage import SETTINGS_SCHEMA, Range, SettingsError, Storage, validate_setting
from ..telegram_auth import InitDataError, validate_init_data

STATIC = Path(__file__).parent / "static"


class SubmitBody(BaseModel):
    url: str
    options: dict[str, Any] | None = None  # per-video choices, see jobs.USER_OPTIONS


def create_app(env: Env, storage: Storage, jobs: JobManager) -> FastAPI:
    app = FastAPI(title="Karaoke bot", docs_url=None, redoc_url=None, openapi_url=None)
    basic = HTTPBasic(auto_error=False)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Cache-Control"] = "no-store"
        if request.url.path.startswith("/admin"):
            resp.headers["X-Frame-Options"] = "DENY"
        return resp

    # ---- auth helpers ---------------------------------------------------
    def admin(creds: HTTPBasicCredentials | None = Depends(basic)) -> None:
        if env.local and not env.admin_password:
            return  # local test mode without a password: open (server is bound to localhost)
        if not env.admin_password:
            raise HTTPException(404)
        ok = creds is not None and secrets.compare_digest(creds.username.encode(), env.admin_user.encode()) \
            and secrets.compare_digest(creds.password.encode(), env.admin_password.encode())
        if not ok:
            raise HTTPException(401, headers={"WWW-Authenticate": 'Basic realm="karaoke-admin"'})

    def tg_user(x_telegram_init_data: str = Header(default="")) -> dict:
        try:
            data = validate_init_data(x_telegram_init_data, env.bot_token)
        except InitDataError as e:
            raise HTTPException(401, "invalid init data") from e
        user = data.get("user")
        if not isinstance(user, dict) or "id" not in user:
            raise HTTPException(401, "no user")
        return user

    # ---- misc -----------------------------------------------------------
    @app.get("/healthz")
    async def healthz() -> dict:
        return {"ok": True, **{k: v for k, v in jobs.snapshot().items() if k != "jobs"}}

    # ---- admin ----------------------------------------------------------
    @app.get("/admin", dependencies=[Depends(admin)])
    async def admin_page() -> FileResponse:
        return FileResponse(STATIC / "admin.html")

    @app.get("/admin/api/overview", dependencies=[Depends(admin)])
    async def overview() -> dict:
        return {
            "stats": storage.stats(),
            "queue": jobs.snapshot(),
            "settings": storage.get_settings(),
            "schema": {k: {"type": typ.__name__, "default": default,
                           "choices": list(rule) if isinstance(rule, tuple) and not isinstance(rule, Range) else None,
                           "range": list(rule) if isinstance(rule, Range) else None}
                       for k, (typ, default, rule) in SETTINGS_SCHEMA.items()},
            "env": {"device": env.device, "workers": env.workers, "upload_limit_mb": env.upload_limit_mb,
                    "mini_app": bool(env.public_url and env.public_url.startswith("https://")),
                    "local_bot_api": bool(env.telegram_api_url),
                    "anthropic_key": bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN")),
                    "openai_key": bool(os.getenv("OPENAI_API_KEY"))},
        }

    @app.put("/admin/api/settings", dependencies=[Depends(admin)])
    async def put_settings(changes: dict[str, Any]) -> dict:
        try:
            return storage.update_settings(changes)
        except SettingsError as e:
            raise HTTPException(422, str(e)) from e

    @app.post("/admin/api/jobs/{job_id}/cancel", dependencies=[Depends(admin)])
    async def admin_cancel(job_id: str) -> dict:
        return {"cancelled": await jobs.cancel(job_id)}

    @app.post("/admin/api/preview", dependencies=[Depends(admin)])
    async def preview(changes: dict[str, Any]) -> Response:
        settings = storage.get_settings()
        try:
            settings.update({k: validate_setting(k, v) for k, v in changes.items()})
        except SettingsError as e:
            raise HTTPException(422, str(e)) from e
        try:
            jpg = await asyncio.to_thread(render_preview, settings, env.fonts_dir)
        except Exception as e:
            raise HTTPException(500, "preview failed") from e
        return Response(jpg, media_type="image/jpeg")

    # ---- mini app -------------------------------------------------------
    @app.get("/app")
    async def mini_app() -> FileResponse:
        return FileResponse(STATIC / "miniapp.html")

    @app.post("/api/app/jobs")
    async def app_submit(body: SubmitBody, user: dict = Depends(tg_user)) -> JSONResponse:
        url = extract_url(body.url)
        lang = lang_of(user.get("language_code"))
        if not url:
            return JSONResponse({"error": "no_link"}, status_code=400)
        try:
            job = await jobs.submit(user_id=int(user["id"]), chat_id=int(user["id"]), url=url, lang=lang, source="app",
                                    options=body.options)
        except LimitError as e:
            return JSONResponse({"error": e.key, "params": e.params}, status_code=409)
        return JSONResponse(job.public(jobs.position(job)))

    @app.get("/api/app/jobs")
    async def app_jobs(user: dict = Depends(tg_user)) -> dict:
        mine = sorted((j for j in jobs.jobs.values() if j.user_id == int(user["id"])), key=lambda j: j.created_at)
        s = storage.get_settings()
        return {"jobs": [j.public(jobs.position(j)) for j in mine[-5:]],
                "max_duration_min": s["max_duration_sec"] // 60, "options": options_info(s)}

    @app.post("/api/app/jobs/{job_id}/cancel")
    async def app_cancel(job_id: str, user: dict = Depends(tg_user)) -> dict:
        job = jobs.jobs.get(job_id)
        if not job or job.user_id != int(user["id"]):
            raise HTTPException(404)
        return {"cancelled": await jobs.cancel(job_id)}

    return app
