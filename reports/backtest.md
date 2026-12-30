# Strategy comparison

Out-of-sample period: 2023-06-09 to 2026-12-30. Settings are retuned every 180 days using only earlier data (at least 365 days).

Markets: BTCUSDT, ETHUSDT, XRPUSDT, PEPEUSDT, SOLUSDT, BNBUSDT, TRXUSDT, ARBUSDT.

Costs: maker 0.10%, taker 0.13%, half the spread plus 0.05% slippage per side, and 0.20% extra on stops.

Risk per trade: 1% of equity, at most 3 positions.

| Strategy | Return | Sharpe | Max drawdown | Trades | Win rate | 2x costs | Nearby settings | Qualified |
|---|---|---|---|---|---|---|---|---|
| Grid trading | +2.8% | 0.62 | 1.3% | 232 | 62% | +0.9% | -5.2% | no |
| Momentum rotation | +10.8% | 0.49 | 13.1% | 98 | 35% | +6.2% | +7.9% | no |
| Trend following (moving averages) | +5.5% | 0.36 | 6.2% | 31 | 32% | +3.9% | +5.4% | no |
| Trend following (breakout) | +1.8% | 0.13 | 7.7% | 41 | 37% | -1.5% | +6.0% | no |
| Mean reversion | -8.7% | -0.90 | 10.3% | 82 | 52% | -7.6% | -13.7% | no |
| Buy and hold BTC | +83.2% | 0.60 | 66.4% | 1 | 100% | | | benchmark |
| Weekly fixed BTC buying | -19.9% | -0.06 | 61.8% | 1 | 0% | | | benchmark |
| Hold USDT | +0.0% | 0.00 | 0.0% | 0 | 0% | | | benchmark |

## Details

### Grid trading (`grid`)

Place staggered limit buys and sells inside a range; close everything on a breakout.

- Markets: BTCUSDT, ETHUSDT
- Failed checks: Stable with nearby settings
- Settings for live use: `{"width": 0.12, "levels": 4, "regime": 50}`
- Windows: 2023-06-09 +0.5%, 2023-12-06 +1.1%, 2024-06-03 -0.0%, 2024-11-30 -0.0%, 2025-05-29 +1.4%, 2025-11-25 -0.2%, 2026-05-24 -0.0%

### Momentum rotation (`momentum`)

Each week, hold the strongest coins if they and BTC are in an uptrend.

- Markets: ARBUSDT, BNBUSDT, BTCUSDT, ETHUSDT, PEPEUSDT, SOLUSDT, TRXUSDT, XRPUSDT
- Failed checks: Better Sharpe than buy and hold
- Settings for live use: `{"lookback": 30, "top": 1, "atr_mult": 3.0, "regime": 50}`
- Windows: 2023-06-09 +8.7%, 2023-12-06 +6.7%, 2024-06-03 -3.9%, 2024-11-30 +1.5%, 2025-05-29 -0.2%, 2025-11-25 -1.2%, 2026-05-24 -0.7%

### Trend following (moving averages) (`trend_ma`)

Hold BTC or ETH while the fast average is above the slow one; otherwise stay in USDT.

- Markets: BTCUSDT, ETHUSDT
- Failed checks: Better Sharpe than buy and hold
- Settings for live use: `{"tf": 24, "fast": 10, "slow": 50, "atr_mult": 5.0}`
- Windows: 2023-06-09 +5.1%, 2023-12-06 +2.0%, 2024-06-03 +0.5%, 2024-11-30 -0.6%, 2025-05-29 +0.1%, 2025-11-25 -0.7%, 2026-05-24 -0.8%

### Trend following (breakout) (`trend_breakout`)

Buy BTC or ETH on a break above a recent high and exit below a recent low.

- Markets: BTCUSDT, ETHUSDT
- Failed checks: Better Sharpe than buy and hold, Profitable with doubled costs
- Settings for live use: `{"tf": 24, "entry": 40, "exit": 20, "atr_mult": 5.0}`
- Windows: 2023-06-09 +6.0%, 2023-12-06 -2.5%, 2024-06-03 +0.3%, 2024-11-30 +0.4%, 2025-05-29 -1.6%, 2025-11-25 -1.0%, 2026-05-24 +0.4%

### Mean reversion (`mean_reversion`)

Buy sharp dips while the longer trend is up and sell on the rebound.

- Markets: ARBUSDT, BNBUSDT, BTCUSDT, ETHUSDT, PEPEUSDT, SOLUSDT, TRXUSDT, XRPUSDT
- Failed checks: Profitable after costs, Better Sharpe than buy and hold, Profitable with doubled costs, Stable with nearby settings
- Settings for live use: `{"tf": 24, "rsi_len": 4, "rsi_buy": 10, "atr_mult": 3.5}`
- Windows: 2023-06-09 -4.0%, 2023-12-06 -1.9%, 2024-06-03 -2.7%, 2024-11-30 -0.3%, 2025-05-29 -0.0%, 2025-11-25 -0.0%, 2026-05-24 -0.0%

## Caveats

- Markets were chosen from today's liquid list, which favors coins that survived.
- The 15% drawdown halt is not applied here, so the full path stays visible.
- Spreads are estimated from a short live sample.
