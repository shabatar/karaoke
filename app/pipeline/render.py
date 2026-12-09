"""Compose the final karaoke video with ffmpeg.

Background: a slow-panning slideshow of soft images with long cross-fades.
Overlay: the ASS karaoke script (libass). Audio: the instrumental stem.
Bitrate is capped so the file fits Telegram's upload limit.
"""
from __future__ import annotations

import math
import subprocess
from pathlib import Path
from typing import Callable

from .errors import Cancelled, PipelineError

FPS = 25
SEGMENT = 20.0  # seconds each background is on screen
FADE = 3.0  # cross-fade length
OVERSCAN = 1.12  # background images are larger than the frame so they can pan
AUDIO_KBPS = 160


def _esc(path: str) -> str:
    return path.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def slide_count(duration: float, segment: float = SEGMENT) -> int:
    return max(1, math.ceil((duration - FADE) / segment))


PARTICLE_SPEED = 9  # px/s upward drift of the dust layer (at 720p)


def build_command(*, images: list[Path], audio: Path, ass_name: str, duration: float, width: int, height: int,
                  out: Path, fonts_dir: str, size_limit_mb: float, scale_height: int | None = None,
                  particles: Path | None = None, segment: float = SEGMENT,
                  chord_panel: tuple[Path, int, int] | None = None) -> list[str]:
    n = slide_count(duration, segment)
    clip = segment + FADE
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-loglevel", "error"]
    for i in range(n):
        cmd += ["-loop", "1", "-framerate", str(FPS), "-t", f"{clip:.3f}", "-i", str(images[i % len(images)])]
    inputs = n
    if particles:
        cmd += ["-loop", "1", "-framerate", str(FPS), "-t", f"{duration + 1:.3f}", "-i", str(particles)]
        p_idx, inputs = inputs, inputs + 1
    if chord_panel:
        cmd += ["-f", "concat", "-safe", "0", "-i", str(chord_panel[0])]
        c_idx, inputs = inputs, inputs + 1
    cmd += ["-i", str(audio)]
    a_idx = inputs

    f = []
    for i in range(n):
        ph = i * 1.7
        f.append(
            f"[{i}:v]crop={width}:{height}:"
            f"x='(iw-ow)/2*(1+0.9*sin(t*0.07+{ph:.2f}))':y='(ih-oh)/2*(1+0.9*cos(t*0.05+{ph:.2f}))',"
            f"setsar=1,format=yuv420p[v{i}]"
        )
    prev = "v0"
    for i in range(1, n):
        f.append(f"[{prev}][v{i}]xfade=transition=fade:duration={FADE}:offset={i * segment:.3f}[x{i}]")
        prev = f"x{i}"
    if particles:
        speed = PARTICLE_SPEED * height / 720
        f.append(f"[{p_idx}:v]format=rgba[pt]")
        f.append(f"[{prev}][pt]overlay=x=0:y='-mod(t*{speed:.2f},{height})':shortest=0,format=yuv420p[ov]")
        prev = "ov"
    if chord_panel:
        _, px, py = chord_panel
        f.append(f"[{c_idx}:v]fps={FPS},format=rgba[cp]")
        f.append(f"[{prev}][cp]overlay=x={px}:y={py}:eof_action=pass,format=yuv420p[cv]")
        prev = "cv"
    tail = f",scale=-2:{scale_height}:flags=lanczos" if scale_height else ""
    f.append(f"[{prev}]subtitles=filename={ass_name}:fontsdir='{_esc(fonts_dir)}'{tail}[vout]")

    total_kbps = size_limit_mb * 8 * 1024 * 0.93 / max(duration, 1)
    video_kbps = int(max(250, min(3500, total_kbps - AUDIO_KBPS)))
    cmd += [
        "-filter_complex", ";".join(f),
        "-map", "[vout]", "-map", f"{a_idx}:a",
        "-t", f"{duration:.3f}",
        "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-crf", "23",
        "-maxrate", f"{video_kbps}k", "-bufsize", f"{video_kbps * 2}k",
        "-pix_fmt", "yuv420p", "-r", str(FPS), "-g", str(FPS * 4),
        "-c:a", "aac", "-b:a", f"{AUDIO_KBPS}k",
        "-movflags", "+faststart",
        "-progress", "pipe:1", "-nostats",
        str(out),
    ]
    return cmd


def run_ffmpeg(cmd: list[str], *, cwd: Path, duration: float, on_progress: Callable[[float], None]) -> None:
    err_path = cwd / "ffmpeg.log"
    with open(err_path, "wb") as err:
        proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=err, text=True)
        try:
            assert proc.stdout
            for line in proc.stdout:
                if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                    try:
                        us = int(line.split("=", 1)[1])
                    except ValueError:
                        continue
                    on_progress(us / 1e6 / duration if duration else 0)
            proc.wait()
        except Cancelled:
            proc.kill()
            proc.wait()
            raise
    if proc.returncode != 0:
        tail = err_path.read_text(errors="replace")[-1500:]
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {tail}")


def render(*, workdir: Path, images: list[Path], audio: Path, ass_path: Path, duration: float, width: int, height: int,
           fonts_dir: str, size_limit_mb: float, report, particles: Path | None = None,
           segment: float = SEGMENT, chord_panel: tuple[Path, int, int] | None = None) -> tuple[Path, int, int]:
    out = workdir / "karaoke.mp4"
    attempts = [(None, size_limit_mb, height)]
    if height > 480:  # fallback: smaller resolution if the first attempt is still too big
        attempts.append((480, size_limit_mb * 0.85, 480))
    for scale_h, limit, final_h in attempts:
        cmd = build_command(images=images, audio=audio, ass_name=ass_path.name, duration=duration, width=width,
                            height=height, out=out, fonts_dir=fonts_dir, size_limit_mb=limit, scale_height=scale_h,
                            particles=particles, segment=segment, chord_panel=chord_panel)
        run_ffmpeg(cmd, cwd=workdir, duration=duration, on_progress=lambda p: report("rendering", p))
        if out.stat().st_size <= size_limit_mb * 1024 * 1024:
            return out, round(final_h * width / height / 2) * 2, final_h
    raise PipelineError("too_big")
