#!/usr/bin/env bash
# Runs on the server as root. Asks for the Cloudflare tunnel token and the Telegram bot token,
# starts both, and prints the link that makes you the owner. Press Enter to skip a step.
set -euo pipefail
cd "$(dirname "$0")/.."
TOKEN_FILE=/etc/cloudflared/trade-token
URL=$(sed -n 's/^WEBAPP_URL=//p' .env)

read -rsp "Cloudflare tunnel token (or the whole install command; Enter to skip): " input; echo
if [[ -n $input ]]; then
  token=$(grep -oE 'eyJ[A-Za-z0-9_+/=-]+' <<<"$input" | head -1 || true)
  [[ -n $token ]] || { echo "That doesn't contain a tunnel token (it starts with eyJ)." >&2; exit 1; }
  install -d -m 700 /etc/cloudflared
  (umask 077; printf '%s' "$token" > "$TOKEN_FILE")
  install -m 644 deploy/cloudflared-trade.service /etc/systemd/system/cloudflared-trade.service
  systemctl daemon-reload
  systemctl enable cloudflared-trade >/dev/null 2>&1
  if systemctl restart cloudflared-trade; then echo "Tunnel connected."
  else echo "Tunnel failed to start. See: journalctl -u cloudflared-trade -n 20" >&2; fi
fi

read -rsp "Telegram bot token from @BotFather (Enter to skip): " bot; echo
bot=${bot//[[:space:]]/}
if [[ -n $bot ]]; then
  [[ $bot =~ ^[0-9]+:[A-Za-z0-9_-]+$ ]] || { echo "That doesn't look like a bot token." >&2; exit 1; }
  # The URL goes through stdin so the token stays out of the process list.
  name=$(printf 'url = "https://api.telegram.org/bot%s/getMe"\n' "$bot" | curl -fs -m 15 -K - |
    python3 -c 'import sys,json; print(json.load(sys.stdin)["result"]["username"])') ||
    { echo "Telegram rejected that token." >&2; exit 1; }
  sed -i "s|^TELEGRAM_BOT_TOKEN=.*|TELEGRAM_BOT_TOKEN=$bot|" .env
  docker compose up -d
  echo "Connected to @$name."
fi

for _ in $(seq 20); do curl -fs http://127.0.0.1:8110/healthz >/dev/null && break; sleep 2; done

if [[ -n $URL ]]; then
  if curl -fs -m 15 "$URL/healthz" >/dev/null; then echo "$URL is reachable."
  else echo "$URL is not reachable yet. Add a public hostname for it in the tunnel, pointing to http://127.0.0.1:8110"; fi
fi
docker compose exec -T bot python -m app.admin setup-code || true
