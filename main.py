"""Momentum-confirmed paper bot for the pump.fun 6h replay.

Unlike the equal-weight baseline, this bot does not buy every new coin.
It watches each fresh curve, remembers the first price it saw, and only
buys once other traders have pushed the price up with real volume:
at least MIN_TRADES trades and a price at least MOMENTUM_X times the
first seen price. Positions are sold in full when the price doubles
from the entry mark or falls 45% below it, whichever comes first;
anything still held is flattened by the replay at the end.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

STAKE_LAMPORTS = makefun_bot.LAMPORTS_PER_SOL // 33  # about 0.03 SOL
MIN_BUY_LAMPORTS = makefun_bot.LAMPORTS_PER_SOL // 200  # 0.005 SOL
MIN_TRADES = 10  # a few more prints before trusting the move
MOMENTUM_NUM, MOMENTUM_DEN = 9, 5  # price >= 1.8x first seen
TAKE_PROFIT_NUM, TAKE_PROFIT_DEN = 2, 1  # sell at 2x entry price
STOP_NUM, STOP_DEN = 11, 20  # sell at 0.55x entry price
MAX_SLIPPAGE_BPS = 3_000

first_price = {}  # mint -> (virtual_quote, virtual_token) at first sight
entry_price = {}  # mint -> (virtual_quote, virtual_token) when we bought
decided = set()  # mints bought or passed on for good


def price_above(curve, ref, num, den):
    """True when curve price >= ref price * num/den, in integer math."""
    if ref is None or curve.virtual_token_reserves <= 0:
        return False
    ref_quote, ref_token = ref
    if ref_token <= 0 or ref_quote <= 0:
        return False
    left = curve.virtual_quote_reserves * ref_token * den
    right = ref_quote * curve.virtual_token_reserves * num
    return left >= right


def on_batch(state, batch):
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    slots = caps["max_open_positions"] - state.committed_position_count()
    orders = []

    for event in batch["events"]:
        mint = event["mint"]
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        if mint not in first_price and curve.virtual_token_reserves > 0:
            first_price[mint] = (curve.virtual_quote_reserves,
                                 curve.virtual_token_reserves)

        holding = state.positions.get(mint)
        if holding is not None and mint in entry_price:
            ref = entry_price[mint]
            if (price_above(curve, ref, TAKE_PROFIT_NUM, TAKE_PROFIT_DEN)
                    or not price_above(curve, ref, STOP_NUM, STOP_DEN)):
                if len(orders) < caps["max_orders_per_batch"]:
                    orders.append({
                        "side": "sell",
                        "mint": mint,
                        "token_amount": holding.token_amount,
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    })
                    entry_price.pop(mint, None)
            continue

        if mint in decided or holding is not None:
            continue
        if curve.trades < MIN_TRADES:
            continue
        if not price_above(curve, first_price.get(mint),
                           MOMENTUM_NUM, MOMENTUM_DEN):
            continue
        cap = state.max_buy_lamports(mint)
        if cap < MIN_BUY_LAMPORTS:
            continue
        decided.add(mint)
        amount = min(cap, STAKE_LAMPORTS)
        if (len(orders) >= caps["max_orders_per_batch"] or slots <= 0
                or free < amount + tx):
            continue
        orders.append({
            "side": "buy",
            "mint": mint,
            "quote_lamports": amount,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        })
        entry_price[mint] = (curve.virtual_quote_reserves,
                             curve.virtual_token_reserves)
        free -= amount + tx
        slots -= 1
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
