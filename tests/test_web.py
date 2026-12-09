"""Smoke tests for the admin + Mini App HTTP API with a fake Telegram bot (no workers started)."""
import base64
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("aiogram")
from fastapi.testclient import TestClient  # noqa: E402

from app.config import Env  # noqa: E402
from app.jobs import JobManager  # noqa: E402
from app.storage import Storage  # noqa: E402
from app.web.server import create_app  # noqa: E402
from tests.test_auth import TOKEN, sign  # noqa: E402


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((chat_id, text))
        return SimpleNamespace(message_id=len(self.sent))

    async def edit_message_text(self, *a, **kw):
        pass


@pytest.fixture
def client(tmp_path: Path):
    env = Env(bot_token=TOKEN, admin_password="pw", admin_user="admin", public_url="https://example.org",
              host="127.0.0.1", port=0, data_dir=tmp_path, work_dir=None, telegram_api_url=None, workers=1,
              device="cpu", fonts_dir="/usr/share/fonts", cookies_file=None, debug=False)
    storage = Storage(tmp_path / "db.sqlite")
    bot = FakeBot()
    jobs = JobManager(bot, storage, env)
    c = TestClient(create_app(env, storage, jobs))
    c.bot = bot
    c.jobs = jobs
    return c


def auth_header(user_id=7):
    data = sign({"auth_date": str(int(time.time())), "user": json.dumps({"id": user_id, "language_code": "ru"})})
    return {"X-Telegram-Init-Data": data}


def test_admin_requires_auth(client):
    assert client.get("/admin").status_code == 401
    basic = "Basic " + base64.b64encode(b"admin:pw").decode()
    r = client.get("/admin/api/overview", headers={"Authorization": basic})
    assert r.status_code == 200 and r.json()["settings"]["video_height"] == 720
    r = client.put("/admin/api/settings", json={"font_size": 999}, headers={"Authorization": basic})
    assert r.status_code == 422
    r = client.put("/admin/api/settings", json={"font_size": 70}, headers={"Authorization": basic})
    assert r.json()["font_size"] == 70


def test_mini_app_flow(client):
    assert client.post("/api/app/jobs", json={"url": "x"}).status_code == 401
    r = client.post("/api/app/jobs", json={"url": "nope"}, headers=auth_header())
    assert r.status_code == 400 and r.json()["error"] == "no_link"
    r = client.post("/api/app/jobs", json={"url": "https://youtu.be/dQw4w9WgXcQ"}, headers=auth_header())
    assert r.status_code == 200 and r.json()["stage"] == "queued" and r.json()["position"] == 1
    job_id = r.json()["id"]
    assert client.bot.sent[0][0] == 7  # status message goes to the user's chat
    # per-user limit
    r = client.post("/api/app/jobs", json={"url": "https://youtu.be/dQw4w9WgXcQ"}, headers=auth_header())
    assert r.status_code == 409 and r.json()["error"] == "busy"
    # another user can't see or cancel it
    assert client.get("/api/app/jobs", headers=auth_header(8)).json()["jobs"] == []
    assert client.post(f"/api/app/jobs/{job_id}/cancel", headers=auth_header(8)).status_code == 404
    assert client.post(f"/api/app/jobs/{job_id}/cancel", headers=auth_header()).json()["cancelled"] is True
    assert client.get("/api/app/jobs", headers=auth_header()).json()["jobs"][0]["stage"] == "cancelled"


def test_pages_served(client):
    assert "telegram-web-app.js" in client.get("/app").text
    assert client.get("/healthz").json()["ok"] is True



def test_mini_app_options(client):
    info = client.get("/api/app/jobs", headers=auth_header()).json()["options"]
    assert info["enabled"] and "guitar" in info["choices"]["chords"]
    r = client.post("/api/app/jobs", json={"url": "https://youtu.be/dQw4w9WgXcQ",
                                           "options": {"chords": "piano", "font_size": 99}}, headers=auth_header(9))
    assert r.status_code == 200
    assert client.jobs.jobs[r.json()["id"]].options == {"chords": "piano"}  # non-user settings are ignored
