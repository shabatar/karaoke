# 🎤 Karaoke Bot

A Telegram bot that turns any YouTube song into a karaoke video. It also has an optional **Telegram Mini App** and a **web admin page**.

The user sends a link → the bot sends back an MP4 that has:

- the **original music with the vocals removed** (AI source separation, not a cover version)
- the **lyrics recognized automatically**, split into readable lines, two on screen at a time
- a **smooth highlight sweep** over each word, timed to when it is sung
- a title card during the intro, and a `● ● ●` countdown before lyrics that come after an instrumental break
- **calm, generated backgrounds**: a mix of scenes (night nebula, aurora, hills at dusk, bokeh lights, soft geometric shapes, and a blurred version of the video thumbnail), with slow panning, cross-fades and a layer of drifting dust. The colours come from the video thumbnail. Behind the text, the image is automatically blurred and dimmed below a fixed brightness, so the text stays easy to read

**Lyrics check:** after recognising the words, the bot looks the song up on [LRCLIB](https://lrclib.net), a free, open lyrics database. The official lyrics are treated as the truth, and recognition only decides *when* each word is sung:
- the two word sequences are aligned globally with fuzzy matching, so misheard words still line up ("цыпачках" → "цыпочках")
- with timed (synced) lyrics, the delay between the lyrics file and this recording is measured, and matches that contradict it are thrown away
- a passage that was sung again but written only once (e.g. a repeated chorus) gets the official text with the heard timing
- short fragments that only Whisper heard are dropped; long sung passages missing from the lyrics site are kept
- the official lyrics are rejected only when very little of what was heard matches them (a different song or version)

Only the title, artist and duration are sent. You can turn this off in Settings.

**Precise word timing:** once the text is final, every line is force-aligned against the isolated vocals with torchaudio's multilingual MMS model, which works for 1,100+ languages (text is romanized first). This places each word where it is actually sung, so the highlight follows the singer much more closely than Whisper's approximate timestamps. Lines the aligner is unsure about keep their earlier timing. The first run downloads the model (~1.2 GB) into the `models` volume.

**AI backgrounds (optional mode).** Set *Background mode* to `ai` in Settings, and the backgrounds are drawn from the song itself:
1. The song is split into as many parts as there are slides (up to *Max AI images*). Each image stays on screen exactly during its part.
2. **Claude** acts as an art director (when `ANTHROPIC_API_KEY` is set). It writes one scene per part, keeping one consistent visual world and leaving the centre calm for the lyrics, with no text, real people or faces. Without a key, simple prompts are built from the most meaningful words of each part.
3. An image service draws each scene: `pollinations` or `openai` (gpt-image-1, needs `OPENAI_API_KEY`). Without a key, Pollinations draws only about **one image every 45 seconds**: the bot waits, and generates images while the words are being synced, but 8 images still add roughly 5 minutes. A `POLLINATIONS_API_KEY` from pollinations.ai removes the limit. You can pick a style: dreamy, cinematic, watercolor, anime, oil or minimal.
4. Images get the same readability treatment as the generated scenes. Any image that fails is replaced by a generated scene.

Privacy in AI mode: lyric excerpts, title and artist go to Anthropic; only the scene descriptions (not the lyrics) go to the image service. The mode is off by default.

**Privacy:** nothing is stored. Each job runs in a temporary folder (RAM-backed `tmpfs` in Docker) that is deleted as soon as the video is sent, or when the job fails or is cancelled. The link is only kept in memory while the job runs. The database holds only admin settings and anonymous daily counters. URLs, titles and user IDs are never logged.

## How it works

```
YouTube link
  └─ yt-dlp ───────────── download audio only (no cache)
      └─ Demucs (htdemucs) ── split into vocals + instrumental
          ├─ faster-whisper ── word-level timestamps from the clean vocal stem
          │    └─ line builder ── breaks at pauses / phrase ends / max width, removes Whisper "hallucinations"
          │         └─ ASS script ── \kf karaoke tags = smooth per-word sweep, 2-slot layout, countdowns
          └─ instrumental.wav ─┐
generated backgrounds ─────────┴─ ffmpeg: pan + cross-fade slideshow + libass + AAC → MP4 (sized to fit Telegram)
```

| Path | What |
|---|---|
| `app/main.py` | runs the bot (long polling) and the web server in one process |
| `app/bot.py` | Telegram handlers: `/start`, `/help`, `/cancel`, links |
| `app/jobs.py` | in-memory queue, workers, live progress messages, temp-folder cleanup |
| `app/pipeline/` | `download` → `separate` → `transcribe` → `lyrics` → `backgrounds` → `subtitles` → `render` |
| `app/web/server.py` | admin API (HTTP Basic auth) and Mini App API (signed Telegram `initData`) |
| `app/web/static/` | `admin.html` dashboard, `miniapp.html` Mini App |
| `app/storage.py` | SQLite: settings + daily counters only |

## Quick start (Docker)

```bash
cp .env.example .env        # set BOT_TOKEN (from @BotFather) and ADMIN_PASSWORD
docker compose up -d --build
```

- Admin page: `http://<host>:8080/admin` (login `admin` / your `ADMIN_PASSWORD`)
- The first job downloads the ML models (~1 GB) into the `models` volume. To include them in the image instead, build with `--build-arg PRELOAD=1`.

### Local browser mode (no Telegram)

```bash
./run-local.sh     # then open http://localhost:8080  (settings & stats: /admin)
```

Paste a YouTube link, watch the progress, then play or download the result in the browser. It uses the same queue, processing code and settings as the bot. No `BOT_TOKEN` is needed. The server only listens on localhost, and finished videos are kept until you discard them, or for 30 minutes at most.

**"Couldn't download this video"**: the page now shows YouTube's actual reason. For age-restricted videos, or when YouTube says "confirm you're not a bot", export your YouTube cookies. While signed in to YouTube in your browser, use an extension such as "Get cookies.txt LOCALLY" to export them in Netscape format. Save the file as `cookies.txt` next to `run-local.sh` and run the script again. Keep it private: it is your YouTube login.

### Mini App (optional)

Telegram Mini Apps need a public **HTTPS** URL. Put the server behind a reverse proxy such as Caddy or nginx, or use a tunnel like `cloudflared tunnel --url http://localhost:8080`. Then set:

```
PUBLIC_URL=https://karaoke.example.com
```

On startup the bot adds a **🎤 Karaoke** menu button and an "Open" button to `/start`. The Mini App is at `/app`. It follows the user's Telegram theme and uses the native MainButton and haptics. It shows each processing step live, and the finished video arrives in the bot chat. In BotFather you can also register it with `/newapp` so it gets a direct `t.me/yourbot/app` link.

## Per-video options and chords

Before a video is made, the user picks how it should look:

- **Telegram chat**: after a link is pasted, the bot replies with a card of buttons: background (generated scenes or AI art, plus an art style) and chords (off, names, guitar, ukulele, piano). **▶️ Make karaoke** starts the job and the card turns into the progress message. The link is kept in memory only until then (15 minutes at most).
- **Mini App and local page**: the same choices appear under the link field. The browser remembers the last choice on the user's own device.
- The admin page sets the defaults. It can turn the choice off entirely (`user_options`) or allow it without AI images (`user_ai`). Users can ask for fewer AI images than the admin limit, never more.

**Chords** (`app/pipeline/chords.py`): Demucs also writes the accompaniment *without drums*. Its spectrum is folded into 12 pitch classes, with separate bass notes to tell e.g. C from Am. Every frame is scored against the 24 major and minor chords, and a Viterbi pass turns the scores into stable chord changes. The key is estimated so chords are spelled with sharps or flats (Bb, not A#). The chords are simplified to major and minor triads on purpose: 7th and sus chords can't be recognised reliably from a full mix.

- Chord names are placed above the word they change on and light up while they're played.
- With an instrument picked, a panel in the corner shows the current chord's diagram and the next chord: a guitar or ukulele chord box, or two octaves of piano keys (`app/pipeline/chord_diagrams.py`).

## Admin page

- Stats: videos made today and in total, success rate, average processing time, minutes of audio processed, a 14-day chart, failure reasons
- Live queue with anonymous job IDs, stage, progress, and a cancel button
- Settings, applied to the next job without a restart:
  - pause the bot, max video length, queue size, parallel jobs per user, user whitelist
  - separation model (`htdemucs`, `htdemucs_ft` for better quality, `mdx_extra`), Whisper model, forced lyrics language, online lyrics check, precise word timing
  - background mode: generated scenes or AI images from the lyrics (provider, style, number of images)
  - chords (default per video) and chord colour; whether users may choose options per video
  - video height (480/720/1080), background palette (from thumbnail or a preset), font, size, text / highlight / outline colours, max characters per line, custom `/start` text
- **Look preview**: renders a real frame with the current (unsaved) style settings

## Performance and quality tips

| | CPU (4–8 cores) | NVIDIA GPU |
|---|---|---|
| 4-min song, `htdemucs` + Whisper `small` | ~3–6 min | ~30–60 s |

- On a GPU, build with `--build-arg TORCH_INDEX=https://download.pytorch.org/whl/cu124` and uncomment the `deploy` block in `docker-compose.yml`. Then switch to Whisper `large-v3` / `large-v3-turbo` and `htdemucs_ft` for the best results.
- If most of your songs are in one language, set **Lyrics language** (e.g. `ru`). Auto-detection on sung vocals sometimes gets it wrong.
- RAM: about 2–4 GB per worker. Keep `WORKERS=1` on small machines. Extra requests wait in the queue, and users see their position.
- **Telegram upload limit:** the cloud Bot API only accepts 50 MB, so the bitrate is capped to fit. If the file is still too big, the bot re-encodes at 480p. To go up to 2 GB, run a local Bot API server (commented out in `docker-compose.yml`) and set `TELEGRAM_API_URL`.
- **YouTube blocking servers** ("Sign in to confirm you're not a bot"): export cookies from a browser into a Netscape-format file, mount it, and set `YTDLP_COOKIES_FILE`. Keep yt-dlp up to date (rebuild the image). The image includes Deno, which yt-dlp now needs for YouTube.

## Running without Docker

You need Python 3.10–3.12 (PyTorch has no wheels for newer versions yet), `ffmpeg` built with libass, and [Deno](https://deno.com).

```bash
python3.11 -m venv .venv && . .venv/bin/activate
pip install --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt
cp .env.example .env   # set BOT_TOKEN; on macOS also FONTS_DIR=/System/Library/Fonts
python -m app.main
```

## Tests

```bash
pip install pytest httpx && pytest -q
```

They cover word cleanup and line splitting, karaoke timing maths (tag durations add up exactly; two lines never collide in the same slot), Telegram `initData` signature checks, settings validation, YouTube URL parsing, and the admin and Mini App HTTP flows (including per-user isolation).

## Legal note

Only process content you have the rights to use. Downloading from YouTube may break YouTube's Terms of Service. The operator of the bot is responsible for how it is used.
