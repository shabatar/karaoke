"""AI-generated background images that follow the song's story.

1. The song is split into as many sections as there will be slides; each section gets the lyrics
   sung during it.
2. Claude (if ANTHROPIC_API_KEY is set) acts as an art director and writes one visual scene per
   section, keeping one consistent world and palette and an uncluttered centre for the lyrics.
   Without a key, simple prompts are built from the section's most meaningful words.
3. An image provider draws each scene:
     - "pollinations": free without a key but limited to ~1 image / 45 s per IP (we wait it out);
       set POLLINATIONS_API_KEY to lift the limit (https://pollinations.ai)
     - "openai": gpt-image-1, needs OPENAI_API_KEY
4. Images are toned down by the same readability pass as the procedural backgrounds; any image
   that fails falls back to a procedural scene.

Privacy: lyric excerpts, title and artist go to Anthropic; only the scene descriptions (not the
lyrics) go to the image provider.
"""
from __future__ import annotations

import base64
import io
import json
import logging
import os
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from .lyrics import Line

log = logging.getLogger(__name__)

CLAUDE_MODEL = "claude-opus-5-5"
USER_AGENT = "karaoke-bot/1.0"

STYLES: dict[str, str] = {
    "dreamy": "dreamy soft-focus digital painting, gentle light, muted pastel colours, atmospheric haze",
    "cinematic": "cinematic film still, shallow depth of field, moody natural light, soft film grain, muted colour grade",
    "watercolor": "loose watercolour illustration, soft bleeding edges, paper texture, calm muted palette",
    "anime": "anime background art, painterly scenery, soft lighting, calm atmosphere, no characters in focus",
    "oil": "impressionist oil painting, visible soft brush strokes, warm diffused light, muted tones",
    "minimal": "minimalist flat illustration, large calm shapes, limited muted palette, lots of negative space",
}
SAFE_SUFFIX = "no text, no letters, no words, no watermark, no logos, uncluttered centre, wide landscape composition"

_STOP = set("""a an the and or but if of to in on at by for with from is are was were be been am i you he she it we they
me my your his her our their this that these those so as not no do does did just oh yeah ooh la na hey baby
и в во не на я ты он она мы вы они что как это с со к по за из у о а но же ли бы мне меня тебя тебе мой твой
всё все был была были быть""".split())


@dataclass
class Section:
    start: float
    end: float
    lyrics: str


def plan_sections(lines: list[Line], duration: float, count: int, fade: float) -> list[Section]:
    seg = max(1.0, (duration - fade) / count)
    out = []
    for k in range(count):
        a, b = k * seg, (k + 1) * seg + fade
        text = " / ".join(ln.text for ln in lines if ln.start < b and ln.end > a)
        out.append(Section(a, b, text))
    return out


# ---------------------------------------------------------------- prompts
def _heuristic_prompts(sections: list[Section], title: str, style: str) -> list[str]:
    title_words = [w for w in re.findall(r"\w+", title.lower()) if w not in _STOP and len(w) > 2]
    prompts = []
    for s in sections:
        words = [w for w in re.findall(r"\w+", s.lyrics.lower()) if w not in _STOP and len(w) > 3]
        seen, keep = set(), []
        for w in sorted(words, key=len, reverse=True):
            if w not in seen:
                seen.add(w)
                keep.append(w)
        subject = ", ".join(keep[:5] or title_words[:4] or ["quiet night sky"])
        prompts.append(f"atmospheric scene evoking {subject}")
    return prompts


_SYSTEM = (
    "You are an art director creating background images for a karaoke video. Lyrics will be shown in "
    "large text across the middle of every image, so scenes must be calm, atmospheric and uncluttered in "
    "the centre. For each numbered section of the song, describe one visual scene that captures the mood "
    "and imagery of that part. Keep a single consistent visual world, time of day progression and colour "
    "palette across all sections so the video feels coherent. Never include written text, letters, logos, "
    "real or famous people, or close-up faces; prefer landscapes, places, objects, light and weather. "
    "Do not quote the lyrics. Each scene: one sentence, at most 35 words, concrete and visual."
)


def _claude_prompts(sections: list[Section], title: str, artist: str | None) -> list[str] | None:
    if not os.getenv("ANTHROPIC_API_KEY") and not os.getenv("ANTHROPIC_AUTH_TOKEN"):
        return None
    try:
        import anthropic
    except ImportError:
        return None
    listing = "\n".join(
        f"{i + 1}. [{int(s.start // 60)}:{int(s.start % 60):02d}] "
        + (s.lyrics[:600] if s.lyrics else "(instrumental)")
        for i, s in enumerate(sections)
    )
    user = (f"Song: {title}" + (f" by {artist}" if artist else "") + f"\n\nSections ({len(sections)}):\n{listing}\n\n"
            f"Return exactly {len(sections)} scene descriptions, in order.")
    schema = {
        "type": "object",
        "properties": {"scenes": {"type": "array", "items": {"type": "string"}}},
        "required": ["scenes"],
        "additionalProperties": False,
    }
    try:
        client = anthropic.Anthropic(timeout=120.0)
        response = client.beta.messages.create(
            model=CLAUDE_MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            system=_SYSTEM,
            messages=[{"role": "user", "content": user}],
        )
    except anthropic.APIConnectionError as e:
        log.warning("scene prompts: Claude unreachable (%s)", type(e).__name__)
        return None
    except anthropic.APIStatusError as e:
        log.warning("scene prompts: Claude API error %s", e.status_code)
        return None
    if response.stop_reason == "refusal":
        log.warning("scene prompts: request declined, using simple prompts")
        return None
    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        scenes = [s.strip() for s in json.loads(text)["scenes"] if isinstance(s, str) and s.strip()]
    except (json.JSONDecodeError, KeyError, TypeError):
        return None
    if not scenes:
        return None
    while len(scenes) < len(sections):  # pad defensively, never fail the job over this
        scenes.append(scenes[-1])
    return scenes[: len(sections)]


def write_prompts(sections: list[Section], *, title: str, artist: str | None, style: str) -> tuple[list[str], str]:
    scenes = _claude_prompts(sections, title, artist)
    source = "claude"
    if scenes is None:
        scenes, source = _heuristic_prompts(sections, title, style), "keywords"
    suffix = f"{STYLES.get(style, STYLES['dreamy'])}, {SAFE_SUFFIX}"
    return [f"{scene.rstrip('.')}. {suffix}" for scene in scenes], source


# ---------------------------------------------------------------- providers
class RateLimited(Exception):
    def __init__(self, wait: float):
        super().__init__(f"rate limited, retry after {wait:.0f}s")
        self.wait = wait


def _pollinations(prompt: str, width: int, height: int, seed: int) -> bytes:
    # request a taller image and crop the bottom strip (where the free tier puts its watermark)
    h = int(height * 1.1)
    url = ("https://image.pollinations.ai/prompt/" + urllib.parse.quote(prompt[:900])
           + "?" + urllib.parse.urlencode({"width": width, "height": h, "seed": seed, "nologo": "true", "model": "flux"}))
    headers = {"User-Agent": USER_AGENT}
    if key := os.getenv("POLLINATIONS_API_KEY"):
        headers["Authorization"] = f"Bearer {key}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        if e.code in (402, 429):  # free tier: "Retry after 45s"
            m = re.search(r"retry after (\d+)", e.read(500).decode(errors="replace"), re.I)
            raise RateLimited(float(m.group(1)) if m else 45.0) from e
        raise


def _parallelism(provider: str) -> int:
    if provider == "pollinations" and not os.getenv("POLLINATIONS_API_KEY"):
        return 1  # the free tier serves one image at a time per IP
    return 3


def _openai(prompt: str, width: int, height: int, seed: int) -> bytes:
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not set")
    body = json.dumps({"model": "gpt-image-1", "prompt": prompt, "size": "1536x1024", "quality": "medium", "n": 1}).encode()
    req = urllib.request.Request("https://api.openai.com/v1/images/generations", data=body, method="POST",
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as resp:
        data = json.load(resp)
    return base64.b64decode(data["data"][0]["b64_json"])


PROVIDERS = {"pollinations": _pollinations, "openai": _openai}


def _fit(raw: bytes, width: int, height: int, provider: str):
    from PIL import Image, ImageEnhance, ImageFilter, ImageOps

    img = Image.open(io.BytesIO(raw)).convert("RGB")
    if provider == "pollinations":
        img = img.crop((0, 0, img.width, int(img.height * 0.91)))
    img = ImageOps.fit(img, (width, height), Image.LANCZOS)
    img = img.filter(ImageFilter.GaussianBlur(width / 900))  # just soften fine detail
    return ImageEnhance.Color(img).enhance(0.9)


def generate(sections: list[Section], *, title: str, artist: str | None, style: str, provider: str,
             width: int, height: int, out_dir: Path, report=None, workers: int | None = None,
             should_stop=lambda: False, deadline_sec: float = 600) -> tuple[list[Path | None], str]:
    """Return one image path per section (None where generation failed) and the prompt source.

    `should_stop` is polled between requests (job cancelled); after `deadline_sec` the remaining
    images are skipped and filled with procedural scenes by the caller.
    """
    from .backgrounds import readability

    prompts, source = write_prompts(sections, title=title, artist=artist, style=style)
    draw = PROVIDERS.get(provider, _pollinations)
    base_seed = random.randrange(10**6)
    results: list[Path | None] = [None] * len(prompts)
    give_up_at = time.monotonic() + deadline_sec

    def job(i: int) -> Path:
        last: Exception | None = None
        attempts = 0
        while attempts < 3 and not should_stop() and time.monotonic() < give_up_at:
            try:
                raw = draw(prompts[i], width, height, base_seed + i + attempts * 1000)
                path = out_dir / f"ai_{i:02d}.png"
                readability(_fit(raw, width, height, provider)).save(path, compress_level=1)
                return path
            except RateLimited as e:  # waiting is not a failed attempt
                last = e
                end = min(give_up_at, time.monotonic() + e.wait + 1)
                while time.monotonic() < end and not should_stop():
                    time.sleep(1)
            except Exception as e:  # network errors, bad image data, provider errors
                last = e
                attempts += 1
        raise last or TimeoutError("skipped")

    done = 0
    with ThreadPoolExecutor(max_workers=workers or _parallelism(provider)) as pool:
        futures = {pool.submit(job, i): i for i in range(len(prompts))}
        for fut in as_completed(futures):
            i = futures[fut]
            try:
                results[i] = fut.result()
            except Exception as e:
                log.warning("AI image %d failed: %s", i, e if isinstance(e, (RateLimited, TimeoutError)) else type(e).__name__)
            done += 1
            if report:
                report("background", done / len(prompts))  # may raise Cancelled
    return results, source
