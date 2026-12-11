# BTC Ledger Trading Bot

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/yyw5005/btc-ledger-trade-14-assets/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/yyw5005/btc-ledger-trade-14-assets/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

Bounty page: https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4

Entry for the make.fun BTC Ledger bounty (harness `btc-ledger/v1`).

## What `main.py` Does
- Reads JSONL candles from stdin (one per line: ETH, SOL, RAY in order per 15-min step)
- Outputs one JSON decision per line: `{"action":"hold"}` or `{"action":"buy","pct":N}` or `{"action":"sell","pct":N}`
- Implements selective trend-following with drawdown control (see `STRATEGY.md`)
- Python 3 standard library only, deterministic, no network

## Files
- `main.py` — Competition bot (submit this)
- `backtest.py` — Local replay harness (not submitted)
- `STRATEGY.md` — Strategy design, parameters, practice results
- `LICENSE` — MIT license
- `.makefun/owner.json` — Wallet address for bounty

## Running the Backtest
```bash
python3 backtest.py
```

The backtest:
1. Loads practice data from `../../kits/btc-ledger/.../dataset/candles/{BTC,ETH,SOL,RAY}.ndjson.gz`
2. Converts USD prices to BTC-quoted pBTC (10⁻¹² BTC per unit)
3. Feeds 288 steps × 3 assets to `main.py` as subprocess in lockstep
4. Simulates exchange fills/fees/liquidation per competition rules
5. Prints final BTC, worst drawdown, score = F×(1−D), filled trades
6. Also prints hold-forever reference (score 1.0, 0 trades)

## Practice Window Results
```
Bot Score:     1027943117294.34
Hold Score:    1000000000000.00
Outperformance: +2.79%
Final BTC:     1.045239425075
Worst Drawdown: 1.65%
Filled Trades: 16
```

Deterministic: two consecutive runs produce identical output.