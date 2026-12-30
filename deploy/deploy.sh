#!/usr/bin/env bash
# Usage: deploy/deploy.sh root@SERVER_IP [trade.example.com]
# Copies the code to the server and (re)starts the container. Existing values in the server's .env are kept.
set -euo pipefail

TARGET=${1:?usage: deploy/deploy.sh user@host [domain]}
DOMAIN=${2:-}
DIR=${DEPLOY_DIR:-/root/mk-projects/trading}
cd "$(dirname "$0")/.."

if [[ -n $DOMAIN && ! $DOMAIN =~ ^[a-zA-Z0-9.-]+$ ]]; then
  echo "Invalid domain: $DOMAIN" >&2; exit 1
fi

tar --exclude=.env --exclude=.venv --exclude=.git --exclude=./data --exclude=node_modules \
    --exclude=webapp/dist --exclude=__pycache__ --exclude=.pytest_cache -czf - . |
  ssh "$TARGET" "mkdir -p '$DIR' && tar -xzf - --no-same-owner -C '$DIR'"

ssh "$TARGET" "bash '$DIR/deploy/start.sh' '$DOMAIN'"
