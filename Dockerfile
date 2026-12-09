FROM python:3.11-slim

# ffmpeg (with libass for karaoke subtitles), fonts with Cyrillic/Latin/Greek coverage + emoji-free CJK fallback
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg fonts-noto-core fonts-noto-cjk fonts-dejavu-core fontconfig ca-certificates curl unzip \
    && rm -rf /var/lib/apt/lists/* && fc-cache -f

# yt-dlp needs a JavaScript runtime to solve YouTube's player challenges
COPY --from=denoland/deno:bin-2.5.6 /deno /usr/local/bin/deno

WORKDIR /srv
COPY requirements.txt .
# CPU wheels for torch by default; for GPU build with --build-arg TORCH_INDEX=https://download.pytorch.org/whl/cu124
ARG TORCH_INDEX=https://download.pytorch.org/whl/cpu
RUN pip install --no-cache-dir --extra-index-url ${TORCH_INDEX} -r requirements.txt
# kept as a separate layer so changing it doesn't re-download PyTorch
COPY requirements-extra.txt .
RUN pip install --no-cache-dir -r requirements-extra.txt

ENV PYTHONUNBUFFERED=1 \
    DATA_DIR=/data \
    HF_HOME=/models/hf \
    TORCH_HOME=/models/torch \
    FONTS_DIR=/usr/share/fonts

COPY app ./app

# Optionally bake models into the image: docker build --build-arg PRELOAD=1 .
ARG PRELOAD=0
ARG WHISPER_MODEL=small
RUN if [ "$PRELOAD" = "1" ]; then python -m app.preload ${WHISPER_MODEL} htdemucs; fi

# Temporary job files live in tmpfs (see docker-compose.yml) so nothing ever reaches the disk
ENV WORK_DIR=/work
EXPOSE 8080
CMD ["python", "-m", "app.main"]
