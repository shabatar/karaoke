"""Chord recognition, chord display and per-video options."""
from pathlib import Path

import numpy as np
import pytest

from app.pipeline import chords as ch
from app.pipeline.chords import Chord
from app.pipeline.lyrics import Line, Word
from app.pipeline.subtitles import Style, build_ass, chord_marks
from app.storage import SETTINGS_SCHEMA


def tone(freq: float, sec: float) -> np.ndarray:
    t = np.arange(int(sec * ch.SR)) / ch.SR
    return sum(np.sin(2 * np.pi * freq * h * t) / h for h in (1, 2, 3, 4))


def triad(root_midi: int, minor: bool, sec: float) -> np.ndarray:
    notes = [root_midi - 12, root_midi, root_midi + (3 if minor else 4), root_midi + 7]  # bass + triad
    return sum(tone(440 * 2 ** ((m - 69) / 12), sec) for m in notes) * 0.05


def test_detects_synthetic_progression():
    # C - G - Am - F, 3 s each, then 3 s of silence
    prog = [(60, False), (67, False), (69, True), (65, False)]
    y = np.concatenate([triad(m, mi, 3.0) for m, mi in prog] + [np.zeros(3 * ch.SR)]).astype(np.float32)
    duration = len(y) / ch.SR
    treble, bass, rms = ch.features(y)
    scores = ch.frame_scores(treble, bass, rms)
    segs = ch._clean(ch._segments(ch.viterbi(scores), duration), none=scores.shape[0] - 1)
    track = ch.from_segments(segs)
    assert [c.name for c in track.chords] == ["C", "G", "Am", "F"]
    assert abs(track.chords[1].start - 3.0) < 0.5 and abs(track.chords[3].end - 12.0) < 0.6
    assert track.key in ("C", "Am")


def test_spelling_follows_key():
    segs = [(0, 2, 10), (2, 4, 3), (4, 6, 5), (6, 8, 10)]  # Bb Eb F Bb -> flat key
    track = ch.from_segments(segs)
    assert [c.name for c in track.chords] == ["Bb", "Eb", "F", "Bb"] and track.key == "Bb"


def test_short_segments_merged_and_gaps_bridged():
    none = 24
    segs = [(0, 2, 0), (2, 2.3, 7), (2.3, 4, 0), (4, 5, none), (5, 7, 9), (7, 12, none), (12, 14, 5)]
    out = ch._clean(segs, none)
    assert [(s, round(a, 1), round(b, 1)) for a, b, s in out] == [(0, 0, 5), (9, 5, 7), (5, 12, 14)]


def test_chord_marks_and_ass():
    ln = Line([Word("Under", 1.0, 1.4), Word("the", 1.5, 1.7), Word("light", 1.8, 2.4), Word("tonight", 2.5, 3.2)])
    chords = [Chord(0, 1.9, 0, "", "C"), Chord(1.9, 2.0, 7, "", "G"), Chord(2.0, 5, 9, "m", "Am")]
    # C is in effect at the start; G and Am both change during "light" -> Am wins
    assert [(k, c.name) for k, c in chord_marks(ln, chords)] == [(0, "C"), (2, "Am")]
    ass = build_ass([ln], title="", artist=None, duration=6, style=Style(), chords=chords)
    assert ass.count(",Chord,,") == 2 and "}Am" in ass and "\\1c&HFFD38F&" in ass


def test_panel_track(tmp_path: Path):
    pytest.importorskip("PIL")
    from app.pipeline.chord_diagrams import GUITAR, UKULELE, build_track, shape

    assert all(len(s) == 6 for q in GUITAR.values() for s in q) and all(len(s) == 4 for q in UKULELE.values() for s in q)
    assert shape("guitar", Chord(0, 1, 5, "")) == [1, 3, 3, 2, 1, 1]  # F barre
    chords = [Chord(1, 3, 0, "", "C"), Chord(3, 5, 7, "", "G"), Chord(5, 7, 0, "", "C"), Chord(7, 9, 7, "", "G")]
    for inst in ("guitar", "ukulele", "piano", "names"):
        playlist, x, y = build_track(chords, inst, width=1280, height=720, duration=10, out_dir=tmp_path,
                                     font_name="Noto Sans", color="#8FD3FF", text_color="#FFFFFF", bg_color="#14121F")
        text = playlist.read_text()
        durations = [float(line.split()[1]) for line in text.splitlines() if line.startswith("duration")]
        assert abs(sum(durations) - 11) < 0.01 and 0 < x < 1280 and 0 < y < 720
        assert len(list(playlist.parent.glob("*.png"))) == 4  # blank, C>G, G>C, G>end; C>G is reused


def test_options_cleaning():
    from app.jobs import USER_OPTIONS, clean_options, options_info

    s = {k: v[1] for k, v in SETTINGS_SCHEMA.items()}
    raw = {"chords": "guitar", "background_mode": "ai", "ai_max_images": 50, "font_size": 99, "ai_image_style": "nope"}
    assert clean_options(raw, s) == {"chords": "guitar", "background_mode": "ai"}  # bad values/keys dropped
    assert clean_options({"ai_max_images": 4}, s) == {"ai_max_images": 4}
    s["ai_max_images"] = 3
    assert clean_options({"ai_max_images": 4}, s) == {"ai_max_images": 3}
    s["user_ai"] = False
    assert clean_options(raw, s) == {"chords": "guitar"}
    assert options_info(s)["choices"]["background_mode"] == ["procedural"]
    s["user_options"] = False
    assert clean_options(raw, s) == {} and not options_info(s)["enabled"]
    assert set(options_info(s)["defaults"]) == set(USER_OPTIONS)


def test_bot_card():
    pytest.importorskip("aiogram")
    from app.bot import card_keyboard, card_text

    o = {"background_mode": "ai", "ai_image_style": "anime", "chords": "guitar"}
    kb = card_keyboard("en", o, ai_allowed=True)
    buttons = [b for row in kb.inline_keyboard for b in row]
    on = {b.text for b in buttons if b.text.startswith("✅")}
    assert on == {"✅ 🖼 AI art from the lyrics", "✅ Anime", "✅ 🎸 Guitar"}
    assert all(len(b.callback_data.encode()) <= 64 for b in buttons)  # Telegram limit
    assert "Anime" in card_text("en", o) and "Guitar" in card_text("en", o)
    o["background_mode"] = "procedural"
    no_ai = [b.callback_data for row in card_keyboard("ru", o, ai_allowed=False).inline_keyboard for b in row]
    assert not any("background_mode" in d or "ai_image_style" in d for d in no_ai)
