#!/usr/bin/env python3
"""
BTC Ledger Trading Bot - Selective Trend Following with Drawdown Control
Python 3 standard library only, deterministic, no network.
"""

import sys
import json
import math
from fractions import Fraction

# Constants
INITIAL_BTC = 10**12  # 1 BTC in pBTC (10^-12 BTC)
FEE_NUM = 9970
FEE_DEN = 10000
FEE_RATE = Fraction(FEE_NUM, FEE_DEN)  # 0.997

ASSETS = ['ETH', 'SOL', 'RAY']
STEP_MS = 900_000  # 15 minutes in milliseconds

# Strategy parameters
EMA_FAST_PERIOD = 8
EMA_SLOW_PERIOD = 32
MOMENTUM_PERIOD = 16
VOL_PERIOD = 32
MIN_CANDLES_FOR_INDICATORS = 40
COOLDOWN_CANDLES = 8
ENTRY_MOMENTUM_THRESHOLD = Fraction(12, 1000)  # 1.2%
# Volatility filter: refuse entry when 32-period realized vol > 3x entry threshold (3.6%)
VOL_FILTER_MULT = 3
TRAILING_STOP_PCT = Fraction(25, 1000)  # 2.5%
HARD_STOP_PCT = Fraction(30, 1000)  # 3.0%
MAX_ASSET_EXPOSURE_PCT = Fraction(45, 100)  # 45%
MAX_TOTAL_EXPOSURE_PCT = Fraction(85, 100)  # 85%
MIN_BUY_PCT = 20
MAX_BUY_PCT = 40
MAX_FILLED_TRADES = 24
NO_ENTRY_AFTER_CANDLE = 268
ELIGIBILITY_START_CANDLE = 200
ELIGIBILITY_FORCE_CANDLE = 240
ELIGIBILITY_BUY_PCT = 20

# EMA alphas
ALPHA_FAST = Fraction(2, EMA_FAST_PERIOD + 1)  # 2/9
ALPHA_SLOW = Fraction(2, EMA_SLOW_PERIOD + 1)  # 2/33


def parse_line(line: str):
    """Parse a JSON line, return dict or None if malformed."""
    try:
        data = json.loads(line.strip())
        # Validate required fields
        if not all(k in data for k in ('asset', 't', 'open', 'high', 'low', 'close')):
            return None
        # Convert price strings to integers
        for k in ('open', 'high', 'low', 'close'):
            data[k] = int(data[k])
        data['t'] = int(data['t'])
        return data
    except (json.JSONDecodeError, ValueError, KeyError):
        return None


def update_ema(ema: Fraction | None, close: int, alpha: Fraction) -> Fraction:
    """Update EMA with new close price."""
    if ema is None:
        return Fraction(close, 1)
    return alpha * Fraction(close, 1) + (Fraction(1, 1) - alpha) * ema


def compute_momentum(closes: list[int], period: int) -> Fraction | None:
    """Compute momentum: close / close[-period] - 1. Returns Fraction or None."""
    if len(closes) <= period:
        return None
    return Fraction(closes[-1], closes[-period - 1]) - Fraction(1, 1)


def compute_volatility(closes: list[int], period: int) -> Fraction | None:
    """Compute realized volatility: stdev of last `period` log returns."""
    if len(closes) <= period:
        return None
    returns = []
    for i in range(-period, 0):
        returns.append(math.log(closes[i] / closes[i - 1]))
    n = len(returns)
    mean = sum(returns) / n
    var = sum((r - mean) ** 2 for r in returns) / n
    return Fraction(int(var * 10**12), 10**12)  # Approximate as Fraction


def compute_equity(btc_balance: int, positions: dict, last_closes: dict) -> int:
    """Compute total equity E in pBTC."""
    equity = btc_balance
    for asset, qty in positions.items():
        if qty != 0 and last_closes.get(asset) is not None:
            # qty is Fraction, close is int pBTC per whole unit
            equity += int(qty * last_closes[asset])
    return equity


def compute_exposure(positions: dict, last_closes: dict, asset: str | None = None) -> int:
    """Compute exposure in pBTC. If asset given, return that asset's exposure."""
    if asset is not None:
        qty = positions.get(asset, Fraction(0, 1))
        close = last_closes.get(asset)
        if close is not None and qty != 0:
            return int(qty * close)
        return 0
    total = 0
    for a, qty in positions.items():
        close = last_closes.get(a)
        if close is not None and qty != 0:
            total += int(qty * close)
    return total


def format_output(action: str, pct: int | None = None) -> str:
    """Format decision as JSON line."""
    if action == 'hold':
        return '{"action":"hold"}'
    return f'{{"action":"{action}","pct":{pct}}}'


def main():
    # Portfolio state
    btc_balance = INITIAL_BTC
    positions = {a: Fraction(0, 1) for a in ASSETS}
    pending_orders = []  # list of dicts: asset, action, pct, spend, step_placed

    # Per-asset state
    close_history = {a: [] for a in ASSETS}
    ema8 = {a: None for a in ASSETS}
    ema32 = {a: None for a in ASSETS}
    holding = {a: False for a in ASSETS}
    entry_price = {a: None for a in ASSETS}  # average entry price (Fraction)
    highest_close_since_entry = {a: None for a in ASSETS}
    cooldown = {a: 0 for a in ASSETS}
    candle_count = {a: 0 for a in ASSETS}
    last_closes = {a: None for a in ASSETS}
    last_opens = {a: None for a in ASSETS}
    last_timestamps = {a: None for a in ASSETS}

    filled_trades = 0
    eligibility_mode = False
    step = 0

    # Process stdin line by line
    for line in sys.stdin:
        line = line.strip()
        if not line:
            print(format_output('hold'), flush=True)
            continue

        data = parse_line(line)
        if data is None:
            print(format_output('hold'), flush=True)
            continue

        asset = data['asset']
        t = data['t']
        open_price = data['open']
        high_price = data['high']
        low_price = data['low']
        close_price = data['close']

        # Skip if not a tracked asset (shouldn't happen)
        if asset not in ASSETS:
            print(format_output('hold'), flush=True)
            continue

        # 1. Check for pending order fill for this asset
        # Fill happens at this candle's open if previous candle was exactly 15 min ago
        last_t = last_timestamps[asset]
        if last_t is not None and t - last_t == STEP_MS:
            # Find pending order for this asset placed at previous candle
            for i, order in enumerate(pending_orders):
                if order['asset'] == asset and order['step'] == step - 1:
                    # Execute fill
                    if order['action'] == 'buy':
                        spend = order['spend']
                        net_spend = (spend * FEE_NUM) // FEE_DEN
                        qty = Fraction(net_spend, open_price)
                        btc_balance -= spend
                        positions[asset] += qty
                        holding[asset] = True
                        # Update entry price (weighted average)
                        if entry_price[asset] is None:
                            entry_price[asset] = Fraction(open_price, 1)
                        else:
                            old_qty = positions[asset] - qty
                            if old_qty > 0:
                                entry_price[asset] = (
                                    entry_price[asset] * old_qty + Fraction(open_price, 1) * qty
                                ) / positions[asset]
                            else:
                                entry_price[asset] = Fraction(open_price, 1)
                        highest_close_since_entry[asset] = close_price
                    elif order['action'] == 'sell':
                        # Sell 100% of position
                        qty = positions[asset]
                        if qty > 0:
                            sell_value = qty * open_price
                            proceeds = (int(sell_value) * FEE_NUM) // FEE_DEN
                            btc_balance += proceeds
                            positions[asset] = Fraction(0, 1)
                            holding[asset] = False
                            entry_price[asset] = None
                            highest_close_since_entry[asset] = None
                            cooldown[asset] = COOLDOWN_CANDLES
                    filled_trades += 1
                    pending_orders.pop(i)
                    break

        # 2. Update market data and indicators
        close_history[asset].append(close_price)
        candle_count[asset] += 1
        last_closes[asset] = close_price
        last_opens[asset] = open_price
        last_timestamps[asset] = t

        ema8[asset] = update_ema(ema8[asset], close_price, ALPHA_FAST)
        ema32[asset] = update_ema(ema32[asset], close_price, ALPHA_SLOW)

        # Decrement cooldown
        if cooldown[asset] > 0:
            cooldown[asset] -= 1

        # Update highest close since entry
        if holding[asset]:
            if highest_close_since_entry[asset] is None or close_price > highest_close_since_entry[asset]:
                highest_close_since_entry[asset] = close_price

        # 3. Compute equity and exposures
        equity = compute_equity(btc_balance, positions, last_closes)
        total_exposure = compute_exposure(positions, last_closes)
        asset_exposure = compute_exposure(positions, last_closes, asset)

        # 4. Check eligibility mode trigger
        if filled_trades == 0 and not eligibility_mode:
            if any(candle_count[a] >= ELIGIBILITY_START_CANDLE for a in ASSETS):
                eligibility_mode = True

        # 5. Make trading decision
        action = 'hold'
        pct = None

        # Check if we can trade this asset (not last step, etc.)
        can_enter = (
            candle_count[asset] < NO_ENTRY_AFTER_CANDLE and
            filled_trades < MAX_FILLED_TRADES and
            cooldown[asset] == 0 and
            not holding[asset] and
            candle_count[asset] >= MIN_CANDLES_FOR_INDICATORS
        )

        # Normal entry logic
        normal_entry = False
        if can_enter:
            mom = compute_momentum(close_history[asset], MOMENTUM_PERIOD)
            e8 = ema8[asset]
            e32 = ema32[asset]

            if (mom is not None and e8 is not None and e32 is not None and
                e8 > e32 and mom > ENTRY_MOMENTUM_THRESHOLD and
                Fraction(close_price, 1) > e32):

                # Volatility filter: refuse entry when 32-period realized vol > 3x entry threshold
                vol = compute_volatility(close_history[asset], VOL_PERIOD)
                vol_threshold = ENTRY_MOMENTUM_THRESHOLD * VOL_FILTER_MULT  # 3 * 1.2% = 3.6%
                if vol is not None and vol > vol_threshold:
                    # Volatility too high relative to signal strength - skip entry
                    pass
                else:
                    # Scale buy pct by momentum strength
                    # At 1.2% -> 20, at ~3.6% -> 40 (linear)
                    mom_float = float(mom)
                    raw_pct = int(20 * mom_float / 0.012)
                    buy_pct = max(MIN_BUY_PCT, min(MAX_BUY_PCT, raw_pct))

                    # Apply exposure caps
                    spend = (equity * buy_pct) // 100

                    # Cap by asset exposure (45% of equity)
                    max_asset_spend = (equity * MAX_ASSET_EXPOSURE_PCT.numerator) // MAX_ASSET_EXPOSURE_PCT.denominator - asset_exposure
                    if max_asset_spend < spend:
                        spend = max_asset_spend

                    # Cap by total exposure (85% of equity)
                    max_total_spend = (equity * MAX_TOTAL_EXPOSURE_PCT.numerator) // MAX_TOTAL_EXPOSURE_PCT.denominator - total_exposure
                    if max_total_spend < spend:
                        spend = max_total_spend

                    # Cap by available BTC balance (minus pending buys)
                    pending_buy_spend = sum(o['spend'] for o in pending_orders if o['action'] == 'buy')
                    available_btc = btc_balance - pending_buy_spend
                    if available_btc < spend:
                        spend = available_btc

                    # Convert back to pct
                    if spend > 0:
                        final_pct = (spend * 100) // equity
                        if final_pct >= MIN_BUY_PCT:
                            action = 'buy'
                            pct = final_pct
                            normal_entry = True

        # Eligibility guarantee fallback (only if no normal entry and zero trades so far)
        if not normal_entry and eligibility_mode and filled_trades == 0:
            # Check all assets for qualifying ones (EMA8 > EMA32)
            qualifying = []
            all_past_force = True
            for a in ASSETS:
                if candle_count[a] >= MIN_CANDLES_FOR_INDICATORS:
                    mom = compute_momentum(close_history[a], MOMENTUM_PERIOD)
                    e8 = ema8[a]
                    e32 = ema32[a]
                    if mom is not None and e8 is not None and e32 is not None:
                        if e8 > e32:
                            qualifying.append((a, mom))
                        if candle_count[a] < ELIGIBILITY_FORCE_CANDLE:
                            all_past_force = False

            if qualifying:
                # Buy 20 of the asset with strongest momentum among qualifying
                best_asset, _ = max(qualifying, key=lambda x: x[1])
                if best_asset == asset:
                    action = 'buy'
                    pct = ELIGIBILITY_BUY_PCT
                    eligibility_mode = False
            elif all_past_force:
                # Force buy 20 of strongest momentum asset regardless
                best_asset = None
                best_mom = None
                for a in ASSETS:
                    if candle_count[a] >= MIN_CANDLES_FOR_INDICATORS:
                        mom = compute_momentum(close_history[a], MOMENTUM_PERIOD)
                        if mom is not None:
                            if best_mom is None or mom > best_mom:
                                best_mom = mom
                                best_asset = a
                if best_asset == asset:
                    action = 'buy'
                    pct = ELIGIBILITY_BUY_PCT
                    eligibility_mode = False

        # Exit logic
        if holding[asset]:
            e8 = ema8[asset]
            e32 = ema32[asset]
            hc = highest_close_since_entry[asset]
            ep = entry_price[asset]

            exit_triggered = False
            if e8 is not None and e32 is not None and e8 < e32:
                exit_triggered = True  # Trend break
            elif hc is not None:
                # Trailing stop: close falls >= 2.5% below highest close
                if Fraction(close_price, 1) <= hc * (Fraction(1, 1) - TRAILING_STOP_PCT):
                    exit_triggered = True
            elif ep is not None:
                # Hard stop: close >= 3% below average entry price
                if Fraction(close_price, 1) <= ep * (Fraction(1, 1) - HARD_STOP_PCT):
                    exit_triggered = True

            if exit_triggered:
                action = 'sell'
                pct = 100

        # 6. Record pending order if buy/sell
        if action in ('buy', 'sell'):
            if action == 'buy':
                spend = (equity * pct) // 100
                pending_orders.append({
                    'asset': asset,
                    'action': 'buy',
                    'pct': pct,
                    'spend': spend,
                    'step': step
                })
            else:  # sell
                pending_orders.append({
                    'asset': asset,
                    'action': 'sell',
                    'pct': pct,
                    'spend': 0,
                    'step': step
                })

        # 7. Output decision
        print(format_output(action, pct), flush=True)

        # Increment step after processing all three assets?
        # But we don't know when a step ends. Track by asset order.
        # Since assets come in order ETH, SOL, RAY per step, we can track.
        # However, an asset may be missing. Simpler: increment step when we see ETH.
        if asset == 'ETH':
            step += 1


if __name__ == '__main__':
    main()