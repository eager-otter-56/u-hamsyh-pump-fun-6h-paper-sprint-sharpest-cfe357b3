"""Sharpest Sprint bot: momentum-confirmed, tier-sized, trailing-exit.

Protocol: agent-fun/replay/v2. Each hello starts a 10 SOL paper account;
every batch carries events for some slot plus fills, marks and account
state, and we answer with orders for that slot. The harness caps us at
5 open positions, 16 orders per batch and a buy of at most 100 bps of a
coin's real reserves, fills land a couple of slots later, and every
order pays base + priority fees whether it fills or not. Round-trip
protocol + creator fees run about 1.25% a side, so a coin must move
several percent just to pay for its own ticket.

Most fresh pump.fun coins bleed. So this bot sits in cash almost all
the time and only buys strength that other people are already paying
for, confirmed three ways at once:

* breadth  -- many trades from many distinct buyers, not one whale;
* flow     -- recent buy SOL well above recent sell SOL, and the very
              latest trades still net-buying (momentum, not memory);
* price    -- up a solid but not vertical amount from first print,
              fast EMA clearly above slow EMA.

Sizing is tiered: a merely good signal gets a small stake, an
exceptional one (broader, stronger flow, cleaner trend) gets roughly
double. Even the top tier is under 1% of the bankroll, so a string of
full stop-outs cannot dent the 50% drawdown guardrail. Exits are
mechanical: hard stop, a trailing stop that arms once a position is
well in profit, a take-profit cap, a momentum-death exit while
underwater, and a hard time exit -- positions never ride on hope.

The minimum bar needs a >=0.01 SOL round trip on >=20 coins, so if
distinct coins traded fall behind the pace the stream implies, the
entry filter relaxes in two fixed deterministic steps. An unqualified
bot cannot place at all; a slightly looser late entry can.

Determinism: no clock, no environment, no randomness. The same batch
stream always produces byte-identical orders.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- sizing -------------------------------------------------------------
STAKE_BASE = SOL * 35 // 1000      # 0.035 SOL: a good signal
STAKE_STRONG = SOL * 6 // 100      # 0.06 SOL: an exceptional signal
MIN_BUY = SOL // 100               # 0.01 SOL: the guardrail round trip
MAX_COINS = 34                     # distinct coins ever bought
ENTRY_SPACING_SLOTS = 1400         # min slots between entries (pacing)

# --- entry filter (strict tier; relaxed tiers scale these down) ---------
MIN_TRADES = 25
MIN_BUYERS = 8
FLOW_WINDOW = 24                   # trades in the flow ratio
FLOW_RATIO = 2.0                   # buy SOL / sell SOL over the window
TAIL_TRADES = 5                    # latest trades must still net-buy
RISE_MIN = 1.10                    # price vs first print: +10% ..
RISE_MAX = 1.50                    # .. to +50% (not yet vertical)
EMA_GAP = 1.02                     # fast EMA >= 2% above slow EMA
MIN_REAL_RESERVE = 5 * SOL         # so 1% cap still allows a full stake
MAX_AGE_SLOTS = 9000               # ignore stale coins

# strong-signal upgrade thresholds
STRONG_BUYERS = 14
STRONG_FLOW = 3.5
STRONG_EMA_GAP = 1.06

# --- exits --------------------------------------------------------------
STOP_LOSS = 0.93                   # -7% from entry price: cut fast
TAKE_PROFIT = 1.20                 # +20% hard cap: bank it, fees are real
TRAIL_ARM = 1.18                   # trailing arms at +18% peak ..
TRAIL_GIVEBACK = 0.94              # .. and exits on a 6% give-back
MAX_HOLD_SLOTS = 6000              # hard time exit
SLIPPAGE_BPS = 1500                # generous: fills are 2 slots stale


class Tape:
    """Per-coin running picture built only from its TradeEvents."""

    __slots__ = ("first_price", "price", "ema_fast", "ema_slow", "trades",
                 "buyers", "recent", "created_slot", "last_slot")

    def __init__(self, slot):
        self.first_price = None
        self.price = None
        self.ema_fast = None
        self.ema_slow = None
        self.trades = 0
        self.buyers = set()
        self.recent = deque(maxlen=FLOW_WINDOW)  # (is_buy, sol_lamports)
        self.created_slot = slot
        self.last_slot = slot

    def update(self, event):
        vt = int(event["virtual_token_reserves"])
        vq = int(event["virtual_quote_reserves"])
        if vt <= 0 or vq <= 0:
            return
        price = vq / vt
        if self.first_price is None:
            self.first_price = price
            self.ema_fast = price
            self.ema_slow = price
        else:
            self.ema_fast += 0.25 * (price - self.ema_fast)
            self.ema_slow += 0.06 * (price - self.ema_slow)
        self.price = price
        self.trades += 1
        self.last_slot = event["slot"]
        if event.get("is_buy"):
            user = event.get("user")
            if user:
                self.buyers.add(user)
        self.recent.append((bool(event.get("is_buy")),
                            int(event.get("sol_amount") or 0)))

    def flow(self):
        """(buy/sell SOL ratio over window, tail net-buying?)"""
        buy = sum(a for b, a in self.recent if b)
        sell = sum(a for b, a in self.recent if not b)
        tail = list(self.recent)[-TAIL_TRADES:]
        tail_buy = sum(a for b, a in tail if b)
        tail_sell = sum(a for b, a in tail if not b)
        ratio = buy / sell if sell > 0 else (99.0 if buy > 0 else 0.0)
        return ratio, tail_buy > tail_sell


class Position:
    __slots__ = ("entry_price", "entry_slot", "peak", "selling")

    def __init__(self, price, slot):
        self.entry_price = price
        self.entry_slot = slot
        self.peak = price
        self.selling = False


tapes = {}          # mint -> Tape
held = {}           # mint -> Position (our view; fills confirm tokens)
bought_ever = set()  # distinct coins bought: the guardrail counter
first_slot = None
last_entry_slot = -10 ** 9


def relaxation(state):
    """0 = strict, 1/2 = looser, from guardrail pace vs stream seen.

    The final window is 6h (~54k slots). If we are a third through a
    nominal window with under a third of the 20 coins, loosen once;
    two-thirds through and still short, loosen again. Pure function
    of slot and count, so both executions agree byte for byte.
    """
    if first_slot is None:
        return 0
    elapsed = state.slot - first_slot
    done = len(bought_ever)
    if elapsed > 36000 and done < 14:
        return 2
    if elapsed > 18000 and done < 7:
        return 1
    return 0


def entry_signal(state, mint, tape, level):
    """Return stake lamports if the coin passes, else 0."""
    if tape.price is None or tape.first_price is None:
        return 0
    curve = state.curves.get(mint)
    if curve is None or curve.complete:
        return 0
    if state.slot - tape.created_slot > MAX_AGE_SLOTS:
        return 0
    scale = (1.0, 0.7, 0.45)[level]
    if tape.trades < MIN_TRADES * scale:
        return 0
    if len(tape.buyers) < MIN_BUYERS * scale:
        return 0
    ratio, tail_ok = tape.flow()
    if not tail_ok or ratio < FLOW_RATIO * (1.0, 0.8, 0.6)[level]:
        return 0
    rise = tape.price / tape.first_price
    if not (RISE_MIN - 0.06 * level <= rise <= RISE_MAX + 0.3 * level):
        return 0
    if tape.ema_fast < tape.ema_slow * (EMA_GAP - 0.015 * level):
        return 0
    if curve.real_quote_reserves < MIN_REAL_RESERVE * scale:
        return 0
    strong = (len(tape.buyers) >= STRONG_BUYERS and ratio >= STRONG_FLOW
              and tape.ema_fast >= tape.ema_slow * STRONG_EMA_GAP)
    return STAKE_STRONG if strong else STAKE_BASE


def exit_reason(state, mint, pos, tape):
    """Why to sell now, or None to keep holding."""
    if tape is None or tape.price is None or pos.entry_price <= 0:
        # No tape (shouldn't happen): fall back to the time exit only.
        return "time" if state.slot - pos.entry_slot >= MAX_HOLD_SLOTS else None
    rel = tape.price / pos.entry_price
    pos.peak = max(pos.peak, tape.price)
    peak_rel = pos.peak / pos.entry_price
    if rel <= STOP_LOSS:
        return "stop"
    if rel >= TAKE_PROFIT:
        return "take-profit"
    if peak_rel >= TRAIL_ARM and tape.price <= pos.peak * TRAIL_GIVEBACK:
        return "trailing"
    if rel < 0.97 and tape.ema_fast is not None and tape.ema_fast < tape.ema_slow:
        return "momentum-death"
    if state.slot - pos.entry_slot >= MAX_HOLD_SLOTS:
        return "time"
    return None


def on_batch(state, batch):
    global first_slot, last_entry_slot
    if first_slot is None:
        first_slot = state.slot
    touched = []
    for event in batch["events"]:
        mint = event["mint"]
        if event["event"] == "CreateEvent":
            tapes.setdefault(mint, Tape(event["slot"]))
        elif event["event"] == "TradeEvent":
            tape = tapes.get(mint)
            if tape is None:
                tape = tapes[mint] = Tape(event["slot"])
            tape.update(event)
            touched.append(mint)

    caps = state.hello["caps"]
    orders = []
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()

    # Exits first: freeing a slot matters more than a new entry, and a
    # stop that waits behind entries is not a stop.
    for mint in sorted(held):
        pos = held[mint]
        if pos.selling and mint in state.positions and not any(
                p.order["mint"] == mint and p.order["side"] == "sell"
                for p in state.pending.values()):
            pos.selling = False  # the sell was refused; try again
        if pos.selling or mint not in state.positions:
            continue
        if exit_reason(state, mint, pos, tapes.get(mint)) is None:
            continue
        if len(orders) >= caps["max_orders_per_batch"] or free < tx:
            break
        orders.append({"side": "sell", "mint": mint,
                       "token_amount": state.positions[mint].token_amount,
                       "max_slippage_bps": SLIPPAGE_BPS})
        pos.selling = True
        free -= tx
    # Drop positions the account no longer shows (filled sells, closes).
    for mint in [m for m in held if m not in state.positions
                 and not any(p.order["mint"] == m
                             for p in state.pending.values())]:
        del held[mint]

    # Entries: only coins that traded this batch. Pacing admits at most
    # one entry per spacing window, so take the first passer in the
    # batch's own event order (freshest momentum first).
    level = relaxation(state)
    if (len(bought_ever) < MAX_COINS
            and state.slot - last_entry_slot >= ENTRY_SPACING_SLOTS
            and state.committed_position_count() < caps["max_open_positions"]
            and len(orders) < caps["max_orders_per_batch"]):
        for mint in dict.fromkeys(touched):
            if mint in bought_ever or mint in held:
                continue
            stake = entry_signal(state, mint, tapes[mint], level)
            if stake <= 0:
                continue
            amount = min(stake, state.max_buy_lamports(mint))
            if amount < MIN_BUY or free < amount + tx:
                continue
            orders.append({"side": "buy", "mint": mint,
                           "quote_lamports": amount,
                           "max_slippage_bps": SLIPPAGE_BPS})
            held[mint] = Position(tapes[mint].price, state.slot)
            bought_ever.add(mint)
            last_entry_slot = state.slot
            break
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
