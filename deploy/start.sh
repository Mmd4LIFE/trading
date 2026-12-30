#!/usr/bin/env bash
# Runs on the server: fills in missing settings and (re)starts the container.
set -euo pipefail
cd "$(dirname "$0")/.."
DOMAIN=${1:-}

umask 077
[[ -f .env ]] || cp .env.example .env
chmod 600 .env

fill() {  # set KEY only when it is missing or empty
  if ! grep -q "^$1=" .env; then echo "$1=$2" >> .env
  elif grep -q "^$1=$" .env; then sed -i "s|^$1=$|$1=$2|" .env; fi
}
fill ENCRYPTION_KEY "$(head -c 32 /dev/urandom | base64 | tr '+/' '-_')"
[[ -n $DOMAIN ]] && fill WEBAPP_URL "https://$DOMAIN"

umask 022
docker compose up -d --build

for _ in $(seq 20); do
  if curl -fs http://127.0.0.1:8110/healthz >/dev/null; then echo "Bot is up"; exit 0; fi
  sleep 2
done
docker compose logs --tail 40
exit 1
