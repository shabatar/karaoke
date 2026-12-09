"""Chord panel in the corner of the video: the current chord (name + fingering diagram) and the next one.

The panel images are drawn with PIL (one per distinct current/next pair) and played as a single
image stream with ffmpeg's concat demuxer, so it costs one overlay no matter how many chords.

Instruments:
  names    - chord names only (no diagram)
  guitar   - 6-string chord box (standard tuning, open and barre shapes)
  ukulele  - 4-string chord box (GCEA)
  piano    - two-octave keyboard with the chord's keys lit (root position)
"""
from __future__ import annotations

import subprocess
from functools import lru_cache
from pathlib import Path

from .chords import Chord

# shapes per root (C, C#, D, ... B); strings from low to high; x = muted
GUITAR = {
    "": ["x32010", "x46664", "xx0232", "x68886", "022100", "133211", "244322", "320003", "466544", "x02220", "x13331", "x24442"],
    "m": ["x35543", "x46654", "xx0231", "x68876", "022000", "133111", "244222", "355333", "466444", "x02210", "x13321", "x24432"],
}
UKULELE = {
    "": ["0003", "1114", "2220", "0331", "4442", "2010", "3121", "0232", "5343", "2100", "3211", "4322"],
    "m": ["0333", "1104", "2210", "3321", "0432", "1013", "2120", "0231", "4342", "2000", "3111", "4222"],
}
INSTRUMENTS = ("names", "guitar", "ukulele", "piano")
MARGIN = 26  # px from the frame edge at 720p


def shape(instrument: str, chord: Chord) -> list[int] | None:
    table = {"guitar": GUITAR, "ukulele": UKULELE}.get(instrument)
    if not table:
        return None
    return [-1 if ch == "x" else int(ch) for ch in table[chord.quality][chord.root]]


@lru_cache(maxsize=8)
def _font_path(name: str) -> str | None:
    try:
        out = subprocess.run(["fc-match", "-f", "%{file}", f"{name}:bold"], capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def _font(name: str, px: int):
    from PIL import ImageFont

    path = _font_path(name)
    try:
        return ImageFont.truetype(path, px) if path else ImageFont.load_default(px)
    except OSError:
        return ImageFont.load_default(px)


def _rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha


class Panel:
    def __init__(self, instrument: str, height: int, *, font_name: str, color: str, text_color: str, bg_color: str):
        self.instrument, self.font_name = instrument, font_name
        self.k = k = height / 720
        self.color, self.text, self.bg = _rgba(color), _rgba(text_color), _rgba(bg_color, 150)
        self.dim = _rgba(text_color, 120)
        if instrument == "piano":
            self.w, self.h = int(300 * k), int(150 * k)
        elif instrument in ("guitar", "ukulele"):
            self.w, self.h = int(200 * k), int(214 * k)
        else:
            self.w, self.h = int(190 * k), int(74 * k)
        self.margin = int(MARGIN * k)

    def blank(self):
        from PIL import Image

        return Image.new("RGBA", (self.w, self.h), (0, 0, 0, 0))

    def draw(self, cur: Chord, nxt: Chord | None):
        from PIL import Image, ImageDraw

        k = self.k
        img = Image.new("RGBA", (self.w, self.h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((0, 0, self.w - 1, self.h - 1), radius=int(16 * k), fill=self.bg)
        pad = int(14 * k)
        d.text((pad, int(8 * k)), cur.name, font=_font(self.font_name, int(40 * k)), fill=self.color)
        if nxt:
            f = _font(self.font_name, int(22 * k))
            label = f"› {nxt.name}"
            d.text((self.w - pad - d.textlength(label, font=f), int(20 * k)), label, font=f, fill=self.dim)
        top = int(64 * k)
        if self.instrument == "piano":
            self._piano(d, cur, (pad, top, self.w - pad, self.h - pad))
        elif self.instrument in ("guitar", "ukulele"):
            self._box(d, shape(self.instrument, cur), (pad, top, self.w - pad, self.h - pad))
        return img

    def _box(self, d, frets: list[int], box: tuple[int, int, int, int]) -> None:
        k = self.k
        n = len(frets)
        x0, y0, x1, y1 = box
        marker = int(18 * k)
        rows = 4
        width = (n - 1) * int(26 * k) if n == 4 else (n - 1) * int(22 * k)
        left = x0 + (x1 - x0 - width) // 2
        sx = width / (n - 1)
        top = y0 + marker
        sy = (y1 - top) / rows
        fretted = [f for f in frets if f > 0]
        base = 1 if not fretted or max(fretted) <= 4 else min(fretted)
        line = max(1, int(2 * k))
        for r in range(rows + 1):
            y = top + r * sy
            d.line((left, y, left + width, y), fill=self.dim, width=line * (3 if r == 0 and base == 1 else 1))
        for s in range(n):
            x = left + s * sx
            d.line((x, top, x, top + rows * sy), fill=self.dim, width=line)
        if base > 1:
            f = _font(self.font_name, int(16 * k))
            d.text((left + width + sx * 0.36 + int(5 * k), top + sy * 0.5), f"{base}fr", font=f, fill=self.dim, anchor="lm")
        rad = sx * 0.36
        lowest = min(fretted) if fretted else 0
        holders = [s for s, f in enumerate(frets) if f == lowest]
        # barre: the lowest fret held on several strings up to the top string (on guitar from a bass string)
        if fretted and len(holders) >= 2 and holders[-1] == n - 1 and (n == 4 or holders[0] <= 1):
            first = holders[0]
            if all(f == -1 or f >= lowest for f in frets[first:]):
                y = top + (lowest - base + 0.5) * sy
                d.rounded_rectangle((left + first * sx - rad, y - rad, left + (n - 1) * sx + rad, y + rad),
                                    radius=rad, fill=self.color)
        for s, f in enumerate(frets):
            x = left + s * sx
            if f == -1:
                m = rad * 0.75
                y = y0 + marker / 2
                d.line((x - m, y - m, x + m, y + m), fill=self.dim, width=line)
                d.line((x - m, y + m, x + m, y - m), fill=self.dim, width=line)
            elif f == 0:
                y = y0 + marker / 2
                r = rad * 0.7
                d.ellipse((x - r, y - r, x + r, y + r), outline=self.text, width=line)
            else:
                y = top + (f - base + 0.5) * sy
                d.ellipse((x - rad, y - rad, x + rad, y + rad), fill=self.color)

    def _piano(self, d, chord: Chord, box: tuple[int, int, int, int]) -> None:
        x0, y0, x1, y1 = box
        whites = [0, 2, 4, 5, 7, 9, 11]
        n_white = 14
        kw = (x1 - x0) / n_white
        notes = {chord.root}
        for n in chord.notes[1:]:
            notes.add(n if n > chord.root else n + 12)
        line = max(1, int(1.5 * self.k))
        for i in range(n_white):
            pitch = whites[i % 7] + 12 * (i // 7)
            fill = self.color if pitch in notes else (236, 236, 240, 235)
            d.rounded_rectangle((x0 + i * kw, y0, x0 + (i + 1) * kw - line, y1), radius=int(3 * self.k),
                                fill=fill, outline=(30, 30, 36, 255), width=line)
        bw, bh = kw * 0.62, (y1 - y0) * 0.6
        for i in range(n_white - 1):
            w = whites[i % 7]
            if w in (4, 11):  # no black key after E and B
                continue
            pitch = w + 1 + 12 * (i // 7)
            cx = x0 + (i + 1) * kw - line / 2
            fill = self.color if pitch in notes else (24, 22, 30, 255)
            d.rounded_rectangle((cx - bw / 2, y0, cx + bw / 2, y0 + bh), radius=int(2 * self.k), fill=fill,
                                outline=(20, 20, 24, 255), width=line)


def build_track(chords: list[Chord], instrument: str, *, width: int, height: int, duration: float, out_dir: Path,
                font_name: str, color: str, text_color: str, bg_color: str) -> tuple[Path, int, int] | None:
    """Write the panel images and a concat playlist; return (playlist, x, y) for the overlay."""
    if not chords or instrument not in INSTRUMENTS:
        return None
    panel = Panel(instrument, height, font_name=font_name, color=color, text_color=text_color, bg_color=bg_color)
    folder = out_dir / "chord_panel"
    folder.mkdir(exist_ok=True)
    files: dict[tuple, str] = {}

    def image(key: tuple, make) -> str:
        if key not in files:
            name = f"p{len(files):03d}.png"
            make().save(folder / name, compress_level=1)
            files[key] = name
        return files[key]

    blank = image(("blank",), panel.blank)
    entries: list[tuple[str, float]] = []
    t = 0.0
    for i, c in enumerate(chords):
        if c.start - t > 0.04:
            entries.append((blank, c.start - t))
        nxt = chords[i + 1] if i + 1 < len(chords) else None
        name = image((c.name, nxt.name if nxt else None), lambda c=c, nxt=nxt: panel.draw(c, nxt))
        entries.append((name, c.end - max(t, c.start)))
        t = c.end
    entries.append((blank, max(0.5, duration - t + 1)))
    lines = ["ffconcat version 1.0"]
    for name, dur in entries:
        lines += [f"file '{name}'", f"duration {max(dur, 0.04):.3f}"]
    lines.append(f"file '{entries[-1][0]}'")  # the concat demuxer ignores the last duration otherwise
    playlist = folder / "panel.txt"
    playlist.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return playlist, width - panel.w - panel.margin, height - panel.h - panel.margin
