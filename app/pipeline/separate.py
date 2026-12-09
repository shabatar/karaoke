"""Vocal / instrumental separation with Demucs (Hybrid Transformer Demucs)."""
from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

_lock = threading.Lock()
_models: dict[str, object] = {}


@dataclass
class Stems:
    vocals: Path
    instrumental: Path
    duration: float
    harmonic: Path | None = None  # accompaniment without drums (for chord recognition)


def get_model(name: str):
    from demucs.pretrained import get_model as load

    with _lock:
        if name not in _models:
            model = load(name)
            model.eval()
            _models[name] = model
        return _models[name]


def separate(audio_path: Path, workdir: Path, *, model_name: str = "htdemucs", device: str = "cpu",
             harmonic: bool = False) -> Stems:
    import soundfile as sf
    import torch
    from demucs.apply import apply_model
    from demucs.audio import AudioFile

    model = get_model(model_name)
    sr = model.samplerate
    wav = AudioFile(audio_path).read(streams=0, samplerate=sr, channels=model.audio_channels)
    ref = wav.mean(0)
    mean, std = ref.mean(), ref.std() + 1e-8
    with torch.no_grad():
        sources = apply_model(
            model, ((wav - mean) / std)[None], device=device, shifts=1, split=True, overlap=0.25, progress=False
        )[0]
    sources = sources * std + mean
    vi = model.sources.index("vocals")
    vocals = sources[vi]
    instrumental = sources[[i for i in range(len(model.sources)) if i != vi]].sum(0)

    out_v, out_i = workdir / "vocals.wav", workdir / "instrumental.wav"
    outputs = [(vocals, out_v), (instrumental, out_i)]
    out_h = None
    if harmonic:
        keep = [i for i, name in enumerate(model.sources) if name not in ("vocals", "drums")]
        out_h = workdir / "harmonic.wav"
        outputs.append((sources[keep].sum(0).mean(0, keepdim=True), out_h))
    for tensor, path in outputs:
        sf.write(path, tensor.clamp(-1, 1).cpu().numpy().T, sr, subtype="PCM_16")
    return Stems(vocals=out_v, instrumental=out_i, duration=wav.shape[-1] / sr, harmonic=out_h)
