#!/usr/bin/env python3
"""
Backtest harness for BTC Ledger trading bot.
Reads practice data, converts to BTC-quoted pBTC, runs bot subprocess, simulates exchange.
"""

import sys
import json
import gzip
import subprocess
import math
from fractions import Fraction
from pathlib import Path

# Constants
INITIAL_BTC = 10**12  # 1 BTC in pBTC
FEE_NUM = 9970
FEE_DEN = 10000
ASSETS = ['ETH', 'SOL', 'RAY']
STEP_MS = 900_000  # 15 minutes
SCALE = 10**12  # pBTC scale


def load_candles(path: Path) -> list[dict]:
    """Load candles from ndjson.gz file."""
    candles = []
    with gzip.open(path, 'rt') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            data = json.loads(line)
            candles.append({
                't': int(data['t']),
                'o': int(data['o']),
                'h': int(data['h']),
                'l': int(data['l']),
                'c': int(data['c']),
            })
    return candles


def convert_to_btc_quoted(btc_candles: list[dict], asset_candles: list[dict]) -> list[dict]:
    """Convert asset USD candles to BTC-quoted pBTC candles."""
    # Build BTC price lookup by timestamp
    btc_by_time = {c['t']: c for c in btc_candles}

    converted = []
    for ac in asset_candles:
        t = ac['t']
        btc = btc_by_time.get(t)
        if btc is None:
            # Should not happen - all assets have same timestamps
            continue

        # Convert prices: pBTC = (asset_pUSD * SCALE) // btc_pUSD
        # open = asset_open / btc_open
        # close = asset_close / btc_close
        # high = asset_high / btc_low (widen)
        # low = asset_low / btc_high (widen)
        open_pbtc = (ac['o'] * SCALE) // btc['o']
        close_pbtc = (ac['c'] * SCALE) // btc['c']
        high_pbtc = (ac['h'] * SCALE) // btc['l']
        low_pbtc = (ac['l'] * SCALE) // btc['h']

        # Widen high/low to include open/close
        high_pbtc = max(high_pbtc, open_pbtc, close_pbtc)
        low_pbtc = min(low_pbtc, open_pbtc, close_pbtc)

        converted.append({
            't': t,
            'o': open_pbtc,
            'h': high_pbtc,
            'l': low_pbtc,
            'c': close_pbtc,
        })

    return converted


def simulate_exchange(bot_process, candle_lines: list[dict]) -> dict:
    """
    Simulate the exchange: feed candles to bot, process bot responses,
    execute fills at next open, track equity curve.
    Returns dict with final_btc, worst_drawdown, score, filled_trades, equity_curve.
    """
    # Portfolio state (exchange perspective)
    btc_balance = INITIAL_BTC
    positions = {a: Fraction(0, 1) for a in ASSETS}
    pending_orders = []  # list of dicts from bot decisions

    # For fill simulation: track last candle per asset
    last_candle = {a: None for a in ASSETS}

    # Equity curve tracking
    equity_curve = [INITIAL_BTC]
    filled_trades = 0

    # Bot communication
    bot_stdin = bot_process.stdin
    bot_stdout = bot_process.stdout

    # Process each candle line in order
    for i, candle in enumerate(candle_lines):
        asset = candle['asset']
        t = candle['t']
        open_price = candle['o']
        high_price = candle['h']
        low_price = candle['l']
        close_price = candle['c']

        # 1. Check for pending order fill for this asset
        # Fill at THIS candle's open if last candle was exactly 15 min ago
        last = last_candle[asset]
        if last is not None and t - last['t'] == STEP_MS:
            # Find pending order for this asset from previous step
            for j, order in enumerate(pending_orders):
                if order['asset'] == asset:
                    # Execute fill
                    if order['action'] == 'buy':
                        spend = order['spend']
                        net_spend = (spend * FEE_NUM) // FEE_DEN
                        qty = Fraction(net_spend, open_price)
                        btc_balance -= spend
                        positions[asset] += qty
                    elif order['action'] == 'sell':
                        qty = positions[asset]
                        if qty > 0:
                            sell_value = qty * open_price
                            proceeds = (int(sell_value) * FEE_NUM) // FEE_DEN
                            btc_balance += proceeds
                            positions[asset] = Fraction(0, 1)
                    filled_trades += 1
                    pending_orders.pop(j)
                    break

        # 2. Send candle to bot (use keys expected by bot: open, high, low, close)
        bot_input = json.dumps({
            'asset': asset,
            't': t,
            'open': str(open_price),
            'high': str(high_price),
            'low': str(low_price),
            'close': str(close_price),
            'volume': '0'
        }) + '\n'

        try:
            bot_stdin.write(bot_input)
            bot_stdin.flush()
        except (BrokenPipeError, OSError):
            # Bot died
            break

        # 3. Read bot response
        try:
            response_line = bot_stdout.readline()
            if not response_line:
                # Bot closed stdout
                response = {'action': 'hold'}
            else:
                response = json.loads(response_line.strip())
        except (json.JSONDecodeError, ValueError):
            response = {'action': 'hold'}

        # 4. Process bot decision - record as pending order
        action = response.get('action', 'hold')
        pct = response.get('pct', 0)

        # Compute current equity for spend calculation
        equity = btc_balance
        for a in ASSETS:
            if positions[a] != 0 and last_candle[a] is not None:
                equity += int(positions[a] * last_candle[a]['c'])

        if action == 'buy' and 20 <= pct <= 100:
            spend = (equity * pct) // 100
            # Check if spend exceeds balance minus pending buys
            pending_buy_spend = sum(o['spend'] for o in pending_orders if o['action'] == 'buy')
            if spend <= btc_balance - pending_buy_spend:
                pending_orders.append({
                    'asset': asset,
                    'action': 'buy',
                    'pct': pct,
                    'spend': spend,
                })
        elif action == 'sell' and 20 <= pct <= 100:
            # Sell pct of equity worth, or whole position if more
            sell_value = (equity * pct) // 100
            position_value = 0
            if positions[asset] != 0 and last_candle[asset] is not None:
                position_value = int(positions[asset] * last_candle[asset]['c'])
            if position_value > 0 and position_value < sell_value:
                sell_value = position_value
            if sell_value > 0:
                pending_orders.append({
                    'asset': asset,
                    'action': 'sell',
                    'pct': pct,
                    'spend': 0,
                    'sell_value': sell_value,
                })

        # 5. Update last candle for this asset
        last_candle[asset] = candle

        # 6. Compute equity after this step (using latest closes)
        equity = btc_balance
        for a in ASSETS:
            if positions[a] != 0 and last_candle[a] is not None:
                equity += int(positions[a] * last_candle[a]['c'])
        equity_curve.append(equity)

    # End of data - liquidate all positions at latest close with fee
    for asset in ASSETS:
        if positions[asset] != 0 and last_candle[asset] is not None:
            close_price = last_candle[asset]['c']
            qty = positions[asset]
            sell_value = qty * close_price
            proceeds = (int(sell_value) * FEE_NUM) // FEE_DEN
            btc_balance += proceeds
            positions[asset] = Fraction(0, 1)
            filled_trades += 1

    # Final equity
    final_btc = btc_balance

    # Compute worst drawdown
    peak = equity_curve[0]
    worst_dd = 0.0
    for eq in equity_curve:
        if eq > peak:
            peak = eq
        dd = (peak - eq) / peak if peak > 0 else 0
        if dd > worst_dd:
            worst_dd = dd

    score = final_btc * (1 - worst_dd)

    return {
        'final_btc': final_btc,
        'worst_drawdown': worst_dd,
        'score': score,
        'filled_trades': filled_trades,
        'equity_curve': equity_curve,
    }


def run_backtest(bot_path: str, data_dir: Path) -> dict:
    """Run full backtest."""
    # Load raw USD candles
    print("Loading practice data...", file=sys.stderr)
    btc_candles = load_candles(data_dir / 'BTC.ndjson.gz')
    eth_candles = load_candles(data_dir / 'ETH.ndjson.gz')
    sol_candles = load_candles(data_dir / 'SOL.ndjson.gz')
    ray_candles = load_candles(data_dir / 'RAY.ndjson.gz')

    print(f"Loaded {len(btc_candles)} BTC, {len(eth_candles)} ETH, {len(sol_candles)} SOL, {len(ray_candles)} RAY candles", file=sys.stderr)

    # Convert to BTC-quoted
    eth_btc = convert_to_btc_quoted(btc_candles, eth_candles)
    sol_btc = convert_to_btc_quoted(btc_candles, sol_candles)
    ray_btc = convert_to_btc_quoted(btc_candles, ray_candles)

    # Build candle lines in step order: ETH, SOL, RAY per step
    candle_lines = []
    for i in range(len(btc_candles)):  # 288 steps
        for asset, candles in [('ETH', eth_btc), ('SOL', sol_btc), ('RAY', ray_btc)]:
            if i < len(candles):
                c = candles[i].copy()
                c['asset'] = asset
                candle_lines.append(c)

    print(f"Total candle lines: {len(candle_lines)}", file=sys.stderr)

    # Start bot subprocess
    bot_process = subprocess.Popen(
        [sys.executable, bot_path],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,  # Line buffered
    )

    try:
        result = simulate_exchange(bot_process, candle_lines)
    finally:
        bot_process.stdin.close()
        bot_process.wait(timeout=10)
        stderr = bot_process.stderr.read()
        if stderr:
            print(f"Bot stderr: {stderr}", file=sys.stderr)

    return result


def run_hold_backtest(data_dir: Path) -> dict:
    """Run hold-forever reference: buy and hold 1 BTC (no trades)."""
    # Load to get final BTC price
    btc_candles = load_candles(data_dir / 'BTC.ndjson.gz')
    # Hold means final BTC = initial BTC = 1.0, drawdown = 0, score = 1.0
    return {
        'final_btc': INITIAL_BTC,
        'worst_drawdown': 0.0,
        'score': INITIAL_BTC,
        'filled_trades': 0,
        'equity_curve': [INITIAL_BTC] * (288 * 3 + 1),
    }


def format_btc(pbtc: int) -> str:
    """Format pBTC as BTC with 12 decimals."""
    return f"{pbtc / SCALE:.12f}"


def main():
    data_dir = Path('/home/hatch/workspace/makefun/kits/btc-ledger/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4-kit/dataset/candles')
    bot_path = Path(__file__).parent / 'main.py'

    if not data_dir.exists():
        print(f"Data directory not found: {data_dir}", file=sys.stderr)
        sys.exit(1)

    if not bot_path.exists():
        print(f"Bot not found: {bot_path}", file=sys.stderr)
        sys.exit(1)

    print("=" * 60)
    print("BTC Ledger Backtest")
    print("=" * 60)

    # Run bot backtest
    print("\nRunning strategy bot...", file=sys.stderr)
    result = run_backtest(str(bot_path), data_dir)

    print(f"\nStrategy Bot Results:")
    print(f"  Final BTC:      {format_btc(result['final_btc'])} ({result['final_btc']} pBTC)")
    print(f"  Worst Drawdown: {result['worst_drawdown']:.6f} ({result['worst_drawdown']*100:.2f}%)")
    print(f"  Score:          {result['score']:.6f}")
    print(f"  Filled Trades:  {result['filled_trades']}")

    # Run hold reference
    print("\nRunning hold-forever reference...", file=sys.stderr)
    hold_result = run_hold_backtest(data_dir)

    print(f"\nHold-Forever Reference:")
    print(f"  Final BTC:      {format_btc(hold_result['final_btc'])}")
    print(f"  Worst Drawdown: {hold_result['worst_drawdown']:.6f}")
    print(f"  Score:          {hold_result['score']:.6f}")
    print(f"  Filled Trades:  {hold_result['filled_trades']}")

    # Summary
    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    print(f"Bot Score:     {result['score']:.6f}")
    print(f"Hold Score:    {hold_result['score']:.6f}")
    print(f"Outperformance: {result['score'] - hold_result['score']:.6f}")
    print(f"Trades:        {result['filled_trades']}")


if __name__ == '__main__':
    main()