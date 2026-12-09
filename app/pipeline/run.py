"""End-to-end karaoke pipeline (runs in a worker thread)."""
from __future__ import annotations

import copy
import logging
import random
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import (ai_images, align, backgrounds, chord_diagrams, chords as chords_mod, download, lyrics, lyrics_lookup,
               render, separate, subtitles, transcribe)
from .errors import Cancelled, PipelineError

log = logging.getLogger(__name__)
# Reference lyrics are trusted when enough recognized words confirm them. The bar is low on purpose:
# Whisper often garbles sung words, while the reference comes from a title + artist + duration match.
MIN_MATCH_WORDS = 6
MIN_MATCH_SCORE = 0.25  # share of recognized words found in the reference
MIN_MATCH_COVERAGE = 0.3  # ...or share of the reference that was heard
AI_MIN_SEGMENT = 8.0  # shortest time an AI image stays on screen

# overall progress = stage start + frac * stage weight
STAGE_SPAN = {
    "downloading": (0.00, 0.06),
    "separating": (0.06, 0.32),
    "transcribing": (0.38, 0.22),
    "aligning": (0.60, 0.10),
    "background": (0.70, 0.10),
    "rendering": (0.80, 0.18),
    "sending": (0.98, 0.02),
}


class Reporter:
    """Thread-safe-enough progress sink that also acts as the cancellation checkpoint."""

    def __init__(self, on_update: Callable[[str, float], None], is_cancelled: Callable[[], bool]):
        self._on_update = on_update
        self._is_cancelled = is_cancelled

    def cancelled(self) -> bool:
        return self._is_cancelled()

    def __call__(self, stage: str, frac: float = 0.0) -> None:
        if self._is_cancelled():
            raise Cancelled()
        start, span = STAGE_SPAN.get(stage, (0.0, 0.0))
        self._on_update(stage, start + span * min(max(frac, 0.0), 1.0))


@dataclass
class Result:
    video: Path
    title: str
    artist: str | None
    duration: float
    width: int
    height: int
    language: str | None
    lyrics_source: str = "recognized"  # "recognized" | "lrclib" | "lrclib (synced)"
    precise_lines: int = 0  # lines whose timing was refined by forced alignment
    background: str = "procedural"  # "procedural" | "ai (claude)" | "ai (keywords)"
    chords: str | None = None  # e.g. "guitar, key of G, 12 distinct chords"


def run_pipeline(url: str, workdir: Path, settings: dict[str, Any], report: Reporter, *, device: str,
                 fonts_dir: str, size_limit_mb: float, cookies_file: str | None = None) -> Result:
    report("downloading", 0)
    src = download.fetch(url, workdir, max_duration=settings["max_duration_sec"], report=report, cookies_file=cookies_file)

    candidates: list[lyrics_lookup.Candidate] = []
    if settings.get("lyrics_lookup", True):
        candidates = lyrics_lookup.search(src.title, src.artist, src.duration)

    report("separating", 0)
    chord_mode = settings.get("chords", "off")
    stems = separate.separate(src.audio, workdir, model_name=settings["separation_model"], device=device,
                              harmonic=chord_mode != "off")
    src.audio.unlink(missing_ok=True)  # keep as little data around as possible

    track: chords_mod.ChordTrack | None = None
    if stems.harmonic:
        try:
            track = chords_mod.detect(stems.harmonic, stems.duration)
            log.info("chords: key %s, %d changes", track.key, len(track.chords))
        except Exception as e:  # chords are a bonus: never fail the karaoke over them
            log.warning("chord recognition failed: %s", type(e).__name__, exc_info=True)
        stems.harmonic.unlink(missing_ok=True)

    report("transcribing", 0)
    raw_words, language = transcribe.transcribe(
        stems.vocals, model_name=settings["whisper_model"], language=settings["language"], device=device,
        duration=stems.duration, report=report,
    )
    words = lyrics.clean_words(raw_words)
    lines, lyrics_source = choose_lyrics(words, candidates, duration=stems.duration, max_chars=settings["max_line_chars"])
    if not lines:
        raise PipelineError("no_lyrics")

    height = settings["video_height"]
    width = round(height * 16 / 9 / 2) * 2
    bw, bh = round(width * render.OVERSCAN / 2) * 2, round(height * render.OVERSCAN / 2) * 2
    segment = render.SEGMENT
    background = "procedural"
    ai_mode = settings.get("background_mode") == "ai"
    if ai_mode:
        count = max(1, min(settings["ai_max_images"], render.slide_count(stems.duration, AI_MIN_SEGMENT)))
        segment = max(AI_MIN_SEGMENT, (stems.duration - render.FADE) / count)
        n_unique = render.slide_count(stems.duration, segment)
    else:
        n_unique = min(render.slide_count(stems.duration), 8)

    with ThreadPoolExecutor(max_workers=1) as side:
        # AI images take a while (the free image tier is rate limited): draw them while words are synced.
        # Section timing only needs line-level accuracy, so the pre-alignment lines are fine.
        ai_future = None
        if ai_mode:
            sections = ai_images.plan_sections(copy.deepcopy(lines), stems.duration, n_unique, render.FADE)
            ai_future = side.submit(
                ai_images.generate, sections, title=src.title, artist=src.artist, style=settings["ai_image_style"],
                provider=settings["ai_image_provider"], width=bw, height=bh, out_dir=workdir,
                should_stop=report.cancelled,
            )

        precise = 0
        if settings.get("precise_timing", True):
            report("aligning", 0)
            try:
                from . import forced_align

                lines, precise = forced_align.refine(lines, stems.vocals, device=device, duration=stems.duration)
                log.info("timing: %d of %d lines refined by forced alignment", precise, len(lines))
            except Exception as e:  # missing model / offline: keep the timings we have
                log.warning("forced alignment skipped: %s", type(e).__name__)
        stems.vocals.unlink(missing_ok=True)

        report("background", 0)
        # procedural images: the whole set in procedural mode, fallbacks + particles in AI mode
        images, particles = backgrounds.generate(
            n_unique, bw, bh, style=settings["background_style"], thumbnail=src.thumbnail, out_dir=workdir,
            seed=random.randrange(2**31), scene=settings.get("background_scene", "mix"),
            particles_size=(width, height) if settings.get("background_particles", True) else None,
        )
        if ai_future:
            while True:  # wait for the images, staying responsive to cancel
                try:
                    ai_paths, prompt_source = ai_future.result(timeout=2)
                    break
                except TimeoutError:
                    report("background", 0.5)
            images = [ai or proc for ai, proc in zip(ai_paths, images)]
            made = sum(p is not None for p in ai_paths)
            background = f"ai ({prompt_source}, {made}/{len(ai_paths)} images)"
            log.info("background: %s", background)

    style = subtitles.Style(
        width=width, height=height, font_name=settings["font_name"],
        font_size=round(settings["font_size"] * height / 720), text_color=settings["text_color"],
        highlight_color=settings["highlight_color"], outline_color=settings["outline_color"],
        chord_color=settings.get("chord_color", "#8FD3FF"),
    )
    chord_list = track.chords if track and track.chords else None
    ass_path = workdir / "lyrics.ass"
    ass_path.write_text(
        subtitles.build_ass(lines, title=src.title, artist=src.artist, duration=stems.duration, style=style,
                            chords=chord_list),
        encoding="utf-8",
    )
    chord_panel = None
    chord_info = None
    if chord_list:
        chord_panel = chord_diagrams.build_track(
            chord_list, chord_mode, width=width, height=height, duration=stems.duration, out_dir=workdir,
            font_name=settings["font_name"], color=style.chord_color, text_color=style.text_color,
            bg_color=style.outline_color,
        )
        distinct = len({c.name for c in chord_list})
        chord_info = f"{chord_mode}, key of {track.key}, {distinct} distinct chords"

    report("rendering", 0)
    video, vw, vh = render.render(
        workdir=workdir, images=images, audio=stems.instrumental, ass_path=ass_path, duration=stems.duration,
        width=width, height=height, fonts_dir=fonts_dir, size_limit_mb=size_limit_mb, report=report,
        particles=particles, segment=segment, chord_panel=chord_panel,
    )
    return Result(video=video, title=src.title, artist=src.artist, duration=stems.duration, width=vw, height=vh,
                  language=language, lyrics_source=lyrics_source, precise_lines=precise, background=background,
                  chords=chord_info)


def choose_lyrics(words: list[lyrics.Word], candidates: list[lyrics_lookup.Candidate], *, duration: float,
                  max_chars: int) -> tuple[list[lyrics.Line], str]:
    """Use reference lyrics when they clearly belong to this recording, else the recognized words."""
    best: align.Alignment | None = None
    best_cand = None
    for cand in candidates:
        a = align.align(words, cand.lines, duration=duration, max_chars=max_chars)
        if best is None or a.score > best.score:
            best, best_cand = a, cand
    if best and best.matched >= MIN_MATCH_WORDS and (best.score >= MIN_MATCH_SCORE or best.coverage >= MIN_MATCH_COVERAGE):
        src = "lrclib (synced)" if best_cand.synced else "lrclib"
        log.info("lyrics: using %s, %.0f%% of recognized words confirmed, %.0f%% of reference heard",
                 src, best.score * 100, best.coverage * 100)
        return best.lines, src
    if len(words) < 5:
        # nothing recognized (e.g. heavy effects on the voice): trust synced lyrics of the same length
        for cand in candidates:
            if cand.synced and cand.duration and abs(cand.duration - duration) <= 3:
                log.info("lyrics: nothing recognized, using synced lyrics as-is")
                return align.align([], cand.lines, duration=duration, max_chars=max_chars).lines, "lrclib (synced)"
        return [], "recognized"
    if candidates:
        log.info("lyrics: reference lyrics rejected (best match %.0f%%)", (best.score if best else 0) * 100)
    return lyrics.build_lines(words, max_chars=max_chars), "recognized"
