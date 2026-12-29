#!/usr/bin/env bash
# Устанавливает Docker Compose v2 как CLI-плагин (команда «docker compose»).
# Нужно, если: «docker: unknown command: docker compose» и apt не находит docker-compose-plugin
# (типично при пакете docker.io из Ubuntu без репозитория Docker Inc).

set -euo pipefail

VERSION="${DOCKER_COMPOSE_VERSION:-v2.31.0}"
ARCH=$(uname -m)
case "$ARCH" in
  x86_64)  BIN="docker-compose-linux-x86_64" ;;
  aarch64) BIN="docker-compose-linux-aarch64" ;;
  armv7l)  BIN="docker-compose-linux-armv7" ;;
  *)
    echo "Неподдерживаемая архитектура: $ARCH" >&2
    exit 1
    ;;
esac

URL="https://github.com/docker/compose/releases/download/${VERSION}/${BIN}"
DEST="${1:-$HOME/.docker/cli-plugins}"

mkdir -p "$DEST"
echo "Скачиваю $URL"
curl -fsSL "$URL" -o "$DEST/docker-compose"
chmod +x "$DEST/docker-compose"

echo "Установлено: $DEST/docker-compose"
echo "Проверка:"
docker compose version
