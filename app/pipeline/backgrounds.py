"""Procedural, unobtrusive backgrounds.

Scene types (one palette per video, so the mix stays coherent):
  nebula     - domain-warped fractal clouds with faint stars
  aurora     - flowing light curtains over a night sky
  landscape  - layered hills at dusk with a soft glowing sun
  bokeh      - out-of-focus lights in three depth layers
  geometric  - large translucent soft shapes and rings
  ambient    - the video thumbnail, heavily blurred (like a music player's ambient mode)

Every image then gets a readability pass: the band behind the lyrics is extra blurred and
dimmed until its brightness is below a fixed limit, plus a vignette, so the text always reads well.
A separate transparent "particles" layer (drifting soft dust) is overlaid while rendering for depth.
"""
from __future__ import annotations

import colorsys
import math
import random
from pathlib import Path

PALETTES: dict[str, list[str]] = {
    "midnight": ["#0f1028", "#2a1b4d", "#4b2a6b", "#1d3b6e", "#6a4c93"],
    "ocean": ["#06202b", "#0b3d4f", "#145c6b", "#2a7f8f", "#1b4f72"],
    "dusk": ["#1e0f1c", "#4a1942", "#893168", "#c06c84", "#2d1e3e"],
    "forest": ["#0c1f17", "#143d2b", "#2d5a3d", "#4f7942", "#1f3b2c"],
    "ember": ["#1a0d0a", "#4a1c12", "#7a2e1a", "#b5552b", "#3d1a2a"],
    "aurora": ["#071a26", "#0f3b4a", "#1f6f6b", "#3a9188", "#3b2f63"],
}
SCENES = ("nebula", "aurora", "landscape", "bokeh", "geometric")
BAND_MAX_LUMA = 0.22  # max average brightness behind the lyrics (0..1)

RGB = tuple[float, float, float]


# ---------------------------------------------------------------- palette
def _hex(c: str) -> RGB:
    c = c.lstrip("#")
    return tuple(int(c[i : i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def palette_from_image(path: Path | None, n: int = 5) -> list[RGB] | None:
    """Dominant thumbnail colours, toned to calm variants. None if the thumbnail is nearly grey."""
    if not path:
        return None
    try:
        from PIL import Image

        img = Image.open(path).convert("RGB").resize((96, 54))
        q = img.quantize(colors=10, method=Image.Quantize.MEDIANCUT)
        counts = sorted(q.getcolors() or [], reverse=True)
        pal = q.getpalette() or []
    except Exception:
        return None
    colors: list[RGB] = []
    weight_sat = total = 0.0
    for count, idx in counts:
        r, g, b = (pal[idx * 3 + k] / 255 for k in range(3))
        h, s, v = colorsys.rgb_to_hsv(r, g, b)
        weight_sat += s * count
        total += count
        if s < 0.15:  # skip greys, keep colour accents
            continue
        colors.append(colorsys.hsv_to_rgb(h, min(s, 0.8), min(max(v, 0.25), 0.7)))
    if len(colors) < 2 or weight_sat / max(total, 1) < 0.18:
        return None
    return colors[:n]


def choose_palette(style: str, thumbnail: Path | None, rng: random.Random) -> list[RGB]:
    if style == "thumbnail":
        pal = palette_from_image(thumbnail)
        if pal:
            return pal
        style = "random"
    if style not in PALETTES:
        style = rng.choice(list(PALETTES))
    return [_hex(c) for c in PALETTES[style]]


def _luma(c) -> float:
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _shade(c: RGB, v: float | None = None, s_mul: float = 1.0, v_mul: float = 1.0) -> RGB:
    h, s, val = colorsys.rgb_to_hsv(*c)
    return colorsys.hsv_to_rgb(h, min(1.0, s * s_mul), min(1.0, (v if v is not None else val) * v_mul))


# ---------------------------------------------------------------- numeric helpers
def _fbm(h: int, w: int, nr, octaves: int = 5, base: int = 3, persistence: float = 0.5):
    import numpy as np
    from PIL import Image

    out = np.zeros((h, w), np.float32)
    amp = total = 0.0
    amp = 1.0
    for o in range(octaves):
        gh = base * 2**o + 2
        gw = int(gh * w / h) + 2
        grid = nr.random((gh, gw)).astype(np.float32)
        out += np.asarray(Image.fromarray(grid).resize((w, h), Image.BICUBIC)) * amp
        total += amp
        amp *= persistence
    out /= total
    return (out - out.min()) / (np.ptp(out) + 1e-6)


def _sample(img, xs, ys):
    import numpy as np

    h, w = img.shape
    xs = np.clip(xs, 0, w - 1.001)
    ys = np.clip(ys, 0, h - 1.001)
    x0, y0 = xs.astype(np.int32), ys.astype(np.int32)
    fx, fy = xs - x0, ys - y0
    top = img[y0, x0] * (1 - fx) + img[y0, x0 + 1] * fx
    bot = img[y0 + 1, x0] * (1 - fx) + img[y0 + 1, x0 + 1] * fx
    return top * (1 - fy) + bot * fy


def _ramp(t, colors: list[RGB]):
    import numpy as np

    c = np.array(colors, np.float32)
    pos = np.clip(t, 0, 1) * (len(c) - 1)
    i = np.minimum(pos.astype(np.int32), len(c) - 2)
    f = (pos - i)[..., None]
    return c[i] * (1 - f) + c[i + 1] * f


def _to_image(arr, w: int, h: int, blur: float = 0):
    import numpy as np
    from PIL import Image, ImageFilter

    img = Image.fromarray((np.clip(arr, 0, 1) * 255).astype(np.uint8), "RGB")
    if img.size != (w, h):
        img = img.resize((w, h), Image.BICUBIC)
    return img.filter(ImageFilter.GaussianBlur(blur)) if blur else img


def _grid(h: int, w: int):
    import numpy as np

    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    return yy / h, xx / w


def _stars(img, rng: random.Random, count: int, top: float = 0.0, bottom: float = 1.0):
    from PIL import Image, ImageDraw, ImageFilter

    w, h = img.size
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for _ in range(count):
        x, y = rng.uniform(0, w), rng.uniform(top * h, bottom * h)
        r = rng.uniform(0.5, 1.5) * w / 1280
        d.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255, rng.randint(40, 150)))
    layer = layer.filter(ImageFilter.GaussianBlur(0.6 * w / 1280))
    return Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")


# ---------------------------------------------------------------- scenes
def scene_nebula(w, h, colors, rng, thumb=None):
    import numpy as np

    sw, sh = w // 4, h // 4
    nr = np.random.default_rng(rng.randrange(2**32))
    q, r = _fbm(sh, sw, nr, 3, 1, 0.4), _fbm(sh, sw, nr, 3, 1, 0.4)
    base = _fbm(sh, sw, nr, 5, 2, 0.5)
    yy, xx = np.mgrid[0:sh, 0:sw].astype(np.float32)
    k = rng.uniform(0.15, 0.25)
    t = _sample(base, xx + (q - 0.5) * sw * k, yy + (r - 0.5) * sh * k)
    t = np.clip((t - 0.3) / 0.6, 0, 1) ** 1.8 * 0.8  # mostly dark sky with a few wispy clouds
    cols = sorted(colors, key=_luma)
    ramp = [_shade(cols[0], v_mul=0.3)] + [_shade(c, s_mul=1.05) for c in cols[1:]]
    img = _ramp(t, ramp) * (0.85 + 0.3 * q[..., None])
    return _stars(_to_image(img, w, h, blur=w / 260), rng, rng.randint(60, 140))


def scene_aurora(w, h, colors, rng, thumb=None):
    import numpy as np

    sw, sh = w // 3, h // 3
    nr = np.random.default_rng(rng.randrange(2**32))
    yy, xx = _grid(sh, sw)
    cols = sorted(colors, key=_luma)
    top, bottom = np.array(_shade(cols[0], v_mul=0.25)), np.array(_shade(cols[min(1, len(cols) - 1)], v_mul=0.5))
    img = top * (1 - yy[..., None]) + bottom * yy[..., None]
    rays = _fbm(sh, sw, nr, 5, 6)  # vertical curtain texture
    for _ in range(rng.randint(2, 4)):
        col = np.array(_shade(rng.choice(cols[len(cols) // 2 :]), v=rng.uniform(0.75, 0.95), s_mul=1.3))
        wobble = _fbm(sh, sw, nr, 3, 2)[sh // 2]
        curve = (rng.uniform(0.3, 0.62) + rng.uniform(0.04, 0.12) * np.sin(2 * math.pi * rng.uniform(0.6, 1.6) * xx
                 + rng.uniform(0, 6.28)) + 0.08 * (wobble[None, :] - 0.5))
        d = yy - curve
        m = np.where(d > 0, np.exp(-(d / 0.03) ** 2), np.exp(d / rng.uniform(0.12, 0.28)))
        streak = 0.45 + 0.55 * rays[sh // 3][None, :] * (0.7 + 0.3 * rays)
        img = img + col * (m * streak * rng.uniform(0.3, 0.5))[..., None]
    return _stars(_to_image(img, w, h, blur=w / 500), rng, rng.randint(80, 160), bottom=0.7)


def scene_landscape(w, h, colors, rng, thumb=None):
    import numpy as np

    sw, sh = w // 3, h // 3
    nr = np.random.default_rng(rng.randrange(2**32))
    yy, xx = _grid(sh, sw)
    cols = sorted(colors, key=_luma)
    zenith = np.array(_shade(cols[0], v_mul=0.4))
    horizon = np.array(_shade(cols[-1], v=0.75))
    t = np.clip(yy / 0.68, 0, 1) ** 1.6
    img = zenith * (1 - t[..., None]) + horizon * t[..., None]
    sx, sy = rng.uniform(0.2, 0.8), rng.uniform(0.5, 0.62)
    d2 = ((xx - sx) * sw / sh) ** 2 + (yy - sy) ** 2
    glow = np.array(_shade(cols[-1], v=1.0, s_mul=0.7))
    img = img + glow * (0.55 * np.exp(-d2 / 0.02) + 0.25 * np.exp(-d2 / 0.12))[..., None]
    layers = rng.randint(3, 5)
    for i in range(layers):
        depth = i / (layers - 1)
        noise = _fbm(sh, sw, nr, 4, 2 + i)[sh // 2]
        ridge = (0.6 + 0.085 * i + rng.uniform(0.02, 0.05) * np.sin(2 * math.pi * rng.uniform(0.5, 2) * xx[0]
                 + rng.uniform(0, 6.28)) + (0.10 - 0.015 * i) * (noise - 0.5))
        col = horizon * (1 - (0.35 + 0.65 * depth)) + np.array(_shade(cols[0], v_mul=0.25)) * (0.35 + 0.65 * depth)
        m = np.clip((yy - ridge[None, :]) * sh / 1.5, 0, 1)[..., None]
        img = img * (1 - m) + col * m
    return _stars(_to_image(img, w, h, blur=w / 700), rng, rng.randint(40, 90), bottom=0.45)


def _soft_gradient(w, h, colors, rng):
    import numpy as np

    cols = sorted(colors, key=_luma)
    sw, sh = w // 8, h // 8
    yy, xx = _grid(sh, sw)
    ang = rng.uniform(0, 2 * math.pi)
    t = xx * math.cos(ang) + yy * math.sin(ang)
    t = (t - t.min()) / (np.ptp(t) + 1e-6)
    a, b = np.array(_shade(cols[0], v_mul=0.45)), np.array(_shade(cols[min(2, len(cols) - 1)], v_mul=0.55))
    return _to_image(a * (1 - t[..., None]) + b * t[..., None], w, h, blur=4)


def scene_bokeh(w, h, colors, rng, thumb=None):
    from PIL import Image, ImageDraw, ImageFilter

    base = _soft_gradient(w, h, colors, rng).convert("RGBA")
    s = w / 1280
    for count, rmin, rmax, blur, amin, amax in ((45, 6, 16, 6, 40, 90), (18, 18, 40, 3, 50, 100), (6, 50, 95, 12, 30, 70)):
        layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        for _ in range(rng.randint(count // 2, count)):
            c = _shade(rng.choice(colors), v=rng.uniform(0.7, 1.0), s_mul=0.8)
            rgb = tuple(int(x * 255) for x in c)
            r = rng.uniform(rmin, rmax) * s
            x, y = rng.uniform(-r, w + r), rng.uniform(-r, h + r)
            a = rng.randint(amin, amax)
            d.ellipse((x - r, y - r, x + r, y + r), fill=(*rgb, a), outline=(*rgb, min(255, a + 50)), width=max(1, int(r / 9)))
        base = Image.alpha_composite(base, layer.filter(ImageFilter.GaussianBlur(blur * s)))
    return base.convert("RGB")


def scene_geometric(w, h, colors, rng, thumb=None):
    from PIL import Image, ImageDraw, ImageFilter

    base = _soft_gradient(w, h, colors, rng).convert("RGBA")
    s = w / 1280
    for _ in range(rng.randint(6, 10)):
        layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        rgb = tuple(int(x * 255) for x in _shade(rng.choice(colors), v=rng.uniform(0.45, 0.8)))
        a = rng.randint(22, 55)
        cx, cy, r = rng.uniform(0, w), rng.uniform(0, h), rng.uniform(120, 420) * s
        kind = rng.choice(("circle", "triangle", "band", "ring"))
        if kind == "circle":
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(*rgb, a))
        elif kind == "ring":
            d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(*rgb, a + 25), width=max(2, int(r / 14)))
        elif kind == "triangle":
            rot = rng.uniform(0, 2 * math.pi)
            d.polygon([(cx + r * math.cos(rot + k * 2.094), cy + r * math.sin(rot + k * 2.094)) for k in range(3)], fill=(*rgb, a))
        else:
            rot, length, thick = rng.uniform(0, math.pi), r * 3, r * 0.35
            dx, dy = math.cos(rot), math.sin(rot)
            px, py = -dy * thick, dx * thick
            d.polygon([(cx - dx * length - px, cy - dy * length - py), (cx + dx * length - px, cy + dy * length - py),
                       (cx + dx * length + px, cy + dy * length + py), (cx - dx * length + px, cy - dy * length + py)],
                      fill=(*rgb, a))
        base = Image.alpha_composite(base, layer)
    return base.convert("RGB").filter(ImageFilter.GaussianBlur(2.5 * s))


def scene_ambient(w, h, colors, rng, thumb=None):
    from PIL import Image, ImageEnhance, ImageFilter, ImageOps

    if not thumb:
        return scene_nebula(w, h, colors, rng)
    img = Image.open(thumb).convert("RGB")
    zoom = rng.uniform(1.1, 1.5)  # a different crop each time
    img = ImageOps.fit(img, (int(w / zoom), int(h / zoom)), centering=(rng.uniform(0.2, 0.8), rng.uniform(0.2, 0.8)))
    img = img.resize((w // 4, h // 4), Image.BILINEAR).filter(ImageFilter.GaussianBlur(w / 140))
    img = img.resize((w, h), Image.BICUBIC).filter(ImageFilter.GaussianBlur(w / 200))
    return ImageEnhance.Brightness(ImageEnhance.Color(img).enhance(1.25)).enhance(0.75)


SCENE_FUNCS = {"nebula": scene_nebula, "aurora": scene_aurora, "landscape": scene_landscape,
               "bokeh": scene_bokeh, "geometric": scene_geometric, "ambient": scene_ambient}


# ---------------------------------------------------------------- readability
def readability(img):
    """Calm and dim the lyrics band adaptively, add a vignette."""
    import numpy as np
    from PIL import ImageFilter

    w, h = img.size
    arr = np.asarray(img).astype(np.float32) / 255
    soft = np.asarray(img.filter(ImageFilter.GaussianBlur(w / 70))).astype(np.float32) / 255
    yy, xx = _grid(h, w)
    band = np.exp(-(((yy - 0.5) / 0.17) ** 2))[..., None]
    arr = arr * (1 - 0.75 * band) + soft * 0.75 * band  # less detail behind the text
    luma = arr @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    rows = slice(int(h * 0.36), int(h * 0.66))
    current = float(luma[rows].mean())
    factor = min(1.0, BAND_MAX_LUMA / max(current, 1e-3)) * 0.85
    arr = arr * (1 - band * (1 - factor))
    vignette = 1 - 0.45 * np.clip(((xx - 0.5) * 1.15) ** 2 + ((yy - 0.5) * 1.35) ** 2, 0, 1)
    arr = arr * vignette[..., None] * 0.95
    return _to_image(arr, w, h)


# ---------------------------------------------------------------- particles layer
def make_particles(width: int, height: int, colors: list[RGB], rng: random.Random):
    """Transparent layer of soft dust, tiling vertically: size (width, 2*height) with identical halves."""
    from PIL import Image, ImageDraw, ImageFilter

    s = width / 1280
    tile = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    for count, rmin, rmax, blur, amin, amax in ((70, 1.0, 2.5, 0.8, 50, 120), (20, 3, 7, 2.5, 30, 70), (5, 12, 22, 7, 18, 40)):
        layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        for _ in range(count):
            rgb = tuple(int(x * 255) for x in _shade(rng.choice(colors), v=1.0, s_mul=0.35))
            r = rng.uniform(rmin, rmax) * s
            x, y = rng.uniform(0, width), rng.uniform(0, height)
            for oy in (-height, 0, height):  # wrap so the tile is seamless
                d.ellipse((x - r, y + oy - r, x + r, y + oy + r), fill=(*rgb, rng.randint(amin, amax)))
        tile = Image.alpha_composite(tile, layer.filter(ImageFilter.GaussianBlur(blur * s)))
    out = Image.new("RGBA", (width, height * 2))
    out.paste(tile, (0, 0))
    out.paste(tile, (0, height))
    return out


# ---------------------------------------------------------------- public API
def pick_scenes(scene: str, count: int, has_thumb: bool, rng: random.Random) -> list[str]:
    if scene == "ambient" and has_thumb:
        return ["ambient"] * count
    if scene in SCENES:
        return [scene] * count
    pool = rng.sample(SCENES, 3)
    seq = [pool[i % len(pool)] for i in range(count)]
    if has_thumb and count > 1:
        seq[0] = "ambient"  # open with the song's own colours
    return seq


def generate(count: int, width: int, height: int, *, style: str, thumbnail: Path | None, out_dir: Path,
             seed: int | None = None, scene: str = "mix",
             particles_size: tuple[int, int] | None = None) -> tuple[list[Path], Path | None]:
    """Write `count` background images and, if `particles_size` (the video frame size) is given,
    a particles layer. Returns (images, particles_path)."""
    rng = random.Random(seed)
    colors = choose_palette(style, thumbnail, rng)
    paths = []
    for i, sc in enumerate(pick_scenes(scene, count, thumbnail is not None, rng)):
        p = out_dir / f"bg_{i:02d}.png"
        readability(SCENE_FUNCS[sc](width, height, colors, rng, thumbnail)).save(p, compress_level=1)
        paths.append(p)
    part_path = None
    if particles_size:
        part_path = out_dir / "particles.png"
        make_particles(*particles_size, colors, rng).save(part_path, compress_level=1)
    return paths, part_path
