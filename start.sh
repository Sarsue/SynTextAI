#!/bin/sh
# Start Syntext and print the link to finish setup.
#
#   ./start.sh            start (pulls the image the first time)
#   ./start.sh --build    build the image from this checkout instead
#
# Needs Docker with the Compose plugin. Everything else has a default; see
# docker-compose.selfhost.yml. A .env next to this file overrides any of it.
set -e
cd "$(dirname "$0")"
COMPOSE="docker compose -f docker-compose.selfhost.yml"
PORT="${APP_PORT:-3000}"

if ! docker compose version >/dev/null 2>&1; then
  echo "Syntext needs Docker with the Compose plugin: https://docs.docker.com/get-docker/" >&2
  exit 1
fi

# Compose reads .env for overrides; an empty one means "all defaults".
[ -f .env ] || : > .env

if [ "$1" != "--build" ]; then
  # The newest published image, so running this again also updates Syntext.
  if ! $COMPOSE pull -q migrate app worker 2>/dev/null; then
    echo "Could not download the Syntext image. To build it here instead: ./start.sh --build" >&2
    exit 1
  fi
fi

echo "Starting Syntext. The first start downloads Syntext (a few GB) and takes a few minutes."
$COMPOSE up -d "$@"

printf "Waiting for Syntext to answer"
i=0
until curl -fs "http://localhost:$PORT/health" >/dev/null 2>&1; do
  i=$((i + 1))
  if [ "$i" -gt 120 ]; then
    echo
    echo "Syntext did not answer after 10 minutes. See what happened with:" >&2
    echo "  $COMPOSE logs app" >&2
    exit 1
  fi
  printf "."
  sleep 5
done
echo

LINK=$($COMPOSE exec -T app python -m api.core.install 2>/dev/null | tail -1)
# The app builds the link from APP_URL; on another port without APP_URL set,
# point it at the port this script started.
[ "$PORT" != "3000" ] && LINK=$(echo "$LINK" | sed "s#//localhost:3000/#//localhost:$PORT/#")
if [ -n "$LINK" ]; then
  echo
  echo "Syntext is running. Open this link to finish setup:"
  echo
  echo "  $LINK"
  echo
  echo "Only someone with this link can set Syntext up, so keep it to yourself."
else
  echo
  echo "Syntext is running at http://localhost:$PORT"
fi
