"""Local browser mode: submit, deliver (fake pipeline), stream, discard."""
import asyncio
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("aiogram")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import Env  # noqa: E402
from app.local import LocalJobManager, local_router  # noqa: E402
from app.pipeline.run import Result  # noqa: E402
from app.storage import Storage  # noqa: E402


def test_local_flow(tmp_path: Path):
    env = Env(bot_token="", admin_password="", admin_user="admin", public_url=None, host="127.0.0.1", port=0,
              data_dir=tmp_path, work_dir=tmp_path, telegram_api_url=None, workers=1, device="cpu",
              fonts_dir="/usr/share/fonts", cookies_file=None, debug=False, local=True)
    jobs = LocalJobManager(Storage(tmp_path / "db.sqlite"), env)
    app = FastAPI()
    app.include_router(local_router(jobs))
    c = TestClient(app)

    assert c.post("/api/local/jobs", json={"url": "nope"}).json()["error"] == "no_link"
    job = c.post("/api/local/jobs", json={"url": "https://youtu.be/dQw4w9WgXcQ"}).json()
    assert job["stage"] == "queued"

    # simulate the worker finishing
    video = tmp_path / "karaoke.mp4"
    video.write_bytes(b"\x00" * 1000)
    j = jobs.jobs[job["id"]]
    res = Result(video=video, title="Song", artist="Band", duration=61, width=1280, height=720, language="en")
    asyncio.run(jobs._deliver(j, res))
    held = jobs.results[j.id]["path"]
    assert held.exists() and not video.exists()

    listed = c.get("/api/local/jobs").json()["jobs"][0]
    assert listed["result"]["title"] == "Band - Song" and "path" not in listed["result"]
    r = c.get(f"/api/local/jobs/{j.id}/video?download=1")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]

    c.delete(f"/api/local/jobs/{j.id}")
    assert not held.exists() and c.get(f"/api/local/jobs/{j.id}/video").status_code == 404
