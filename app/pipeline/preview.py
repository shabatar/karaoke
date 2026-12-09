"""Render a single still frame showing the current look (background + half-sung lyrics) for the admin page."""
from __future__ import annotations

import random
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from . import backgrounds, chord_diagrams, render, subtitles
from .chords import Chord
from .lyrics import Line, Word

SAMPLE = [
    ("Under the silver light we sing", 0.4),
    ("Every word is yours tonight", 3.4),
]


def _sample_lines() -> list[Line]:
    lines = []
    for text, start in SAMPLE:
        words, t = [], start
        for w in text.split():
            words.append(Word(w, t, t + 0.4))
            t += 0.45
        lines.append(Line(words))
    return lines


def _sample_chords() -> list[Chord]:
    # C on "Under", Am on "light", F on the second line, G on "yours"
    return [Chord(0.0, 1.75, 0, "", "C"), Chord(1.75, 3.4, 9, "m", "Am"), Chord(3.4, 4.75, 5, "", "F"),
            Chord(4.75, 8.0, 7, "", "G")]


def render_preview(settings: dict[str, Any], fonts_dir: str, seed: int | None = None) -> bytes:
    height = 720
    width = 1280
    tmp = Path(tempfile.mkdtemp(prefix="kpreview-"))
    try:
        bw, bh = round(width * render.OVERSCAN / 2) * 2, round(height * render.OVERSCAN / 2) * 2
        scene = settings.get("background_scene", "mix")
        if scene == "ambient":  # no thumbnail in a preview
            scene = "mix"
        bg = backgrounds.generate(1, bw, bh, style=settings["background_style"], thumbnail=None, out_dir=tmp,
                                  seed=seed if seed is not None else random.randrange(2**31), scene=scene)[0][0]
        style = subtitles.Style(width=width, height=height, font_name=settings["font_name"],
                                font_size=settings["font_size"], text_color=settings["text_color"],
                                highlight_color=settings["highlight_color"], outline_color=settings["outline_color"],
                                chord_color=settings.get("chord_color", "#8FD3FF"))
        mode = settings.get("chords", "off")
        chords = _sample_chords() if mode != "off" else None
        (tmp / "p.ass").write_text(
            subtitles.build_ass(_sample_lines(), title="", artist=None, duration=8, style=style, chords=chords),
            encoding="utf-8",
        )
        t = 1.9  # middle of the first line
        inputs = ["-loop", "1", "-framerate", "25", "-t", str(t + 0.2), "-i", bg.name]
        vf = f"[0:v]crop={width}:{height}[b]"
        if chords:
            panel = chord_diagrams.Panel(mode, height, font_name=settings["font_name"], color=style.chord_color,
                                         text_color=style.text_color, bg_color=style.outline_color)
            panel.draw(chords[1], chords[2]).save(tmp / "panel.png")
            x, y = width - panel.w - panel.margin, height - panel.h - panel.margin
            inputs += ["-loop", "1", "-framerate", "25", "-t", str(t + 0.2), "-i", "panel.png"]
            vf += f";[b][1:v]overlay={x}:{y}[b]"
        vf += f";[b]subtitles=filename=p.ass:fontsdir='{render._esc(fonts_dir)}'"
        cmd = [
            "ffmpeg", "-hide_banner", "-nostdin", "-y", "-loglevel", "error", *inputs,
            "-filter_complex", vf, "-ss", str(t), "-frames:v", "1", "-q:v", "3", "preview.jpg",
        ]
        subprocess.run(cmd, cwd=tmp, check=True, capture_output=True, timeout=60)
        return (tmp / "preview.jpg").read_bytes()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
