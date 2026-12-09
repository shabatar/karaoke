"""Tiny i18n: Russian for ru/uk/be/kk users, English for everyone else."""
from __future__ import annotations

TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "welcome": (
            "🎤 <b>Karaoke bot</b>\n\n"
            "Send me a YouTube link and I'll turn the song into a karaoke video: "
            "the vocals are removed, the original music stays, and the lyrics light up word by word.\n\n"
            "🔒 Nothing is stored: the files exist only while your video is being made and are deleted right after."
        ),
        "help": (
            "Just paste a YouTube link (youtube.com/watch, youtu.be, shorts, music.youtube.com).\n"
            "Max length: {max_min} min.\n\n/cancel - cancel your current request"
        ),
        "open_app": "🎤 Open karaoke app",
        "no_link": "Please send a YouTube link 🙂",
        "queued": "🕐 In queue: #{pos}",
        "starting": "⚙️ Starting…",
        "downloading": "⬇️ Downloading audio…",
        "separating": "🎚 Separating vocals from the music…",
        "transcribing": "📝 Recognizing the lyrics…",
        "aligning": "🎯 Syncing every word to the singing…",
        "background": "🎨 Creating the background…",
        "rendering": "🎬 Rendering the video…",
        "sending": "📤 Sending…",
        "cancelled": "✖️ Cancelled.",
        "cancel_none": "You have nothing in progress.",
        "done_caption": "🎤 <b>{title}</b>\n\n🔒 Your files have been deleted from the server.",
        "setup": "🎛 <b>Set up your karaoke</b>\n\n🎨 Background: <b>{bg}</b>\n🎸 Chords: <b>{chords}</b>\n\nPick options below, then press <b>Make karaoke</b>.",
        "setup_expired": "This card has expired. Please send the link again.",
        "btn_go": "▶️ Make karaoke",
        "btn_close": "✖️ Cancel",
        "opt_procedural": "Generated scenes",
        "opt_ai": "AI art from the lyrics",
        "opt_style_dreamy": "Dreamy", "opt_style_cinematic": "Cinematic", "opt_style_watercolor": "Watercolor",
        "opt_style_anime": "Anime", "opt_style_oil": "Oil painting", "opt_style_minimal": "Minimal",
        "opt_chords_off": "No chords", "opt_chords_names": "Chord names", "opt_chords_guitar": "Guitar",
        "opt_chords_ukulele": "Ukulele", "opt_chords_piano": "Piano",
        "err_disabled": "⏸ The bot is temporarily paused. Please try later.",
        "err_not_allowed": "⛔ Sorry, this bot is private.",
        "err_busy": "⏳ You already have a video in progress. Please wait for it (or /cancel).",
        "err_queue_full": "😮‍💨 Too many requests right now. Please try again in a few minutes.",
        "err_start_bot": "Please open the bot chat and press Start first, then try again.",
        "err_too_long": "⏱ This video is too long. The limit is {max_min} min.",
        "err_live": "📡 Live streams are not supported.",
        "err_playlist": "Please send a link to a single video, not a playlist.",
        "err_download": "⚠️ Couldn't download this video.",
        "err_bot_check": "🤖 YouTube blocked the download from this server (\"confirm you're not a bot\"). The admin needs to add YouTube cookies.",
        "err_age_restricted": "🔞 This video is age-restricted, so it can't be downloaded without a signed-in account.",
        "err_private": "🔒 This video is private.",
        "err_members_only": "💳 This video is for channel members only.",
        "err_region": "🌍 This video isn't available in the server's country.",
        "err_unavailable": "🚫 This video is unavailable or has been removed.",
        "err_no_lyrics": "🤔 I couldn't hear any lyrics in this track. Is it instrumental?",
        "err_too_big": "📦 The resulting video is too large to send via Telegram.",
        "err_internal": "💥 Something went wrong while making your karaoke. Please try again.",
    },
    "ru": {
        "welcome": (
            "🎤 <b>Караоке-бот</b>\n\n"
            "Пришлите ссылку на YouTube - и я сделаю из песни караоке-видео: "
            "голос уберу, оригинальная музыка останется, а слова будут подсвечиваться в такт.\n\n"
            "🔒 Ничего не сохраняется: файлы живут только пока делается видео и сразу удаляются."
        ),
        "help": (
            "Просто вставьте ссылку на YouTube (youtube.com/watch, youtu.be, shorts, music.youtube.com).\n"
            "Максимальная длина: {max_min} мин.\n\n/cancel - отменить текущий запрос"
        ),
        "open_app": "🎤 Открыть караоке",
        "no_link": "Пришлите, пожалуйста, ссылку на YouTube 🙂",
        "queued": "🕐 В очереди: #{pos}",
        "starting": "⚙️ Начинаю…",
        "downloading": "⬇️ Скачиваю аудио…",
        "separating": "🎚 Отделяю голос от музыки…",
        "transcribing": "📝 Распознаю слова…",
        "aligning": "🎯 Синхронизирую каждое слово с пением…",
        "background": "🎨 Создаю фон…",
        "rendering": "🎬 Собираю видео…",
        "sending": "📤 Отправляю…",
        "cancelled": "✖️ Отменено.",
        "cancel_none": "Сейчас ничего не обрабатывается.",
        "done_caption": "🎤 <b>{title}</b>\n\n🔒 Ваши файлы удалены с сервера.",
        "setup": "🎛 <b>Настройте караоке</b>\n\n🎨 Фон: <b>{bg}</b>\n🎸 Аккорды: <b>{chords}</b>\n\nВыберите параметры и нажмите <b>Сделать караоке</b>.",
        "setup_expired": "Эта карточка устарела. Пришлите ссылку ещё раз.",
        "btn_go": "▶️ Сделать караоке",
        "btn_close": "✖️ Отмена",
        "opt_procedural": "Сгенерированные сцены",
        "opt_ai": "AI-картины по тексту",
        "opt_style_dreamy": "Мечтательный", "opt_style_cinematic": "Кино", "opt_style_watercolor": "Акварель",
        "opt_style_anime": "Аниме", "opt_style_oil": "Масло", "opt_style_minimal": "Минимализм",
        "opt_chords_off": "Без аккордов", "opt_chords_names": "Названия", "opt_chords_guitar": "Гитара",
        "opt_chords_ukulele": "Укулеле", "opt_chords_piano": "Пианино",
        "err_disabled": "⏸ Бот временно на паузе. Попробуйте позже.",
        "err_not_allowed": "⛔ Извините, это приватный бот.",
        "err_busy": "⏳ У вас уже делается видео. Дождитесь его (или /cancel).",
        "err_queue_full": "😮‍💨 Сейчас слишком много запросов. Попробуйте через пару минут.",
        "err_start_bot": "Сначала откройте чат с ботом и нажмите «Старт», затем попробуйте снова.",
        "err_too_long": "⏱ Видео слишком длинное. Максимум - {max_min} мин.",
        "err_live": "📡 Прямые трансляции не поддерживаются.",
        "err_playlist": "Пришлите ссылку на одно видео, а не на плейлист.",
        "err_download": "⚠️ Не получилось скачать видео.",
        "err_bot_check": "🤖 YouTube заблокировал скачивание с этого сервера («подтвердите, что вы не бот»). Администратору нужно добавить cookies YouTube.",
        "err_age_restricted": "🔞 У видео ограничение 18+, без входа в аккаунт его не скачать.",
        "err_private": "🔒 Это приватное видео.",
        "err_members_only": "💳 Видео доступно только спонсорам канала.",
        "err_region": "🌍 Видео недоступно в стране сервера.",
        "err_unavailable": "🚫 Видео недоступно или удалено.",
        "err_no_lyrics": "🤔 Не расслышал слов в этом треке. Может, он инструментальный?",
        "err_too_big": "📦 Видео получилось слишком большим для отправки в Telegram.",
        "err_internal": "💥 Что-то пошло не так. Попробуйте ещё раз.",
    },
}

_RU_LIKE = {"ru", "uk", "be", "kk"}


def lang_of(code: str | None) -> str:
    return "ru" if (code or "").split("-")[0].lower() in _RU_LIKE else "en"


def t(lang: str, key: str, **kw) -> str:
    text = TEXTS.get(lang, TEXTS["en"]).get(key) or TEXTS["en"].get(key, key)
    return text.format(**kw) if kw else text


def progress_bar(frac: float, width: int = 12) -> str:
    frac = min(max(frac, 0.0), 1.0)
    filled = round(frac * width)
    return "▰" * filled + "▱" * (width - filled) + f" {round(frac * 100)}%"
