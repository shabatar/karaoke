"""Entry point: runs the Telegram bot (long polling) and the web server in one event loop."""
from __future__ import annotations

import asyncio
import logging

import uvicorn

from .bot import build_dispatcher, make_bot, setup_bot_ui
from .config import load_env
from .jobs import JobManager
from .storage import Storage
from .web.server import create_app


async def main() -> None:
    env = load_env()
    logging.basicConfig(level=logging.DEBUG if env.debug else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # aiogram's update logs carry no message content, but keep them quiet anyway
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)
    log = logging.getLogger("karaoke")

    storage = Storage(env.data_dir / "karaoke.db")
    bot = make_bot(env)
    jobs = JobManager(bot, storage, env)
    dp = build_dispatcher(jobs, storage, env)
    app = create_app(env, storage, jobs)

    await setup_bot_ui(bot, env)
    await jobs.start()
    server = uvicorn.Server(uvicorn.Config(app, host=env.host, port=env.port, log_level="warning", access_log=False))
    polling = asyncio.create_task(dp.start_polling(bot, handle_signals=False))
    log.info("bot started (device=%s, workers=%d); web on %s:%d", env.device, env.workers, env.host, env.port)
    try:
        await server.serve()  # returns on SIGINT/SIGTERM
    finally:
        await dp.stop_polling()
        polling.cancel()
        await jobs.stop()
        await bot.session.close()


def run() -> None:
    asyncio.run(main())


if __name__ == "__main__":
    run()
