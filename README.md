# Wallex trading bot

A spot trading bot for Wallex with a private Telegram Mini App. It runs the **trend ensemble** strategy:
once a day, shortly after 00:00 UTC, it checks whether BTC and ETH are above their 10, 20, 40, 80 and 160-day
averages and sizes each position by trend strength and recent volatility. The rest stays in USDT.

Backtest results are in `reports/research.md` and `reports/backtest.md`. Past results do not guarantee future profit.

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
(cd webapp && npm ci && npm run build)
DEV_NO_AUTH=yes .venv/bin/python -m app.main   # paper mode, open http://127.0.0.1:8110
.venv/bin/python -m pytest -q
```

## Access

Each user signs in with their Telegram account and connects their own Wallex API key in the Mini App.
The key is checked with Wallex, encrypted with `ENCRYPTION_KEY`, and stored in `accounts.db` against that
Telegram ID. Every user gets a separate bot and separate records. One Wallex account can be linked to only
one Telegram user.

Other people can request access. The owner approves or removes them from the Telegram message or the
Account tab.

## Deploy

1. Install your SSH key on the server with `ssh-copy-id root@SERVER_IP`, then change the root password.
2. Run `deploy/deploy.sh root@SERVER_IP trade.example.com`. It copies the code to `/root/mk-projects/trading`,
   creates `.env` with a fresh `ENCRYPTION_KEY`, and starts the container.
3. In Cloudflare Zero Trust, go to Networks → Tunnels, create a Cloudflared tunnel, and copy its token.
   Add a public hostname for your domain with service `http://127.0.0.1:8110`.
4. Create a bot with @BotFather.
5. On the server, run `deploy/setup.sh` in the project folder and paste both tokens.
6. Open the link it prints to become the owner, then connect your API key and choose a budget.

The container listens only on `127.0.0.1:8110` and is limited to 400 MB of RAM. Logs: `docker compose logs -f`.
Users: `docker compose exec bot python -m app.admin users`.

## Go live

Create a Wallex API key with read and trade access only, locked to the server IP. Live trading appears in the
app when `.env` has `LIVE_TRADING_APPROVED=yes`. `LIVE_MAX_BUDGET_USDT` caps each user's budget, and
`MODE=live` preselects it. Run `docker compose up -d` after changing `.env`.

Before starting live trading, you can test real orders with the owner's connected key:

```bash
docker compose exec bot python -m app.check              # read-only
docker compose exec bot python -m app.check --roundtrip  # buys ~3 USDT of BTC, tests a stop, sells it back
```

With a small budget many target positions fall below the 1 USDT minimum order, so the bot may sit idle.

Each user has separate paper and live databases. Disconnecting a key or leaving live mode requires closing
live positions first. Keep the `bot-data` Docker volume and `ENCRYPTION_KEY`; if they are lost while
positions are open, the bot will no longer manage those coins.

## Safety behavior

- Only the assigned budget is traded. Other coins and manual orders are left alone.
- A 3% daily loss blocks new buys until the next UTC day.
- A 15% drop from peak equity sells the bot's positions and halts it.
- Each position gets an emergency stop 15% below the price at the last daily check. If Wallex rejects the stop
  order, the bot watches the level itself.
- Orders are recorded before they are sent and are never resent blindly.
- If Wallex balances or orders disagree with the bot's records, the bot halts and stops trading until you fix
  the cause and resume.

## Research

```bash
.venv/bin/python -m app.data                 # download or update candles in data/
.venv/bin/python -m app.backtest             # first round: reports/backtest.md
.venv/bin/python -m app.backtest.research    # second round: reports/research.md
```

A new live account refuses to start if the trend ensemble no longer passes in `reports/research.json`.
