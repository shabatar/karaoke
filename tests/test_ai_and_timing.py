import io
from pathlib import Path

import pytest

from app.pipeline import ai_images, render
from app.pipeline.lyrics import Line, Word


def lines():
    return [Line([Word(w, 5 + i * 0.5, 5.4 + i * 0.5) for i, w in enumerate("walking through the silver rain".split())]),
            Line([Word(w, 30 + i * 0.5, 30.4 + i * 0.5) for i, w in enumerate("burning city lights tonight".split())])]


def test_plan_sections_assign_lyrics_by_time():
    secs = ai_images.plan_sections(lines(), duration=60, count=3, fade=3)
    assert "silver rain" in secs[0].lyrics and "city lights" in secs[1].lyrics and secs[2].lyrics == ""


def test_keyword_prompts_without_claude(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    secs = ai_images.plan_sections(lines(), duration=60, count=3, fade=3)
    prompts, source = ai_images.write_prompts(secs, title="Rain Song", artist="X", style="watercolor")
    assert source == "keywords" and len(prompts) == 3
    assert "silver" in prompts[0] and "watercolour" in prompts[0] and "no text" in prompts[0]


def test_generate_falls_back_per_image(monkeypatch, tmp_path: Path):
    PIL = pytest.importorskip("PIL.Image")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    calls = []

    def fake(prompt, w, h, seed):
        calls.append(prompt)
        if "city" in prompt:
            raise OSError("provider down")
        buf = io.BytesIO()
        PIL.new("RGB", (w, int(h * 1.1)), (200, 120, 60)).save(buf, "JPEG")
        return buf.getvalue()

    monkeypatch.setitem(ai_images.PROVIDERS, "pollinations", fake)
    secs = ai_images.plan_sections(lines(), duration=60, count=3, fade=3)
    paths, source = ai_images.generate(secs, title="t", artist=None, style="dreamy", provider="pollinations",
                                       width=320, height=180, out_dir=tmp_path, workers=1)
    assert paths[0] and paths[0].exists() and paths[1] is None and paths[2]
    assert PIL.open(paths[0]).size == (320, 180)


def test_render_uses_custom_segment_length(tmp_path: Path):
    imgs = [tmp_path / f"{i}.png" for i in range(4)]
    cmd = render.build_command(images=imgs, audio=tmp_path / "a.wav", ass_name="l.ass", duration=60, width=1280,
                               height=720, out=tmp_path / "o.mp4", fonts_dir="/f", size_limit_mb=49, segment=14.25)
    assert render.slide_count(60, 14.25) == 4
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert "offset=42.750" in graph and graph.count("xfade") == 3


def test_forced_alignment_smoothing_and_romanization():
    pytest.importorskip("unidecode")
    from app.pipeline.forced_align import _smooth, romanize

    assert romanize("Тёмный") in {"temnyi", "tiomnyi"} and romanize("Don't!") == "don't" and romanize("42") == ""
    words = [Word("one", 1.0, 1.1), Word("42", 0, 0), Word("three", 1.6, 1.7)]
    ln = Line(words)
    _smooth(ln, [(words[0], "one"), (words[2], "three")])
    assert words[0].start == 1.0 and words[1].start >= words[0].end and words[2].start >= words[1].end
    assert all(w.end - w.start >= 0.08 for w in words)
