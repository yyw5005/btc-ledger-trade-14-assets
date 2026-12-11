# BTC Ledger Trading Bot Strategy

## Overview
Selective trend-following with drawdown control — few, high-conviction trades. Each round trip costs 0.6% in fees (0.3% per side), and every trade is at least 20% of holdings, so we trade infrequently and only with strong signals.

## Portfolio Tracking
The bot maintains exact internal state:
- BTC balance (pBTC, integer)
- Per-asset position quantities (Fraction for precision)
- Pending orders (buys with reserved spend, sells)
- Simulates fills at next candle's open when timestamp gap is exactly 15 minutes

## Indicators (per asset)
- **EMA8** (2h): α = 2/9
- **EMA32** (8h): α = 2/33
- **Momentum (16)**: close / close[-16] − 1
- **Realized volatility (32)**: stdev of last 32 log returns

All EMAs initialized on first close; momentum requires ≥17 candles; volatility requires ≥33 candles.

## Entry Rules (Normal)
Only when:
- Not already holding the asset
- ≥40 candles seen for this asset
- Cooldown expired (8 candles after exit)
- Asset candle count < 268 (no new entries in last ~5 hours)
- Total filled trades < 24

Signal requires **ALL** of:
1. EMA8 > EMA32 (uptrend)
2. Momentum > 1.2%
3. Close > EMA32
4. **Volatility filter**: 32-period realized volatility ≤ 3 × entry threshold (3.6%)

The volatility filter is a robustness guard: when 8-hour realized volatility exceeds 3× the 4-hour momentum entry hurdle, the signal is considered too noisy and the entry is skipped. This prevents trading in choppy regimes where a 1.2% momentum signal is likely noise.

Buy % scaled by momentum strength: 20% at 1.2% momentum, up to 40% at ~3.6% momentum (linear).

Exposure caps applied after scaling:
- Single asset position ≤ 45% of equity
- Total exposure across assets ≤ 85% of equity
- If caps reduce buy % below 20%, hold instead
- Never spend more BTC than available balance (minus pending buys)

## Exit Rules (when holding)
Sell 100% (whole position) on **ANY** of:
1. **Trend break**: EMA8 < EMA32
2. **Trailing stop**: Close falls ≥ 2.5% below highest close since entry
3. **Hard stop**: Close ≥ 3% below average entry price

After exit: 8-candle cooldown before re-entry.

## Risk Brakes
- Maximum 24 filled trades total
- No new entries after an asset's 268th candle (leaves ~5 hours to exit cleanly)

## Eligibility Guarantee (Fallback)
If by any asset's 200th candle the bot has made **zero trades overall**:
- From candle 200 onward, on each asset's line: check all assets with ≥40 candles
- If any have EMA8 > EMA32, buy 20% of the one with strongest momentum
- If none qualify by candle 240 (all assets), buy 20% of strongest-momentum asset regardless

This ensures at least one trade (required by competition rules).

## Parameters
| Parameter | Value | Description |
|-----------|-------|-------------|
| EMA_FAST_PERIOD | 8 | Fast EMA period (2h) |
| EMA_SLOW_PERIOD | 32 | Slow EMA period (8h) |
| MOMENTUM_PERIOD | 16 | Momentum lookback (4h) |
| MIN_CANDLES_FOR_INDICATORS | 40 | Minimum candles before trading |
| ENTRY_MOMENTUM_THRESHOLD | 1.2% | Minimum momentum for entry |
| VOL_FILTER_MULT | 3 | Volatility filter multiplier (vol ≤ 3× threshold) |
| TRAILING_STOP_PCT | 2.5% | Trailing stop distance |
| HARD_STOP_PCT | 3.0% | Hard stop distance |
| MAX_ASSET_EXPOSURE_PCT | 45% | Max single-asset exposure |
| MAX_TOTAL_EXPOSURE_PCT | 85% | Max total exposure |
| MIN_BUY_PCT | 20% | Minimum buy size |
| MAX_BUY_PCT | 40% | Maximum buy size (normal) |
| COOLDOWN_CANDLES | 8 | Cooldown after exit |
| MAX_FILLED_TRADES | 24 | Hard cap on total trades |
| NO_ENTRY_AFTER_CANDLE | 268 | Stop new entries at candle 268 |
| ELIGIBILITY_START_CANDLE | 200 | Eligibility mode trigger |
| ELIGIBILITY_FORCE_CANDLE | 240 | Force buy if no qualifying signal |
| ELIGIBILITY_BUY_PCT | 20% | Eligibility buy size |

## Practice Window Backtest Result
| Metric | Value |
|--------|-------|
| Final BTC | 1.045239425075 |
| Worst Drawdown | 1.6548% |
| Score | 1,027,943,117,294.34 |
| Filled Trades | 16 |
| Hold Reference Score | 1,000,000,000,000.00 |
| Outperformance | +2.79% |

The bot outperforms the hold-forever baseline while keeping drawdown low. The 16 trades are well within the 24-trade limit.

*Note: The volatility filter (VOL_FILTER_MULT=3) did not trigger in the practice window — all entry signals occurred in regimes where 8-hour realized volatility was below 3.6%. The filter is a defensive guard for out-of-sample robustness.*