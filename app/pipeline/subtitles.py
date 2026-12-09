"""Build an ASS (Advanced SubStation Alpha) karaoke script.

Each line uses `\\kf` tags, which libass renders as a smooth left-to-right colour
sweep across every word exactly while it is being sung - the moving "cursor".
Two lines are on screen at a time (alternating top/bottom slot) so the singer can
always read ahead.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from .lyrics import Line

LEAD_IN = 2.2  # show a line this long before its first word (if the slot is free)
HOLD = 0.5  # keep a finished line for a moment
MIN_PREVIEW = 0.8  # minimum read-ahead time when lines are dense
COUNTDOWN_GAP = 5.0  # show "● ● ●" countdown before lines that follow a long instrumental gap
CHAR_WIDTH = 0.56  # rough average glyph width as a fraction of the font size (bold sans)


@dataclass
class Style:
    width: int = 1280
    height: int = 720
    font_name: str = "Noto Sans"
    font_size: int = 60
    text_color: str = "#FFFFFF"
    highlight_color: str = "#FFD34D"
    outline_color: str = "#14121F"
    chord_color: str = "#8FD3FF"


def ass_time(t: float) -> str:
    cs = max(0, int(round(t * 100)))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def ass_color(hex_color: str, alpha: int = 0) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"&H{alpha:02X}{b:02X}{g:02X}{r:02X}"


def tag_color(hex_color: str) -> str:
    """Colour for override tags (\\1c): &HBBGGRR& (alpha is set separately)."""
    h = hex_color.lstrip("#")
    return f"&H{h[4:6]}{h[2:4]}{h[0:2]}&".upper()


def escape(text: str) -> str:
    return text.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", " ")


def karaoke_text(line: Line, show_start: float) -> str:
    """Render one line as `{\\k..}` / `{\\kf..}` tagged text starting at `show_start`."""
    parts: list[str] = []
    cursor = int(round(show_start * 100))  # centiseconds already "consumed" by tags

    def advance(t: float, minimum: int = 0) -> int:
        nonlocal cursor
        d = max(minimum, int(round(t * 100)) - cursor)
        cursor += d
        return d

    lead = advance(line.words[0].start)
    if lead:
        parts.append(f"{{\\k{lead}}}")
    for i, w in enumerate(line.words):
        if i:
            gap = advance(w.start)
            parts.append(f"{{\\k{gap}}} " if gap else " ")
        parts.append(f"{{\\kf{advance(w.end, minimum=1)}}}{escape(w.text)}")
    return "".join(parts)


@lru_cache(maxsize=4)
def _measure_font(font_name: str):
    """PIL font at 100 px plus its line height, matching how libass sizes fonts (size = ascent + descent)."""
    try:
        from PIL import ImageFont

        from .chord_diagrams import _font_path

        path = _font_path(font_name)
        if not path:
            return None
        font = ImageFont.truetype(path, 100)
        asc, desc = font.getmetrics()
        return font, asc + desc
    except Exception:
        return None


def text_width(text: str, font_name: str, size: float, spacing: float = 1.0) -> float:
    m = _measure_font(font_name)
    if not m:
        return len(text) * size * CHAR_WIDTH
    font, line_h = m
    return font.getlength(text) * size / line_h + spacing * len(text)


def _fit_size(text: str, style: Style) -> int:
    est = text_width(text, style.font_name, style.font_size)
    limit = style.width * 0.9
    return style.font_size if est <= limit else max(18, int(style.font_size * limit / est))


CHORD_SIZE = 0.56  # chord names, relative to the lyrics font size


def chord_marks(line: Line, chords) -> list[tuple[int, object]]:
    """(word index, chord) pairs: the chord in effect when the line starts, then every change during it."""
    words = line.words
    out: list[tuple[int, object]] = []
    for c in chords:
        if c.end <= words[0].start + 0.05 or c.start >= line.end - 0.05:
            continue
        k = 0 if c.start <= words[0].start + 0.05 else next(i for i, w in enumerate(words) if w.end > c.start)
        if out and out[-1][0] == k:
            out[-1] = (k, c)  # two changes on one word: the later chord is what's played while it's sung
        else:
            out.append((k, c))
    return out


def chord_events(line: Line, chords, *, show: float, hide: float, y: int, size: int, style: Style) -> list[str]:
    """Chord names above the words they change on; each lights up while it is being played."""
    marks = chord_marks(line, chords)
    if not marks:
        return []
    texts = [escape(w.text) for w in line.words]
    total = text_width(" ".join(texts), style.font_name, size)
    left = style.width / 2 - total / 2
    csize = max(14, int(style.font_size * CHORD_SIZE))
    label_y = int(y - size * 0.47)
    dim, lit = tag_color(style.text_color), tag_color(style.chord_color)
    out, min_x = [], 0.0
    for k, c in marks:
        x = left + (text_width(" ".join(texts[:k]) + " ", style.font_name, size) if k else 0)
        x = max(x, min_x, 8)
        name = escape(c.name)
        w = text_width(name, style.font_name, csize, spacing=0)
        x = min(x, style.width - w - 8)
        min_x = x + w + csize * 0.5
        on = max(0, int((c.start - show) * 1000))
        off = max(on + 1, int((c.end - show) * 1000))
        anim = f"\\t({on},{on + 60},\\1c{lit}\\1a&H00&)\\t({off},{off + 60},\\1c{dim}\\1a&H70&)"
        out.append(f"{{\\an1\\pos({int(x)},{label_y})\\fad(180,220){anim}}}{name}")
    return out


def schedule(lines: list[Line]) -> list[tuple[float, float]]:
    """Compute (show, hide) times. Line i shares a screen slot with line i±2."""
    n = len(lines)
    hide = [0.0] * n
    show = [0.0] * n
    for i, line in enumerate(lines):
        h = line.end + HOLD
        if i + 2 < n:  # free the slot early enough for line i+2 to be read ahead
            h = min(h, max(line.end, lines[i + 2].start - MIN_PREVIEW))
        hide[i] = h
    for i, line in enumerate(lines):
        s = max(0.0, line.start - LEAD_IN)
        if i >= 2:
            s = max(s, hide[i - 2])
        show[i] = min(s, line.start)
    return list(zip(show, hide))


def build_ass(lines: list[Line], *, title: str, artist: str | None, duration: float, style: Style,
              chords=None) -> str:
    """`chords`: optional list of chords.Chord; their names are shown above the lyrics."""
    W, H, fs = style.width, style.height, style.font_size
    if chords:  # leave a row above every line for the chord names
        slot_y = (int(H * 0.40), int(H * 0.40 + fs * 2.05))
    else:
        slot_y = (int(H * 0.44), int(H * 0.44 + fs * 1.45))
    cx = W // 2
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Karaoke,{style.font_name},{fs},{ass_color(style.highlight_color)},{ass_color(style.text_color)},{ass_color(style.outline_color)},&H8C000000,-1,0,0,0,100,100,1,0,1,{max(2, fs // 15)},{max(1, fs // 30)},5,20,20,20,1
Style: Title,{style.font_name},{int(fs * 1.15)},{ass_color(style.text_color)},{ass_color(style.text_color)},{ass_color(style.outline_color)},&H8C000000,-1,0,0,0,100,100,1,0,1,{max(2, fs // 15)},{max(1, fs // 30)},5,40,40,20,1
Style: Sub,{style.font_name},{int(fs * 0.62)},{ass_color(style.text_color, 0x40)},{ass_color(style.text_color)},{ass_color(style.outline_color)},&H8C000000,0,0,0,0,100,100,1,0,1,{max(1, fs // 22)},1,5,40,40,20,1
Style: Chord,{style.font_name},{max(14, int(fs * CHORD_SIZE))},{ass_color(style.text_color, 0x70)},{ass_color(style.text_color)},{ass_color(style.outline_color)},&H8C000000,-1,0,0,0,100,100,0,0,1,{max(2, fs // 18)},{max(1, fs // 30)},1,20,20,20,1
Style: Dots,{style.font_name},{int(fs * 0.7)},{ass_color(style.highlight_color)},{ass_color(style.highlight_color)},{ass_color(style.outline_color)},&H8C000000,-1,0,0,0,100,100,6,0,1,{max(1, fs // 22)},1,5,20,20,20,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: list[str] = []

    def add(start: float, end: float, style_name: str, text: str, layer: int = 0) -> None:
        if end - start >= 0.05:
            events.append(f"Dialogue: {layer},{ass_time(start)},{ass_time(end)},{style_name},,0,0,0,,{text}")

    # Title card during the intro
    first_show = schedule(lines)[0][0] if lines else duration
    if lines and lines[0].start >= COUNTDOWN_GAP:
        first_show = min(first_show, lines[0].start - 3)  # leave room for the countdown dots
    title_end = min(first_show - 0.2, 8.0)
    if title_end >= 2.0:
        fade = "{\\fad(600,600)}"
        add(0.3, title_end, "Title", f"{fade}{{\\pos({cx},{int(H * 0.42)})}}{escape(title)}")
        if artist:
            add(0.3, title_end, "Sub", f"{fade}{{\\pos({cx},{int(H * 0.42 + fs * 1.3)})}}{escape(artist)}")

    times = schedule(lines)
    for i, (line, (show, hide)) in enumerate(zip(lines, times)):
        y = slot_y[i % 2]
        size = _fit_size(line.text, style)
        size_tag = f"\\fs{size}" if size != fs else ""
        add(show, hide, "Karaoke", f"{{\\an5\\pos({cx},{y})\\fad(180,220){size_tag}}}{karaoke_text(line, show)}")
        if chords:
            for text in chord_events(line, chords, show=show, hide=hide, y=y, size=size, style=style):
                add(show, hide, "Chord", text, layer=1)

        prev_end = lines[i - 1].end if i else 0.0
        if line.start - prev_end >= COUNTDOWN_GAP:
            dots_y = slot_y[0] - int(fs * (1.6 if chords else 1.25))
            for k in (3, 2, 1):
                s = line.start - k
                e = line.start - k + 1 if k > 1 else line.start - 0.05
                add(max(s, prev_end + 0.3), e, "Dots", f"{{\\an5\\pos({cx},{dots_y})}}" + " ".join(["●"] * k), layer=1)

    return header + "\n".join(events) + "\n"
