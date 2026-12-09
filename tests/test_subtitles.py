import re

from app.pipeline.lyrics import Line, Word
from app.pipeline.subtitles import Style, ass_color, ass_time, build_ass, karaoke_text, schedule


def line(*spec):
    return Line([Word(t, s, e) for t, s, e in spec])


def test_ass_time_and_color():
    assert ass_time(3723.456) == "1:02:03.46"
    assert ass_color("#FFD34D") == "&H004DD3FF"


def test_karaoke_tags_sum_to_line_duration():
    ln = line(("Hello", 5.0, 5.5), ("big", 5.8, 6.0), ("world", 6.0, 7.0))
    text = karaoke_text(ln, show_start=3.0)
    durations = [int(x) for x in re.findall(r"\\kf?(\d+)", text)]
    assert sum(durations) == 400  # 3.0 -> 7.0 seconds
    assert text.startswith("{\\k200}")  # lead-in before the first word
    assert "{\\kf50}Hello" in text and "{\\k30} {\\kf20}big" in text


def test_schedule_never_overlaps_same_slot():
    lines = [line((f"w{i}", i * 1.5, i * 1.5 + 1.2)) for i in range(8)]
    times = schedule(lines)
    for i in range(len(lines) - 2):
        assert times[i][1] <= times[i + 2][0] + 1e-9
    for (show, hide), ln in zip(times, lines):
        assert show <= ln.start and hide >= ln.end


def test_build_ass_has_title_countdown_and_escapes():
    lines = [line(("{bad}", 10.0, 10.5), ("text", 10.6, 11.0)), line(("next", 11.5, 12.0))]
    ass = build_ass(lines, title="Song", artist="Artist", duration=20, style=Style())
    assert "Style: Karaoke" in ass
    assert ",Title,," in ass and "Artist" in ass
    assert "● ● ●" in ass  # long intro -> countdown
    assert "{bad}" not in ass and "(bad)" in ass
