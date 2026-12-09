"""Telegram bot handlers (aiogram 3)."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ChatType, ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonWebApp,
    Message,
    WebAppInfo,
)

from .config import Env
from .i18n import lang_of, t
from .jobs import JobManager, LimitError, clean_options, options_info
from .pipeline.download import extract_url
from .storage import Storage


def make_bot(env: Env) -> Bot:
    session = None
    if env.telegram_api_url:
        session = AiohttpSession(api=TelegramAPIServer.from_base(env.telegram_api_url, is_local=True))
    return Bot(env.bot_token, session=session, default=DefaultBotProperties(parse_mode=ParseMode.HTML))


def webapp_url(env: Env) -> str | None:
    return f"{env.public_url}/app" if env.public_url and env.public_url.startswith("https://") else None


async def setup_bot_ui(bot: Bot, env: Env) -> None:
    for lang in ("en", "ru"):
        await bot.set_my_commands(
            [BotCommand(command="start", description="Start" if lang == "en" else "Начать"),
             BotCommand(command="help", description="Help" if lang == "en" else "Помощь"),
             BotCommand(command="cancel", description="Cancel" if lang == "en" else "Отменить")],
            language_code=None if lang == "en" else lang,
        )
    url = webapp_url(env)
    if url:
        await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="🎤 Karaoke", web_app=WebAppInfo(url=url)))


CARD_TTL = 900  # seconds an options card stays usable (the link lives in memory only until then)
STYLES = ("dreamy", "cinematic", "watercolor", "anime", "oil", "minimal")
CHORDS = ("off", "names", "guitar", "ukulele", "piano")


@dataclass
class Pending:
    """A link waiting for the user to press "Make karaoke". Memory only, dropped after CARD_TTL."""
    url: str
    user_id: int
    lang: str
    reply_to: int
    options: dict
    created: float = field(default_factory=time.monotonic)


def card_text(lang: str, o: dict) -> str:
    bg = t(lang, "opt_ai") + f" · {t(lang, 'opt_style_' + o['ai_image_style'])}" if o["background_mode"] == "ai" \
        else t(lang, "opt_procedural")
    return t(lang, "setup", bg=bg, chords=t(lang, f"opt_chords_{o['chords']}"))


def card_keyboard(lang: str, o: dict, ai_allowed: bool) -> InlineKeyboardMarkup:
    def btn(label: str, key: str, value: str) -> InlineKeyboardButton:
        mark = "✅ " if str(o.get(key)) == value else ""
        return InlineKeyboardButton(text=mark + label, callback_data=f"o|{key}|{value}")

    rows = []
    if ai_allowed:
        rows.append([btn("🎨 " + t(lang, "opt_procedural"), "background_mode", "procedural"),
                     btn("🖼 " + t(lang, "opt_ai"), "background_mode", "ai")])
        if o["background_mode"] == "ai":
            styles = [btn(t(lang, f"opt_style_{s}"), "ai_image_style", s) for s in STYLES]
            rows += [styles[:3], styles[3:]]
    rows.append([btn(t(lang, "opt_chords_off"), "chords", "off"), btn(t(lang, "opt_chords_names"), "chords", "names")])
    rows.append([btn("🎸 " + t(lang, "opt_chords_guitar"), "chords", "guitar"),
                 btn("🪕 " + t(lang, "opt_chords_ukulele"), "chords", "ukulele"),
                 btn("🎹 " + t(lang, "opt_chords_piano"), "chords", "piano")])
    rows.append([InlineKeyboardButton(text=t(lang, "btn_go"), callback_data="go"),
                 InlineKeyboardButton(text=t(lang, "btn_close"), callback_data="close")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_dispatcher(jobs: JobManager, storage: Storage, env: Env) -> Dispatcher:
    router = Router()
    router.message.filter(F.chat.type == ChatType.PRIVATE)
    pending: dict[tuple[int, int], Pending] = {}  # (chat id, card message id) -> link waiting for "go"

    def expire() -> None:
        now = time.monotonic()
        for key in [k for k, p in pending.items() if now - p.created > CARD_TTL]:
            pending.pop(key, None)

    def lang(msg: Message) -> str:
        return lang_of(msg.from_user.language_code if msg.from_user else None)

    @router.message(CommandStart())
    async def start(msg: Message) -> None:
        lg = lang(msg)
        custom = storage.get_settings()["welcome_text"]
        markup = None
        if url := webapp_url(env):
            markup = InlineKeyboardMarkup(
                inline_keyboard=[[InlineKeyboardButton(text=t(lg, "open_app"), web_app=WebAppInfo(url=url))]]
            )
        await msg.answer(custom or t(lg, "welcome"), reply_markup=markup)

    @router.message(Command("help"))
    async def help_(msg: Message) -> None:
        await msg.answer(t(lang(msg), "help", max_min=storage.get_settings()["max_duration_sec"] // 60))

    @router.message(Command("cancel"))
    async def cancel(msg: Message) -> None:
        active = jobs.active_for_user(msg.from_user.id)
        if not active:
            await msg.answer(t(lang(msg), "cancel_none"))
            return
        for job in active:
            await jobs.cancel(job.id)

    @router.message(F.text | F.caption)
    async def link(msg: Message) -> None:
        lg = lang(msg)
        url = extract_url(msg.text or msg.caption)
        if not url:
            await msg.answer(t(lg, "no_link"))
            return
        settings = storage.get_settings()
        if not settings["user_options"]:  # admin turned the options card off: start right away
            try:
                await jobs.submit(user_id=msg.from_user.id, chat_id=msg.chat.id, url=url, lang=lg, source="chat",
                                  reply_to=msg.message_id)
            except LimitError as e:
                await msg.answer(t(lg, f"err_{e.key}", **e.params))
            return
        expire()
        info = options_info(settings)
        options = dict(info["defaults"])
        card = await msg.reply(card_text(lg, options), reply_markup=card_keyboard(lg, options, info["ai"]))
        pending[(msg.chat.id, card.message_id)] = Pending(url=url, user_id=msg.from_user.id, lang=lg,
                                                          reply_to=msg.message_id, options=options)

    @router.callback_query(F.data.startswith("o|") | F.data.in_({"go", "close"}))
    async def card_action(cb: CallbackQuery) -> None:
        if not cb.message:
            await cb.answer()
            return
        expire()
        key = (cb.message.chat.id, cb.message.message_id)
        p = pending.get(key)
        if not p or p.user_id != cb.from_user.id:
            await cb.answer(t(lang_of(cb.from_user.language_code), "setup_expired"), show_alert=True)
            return
        if cb.data == "close":
            pending.pop(key, None)
            await cb.message.delete()
            await cb.answer()
            return
        if cb.data == "go":
            pending.pop(key, None)
            await cb.answer()
            try:
                await jobs.submit(user_id=p.user_id, chat_id=cb.message.chat.id, url=p.url, lang=p.lang,
                                  source="chat", reply_to=p.reply_to, options=p.options,
                                  status_message_id=cb.message.message_id)
            except LimitError as e:
                await cb.message.edit_text(t(p.lang, f"err_{e.key}", **e.params))
            return
        _, opt, value = cb.data.split("|", 2)
        settings = storage.get_settings()
        changed = clean_options({opt: value}, settings)
        if changed and p.options.get(opt) != changed[opt]:
            p.options.update(changed)
            await cb.message.edit_text(card_text(p.lang, p.options),
                                       reply_markup=card_keyboard(p.lang, p.options, options_info(settings)["ai"]))
        await cb.answer()

    dp = Dispatcher()
    dp.include_router(router)
    return dp
