# Second round of strategy research

Test period: 2023-06-09 to 2026-12-30, with the same costs and checks as the first round.

Settings were fixed in advance from common practice and were not tuned. Positions are sized for about 10% yearly volatility and rebalanced daily. Trades here count each sale, including partial ones.

| Strategy | Return | Per year | Sharpe | Max drawdown | Avg invested | Trades | 2x costs | Nearby settings | Qualified |
|---|---|---|---|---|---|---|---|---|---|
| Trend ensemble | +29.5% | +7.5% | 0.82 | 11.8% | 16% | 304 | +18.0% | +27.2% | yes |
| Diversified trend | +27.0% | +6.9% | 0.65 | 16.0% | 21% | 580 | +7.1% | +25.4% | yes |
| Breakout ensemble | +16.6% | +4.4% | 0.61 | 11.1% | 12% | 172 | +11.6% | +18.5% | yes |
| BTC/ETH relative strength | +13.4% | +3.6% | 0.43 | 15.3% | 13% | 38 | +8.2% | +17.9% | no |
| Volatility-managed BTC | +10.1% | +2.7% | 0.35 | 12.6% | 15% | 32 | +5.6% | +18.8% | no |
| Capitulation rebound | -10.1% | -3.0% | -0.43 | 20.1% | 3% | 34 | -12.8% | -10.4% | no |
| Buy and hold BTC | +80.3% | +18.0% | 0.59 | 66.4% | 100% | 1 | | | benchmark |

## Return (Sharpe) by period

| Strategy | 2022-06-09 to 2023-06-09 | 2023-06-09 to 2025-03-20 | 2025-03-20 to 2026-12-30 |
|---|---|---|---|
| Trend ensemble | +0.8% (0.13) | +22.3% (1.17) | +5.8% (0.41) |
| Diversified trend | -4.0% (-0.31) | +29.2% (1.24) | -2.0% (-0.06) |
| Breakout ensemble | +1.6% (0.26) | +18.8% (1.19) | -1.9% (-0.14) |
| BTC/ETH relative strength | -4.3% (-0.40) | +10.3% (0.64) | +2.7% (0.21) |
| Volatility-managed BTC | +6.5% (0.83) | +15.1% (0.83) | -4.4% (-0.31) |
| Capitulation rebound | -2.2% (-0.49) | +4.4% (0.42) | -13.9% (-1.22) |
| Buy and hold BTC | -12.8% (0.06) | +225.9% (1.62) | -45.0% (-0.54) |

## Return (Sharpe) by year

| Strategy | from 2023-06 | from 2024-06 | from 2025-06 | from 2026-06 |
|---|---|---|---|---|
| Trend ensemble | +27.0% (2.12) | -0.9% (-0.08) | -1.0% (-0.08) | +3.6% (0.68) |
| Diversified trend | +29.2% (2.04) | +0.8% (0.13) | -1.4% (-0.08) | -1.6% (-0.21) |
| Breakout ensemble | +17.7% (1.71) | +2.6% (0.46) | -3.8% (-0.54) | +0.2% (0.09) |
| BTC/ETH relative strength | +6.1% (0.65) | +5.4% (0.70) | -3.7% (-0.36) | +4.7% (0.91) |
| Volatility-managed BTC | +20.4% (1.72) | -2.4% (-0.25) | -4.4% (-0.56) | -1.0% (-0.19) |
| Capitulation rebound | +1.6% (0.52) | +3.5% (0.48) | -10.5% (-1.41) | -4.6% (-1.47) |
| Buy and hold BTC | +159.8% (2.28) | +51.6% (1.10) | -40.2% (-1.01) | -24.6% (-0.82) |

## Robustness

| Strategy | Sharpe if trades are a day late | Chance of beating buy and hold Sharpe | Peak invested |
|---|---|---|---|
| Trend ensemble | 0.86 | 65% | 46% |
| Diversified trend | 0.72 | 52% | 75% |
| Breakout ensemble | 0.54 | 48% | 46% |
| BTC/ETH relative strength | 0.60 | 37% | 58% |
| Volatility-managed BTC | 0.32 | 28% | 58% |
| Capitulation rebound | -0.51 | 3% | 47% |

The chance comes from resampling 30-day blocks of the test period.

## Independent check on 2018-2022 (Binance daily data, Wallex costs)

| Strategy | 2018-03 to 2022-06 | 2018-03 to 2019-03 | 2019-03 to 2020-02 | 2020-02 to 2021-02 | 2021-02 to 2022-02 | 2022-02 to 2022-06 |
|---|---|---|---|---|---|---|
| Trend ensemble | +82.7% (1.47) | -5.0% (-0.88) | +28.2% (2.16) | +48.2% (3.19) | +5.4% (0.62) | -3.8% (-2.85) |
| Breakout ensemble | +79.0% (1.63) | -2.3% (-0.65) | +24.4% (2.06) | +41.4% (3.14) | +5.0% (0.70) | -0.8% (-1.02) |
| BTC/ETH relative strength | +53.8% (1.10) | -8.0% (-1.34) | +21.5% (1.93) | +35.9% (2.63) | +7.7% (0.83) | -6.3% (-3.18) |
| Volatility-managed BTC | +66.9% (1.38) | -1.7% (-1.11) | +21.7% (1.73) | +44.0% (3.07) | -3.9% (-0.49) | -1.0% (-3.17) |
| Capitulation rebound | -9.8% (-0.48) | -14.3% (-2.17) | +0.2% (0.07) | +0.9% (0.33) | +3.5% (0.84) | +0.4% (0.26) |
| Buy and hold BTC | +206.3% (0.73) | -63.3% (-1.15) | +126.6% (1.53) | +427.5% (2.45) | -18.7% (0.09) | -16.1% (-0.64) |

## Details

- **Trend ensemble**: Scale BTC and ETH exposure by how many of five trend horizons (10 to 160 days) are up. Failed checks: none.
- **Diversified trend**: Hold up to three liquid coins with the strongest risk-adjusted trend, reselected weekly. Failed checks: none.
- **Breakout ensemble**: Combine six breakout horizons on BTC and ETH, each with its own trailing exit. Failed checks: none.
- **BTC/ETH relative strength**: Each week hold whichever of BTC or ETH rose more over 60 days, or USDT if both fell. Failed checks: Better Sharpe than buy and hold.
- **Volatility-managed BTC**: Hold BTC above its 150-day average, with less exposure when volatility is high. Failed checks: Better Sharpe than buy and hold.
- **Capitulation rebound**: Buy BTC or ETH after an unusually sharp five-day drop and hold for ten days. Failed checks: Profitable after costs, Max drawdown under 20%, Better Sharpe than buy and hold, Profitable with doubled costs, Stable with nearby settings.

## Caveats

- This is a second look at the same history, so a pass here is weaker evidence than a first-round pass.
- These strategies exit at the daily rebalance and have no intraday stop-loss.
- Markets were chosen from today's liquid list.
