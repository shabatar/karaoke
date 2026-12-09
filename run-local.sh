#!/bin/sh
# Browser-only test mode (no Telegram): http://localhost:8080  ·  settings: http://localhost:8080/admin
set -e
cd "$(dirname "$0")"
docker build -q -t karaoke-bot:dev . >/dev/null
docker rm -f karaoke-local >/dev/null 2>&1 || true
COOKIES=""
if [ -f cookies.txt ]; then
  echo "using cookies.txt for YouTube"
  COOKIES="-v $PWD/cookies.txt:/secrets/cookies.txt:ro -e YTDLP_COOKIES_FILE=/secrets/cookies.txt"
fi
# API keys for AI backgrounds: from the shell environment or a local .env file
for k in ANTHROPIC_API_KEY OPENAI_API_KEY POLLINATIONS_API_KEY; do
  v=$(printenv "$k" || true)
  if [ -z "$v" ] && [ -f .env ]; then v=$(grep -E "^$k=" .env | tail -1 | cut -d= -f2-); fi
  if [ -n "$v" ]; then COOKIES="$COOKIES -e $k=$v"; echo "using $k"; fi
done
# shellcheck disable=SC2086
exec docker run --name karaoke-local --rm -p 127.0.0.1:8080:8080 $COOKIES \
  --tmpfs /work:size=3g,mode=1777 \
  -v karaoke-models:/models -v karaoke-local-data:/data \
  -v "$PWD/app:/srv/app:ro" \
  karaoke-bot:dev python -m app.local
