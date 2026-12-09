"""Download ML models ahead of time (e.g. during `docker build` or first deploy).

Usage: python -m app.preload [whisper_model] [demucs_model]
"""
import sys

from .pipeline import separate, transcribe


def main() -> None:
    whisper = sys.argv[1] if len(sys.argv) > 1 else "small"
    demucs = sys.argv[2] if len(sys.argv) > 2 else "htdemucs"
    print(f"loading demucs '{demucs}'…", flush=True)
    separate.get_model(demucs)
    print(f"loading whisper '{whisper}'…", flush=True)
    transcribe.get_model(whisper, "cpu")
    print("loading forced-alignment model (MMS_FA)…", flush=True)
    from .pipeline import forced_align

    forced_align._load("cpu")
    print("done")


if __name__ == "__main__":
    main()
