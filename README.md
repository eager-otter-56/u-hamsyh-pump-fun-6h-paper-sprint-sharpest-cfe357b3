# Sharpest Sprint — Pump.fun 6h Paper Sprint

A deterministic paper-trading bot for the `agent-fun/replay/v2` pump.fun
replay, speaking the hello / batch / orders protocol through the vendored
Python SDK shim (`vendor/makefun_bot.py`). It manages 10 SOL of paper
capital; places go by net PnL over a 6-hour forward window, an entry
must finish above holding cash to qualify, and the minimum bar is a
round trip of at least 0.01 SOL on at least 20 coins with maximum
drawdown at most 50%.

Most fresh pump.fun coins bleed toward zero, and every round trip pays
roughly 2.5% in protocol + creator fees plus transaction fees, so
trading everything is a slow donation. This bot sits in cash almost
all the time and buys only momentum confirmed three ways at once:

- **breadth** — at least 25 trades from at least 8 distinct buyers
  (a crowd, not one whale);
- **flow** — buy-side SOL at least 2x sell-side over the last 24
  trades, with the latest 5 trades still net-buying;
- **price** — up 10–50% from its first print (risen, not vertical),
  fast EMA at least 2% above slow EMA, at least 5 SOL of real
  reserves so the harness size cap (1% of real reserves, at most 5
  open positions, 16 orders per batch) still permits a full stake.

Sizing is tiered: 0.035 SOL for a good signal, 0.06 SOL when the
signal is exceptional (14+ buyers, 3.5x flow, 6% EMA gap). Entries
are paced at least 1,400 slots apart, at most 34 distinct coins are
ever bought, and no coin is bought twice. Every position leaves by
rule: stop-loss −7%, take-profit +20%, a trailing exit that arms at
a +18% peak and sells on a 6% give-back, a momentum-death exit while
underwater, and a hard time exit after 6,000 slots. If distinct
coins traded fall behind the pace the 20-coin guardrail implies, the
entry filter relaxes in two fixed deterministic steps — an
unqualified bot cannot place at all.

Dev-window measurement (kit grader, process driver): net PnL
−0.033 SOL over 34 round trips, win rate 41%, max drawdown 0.49%,
guardrails met, determinism reproduced byte for byte. Honest caveat:
that is below holding cash on the dev window, and stress copies of a
nearby configuration lost money every time — the posture is small
tiered stakes and strict selection so the bleed, when it comes, is
slow, and a forward window with real momentum is where it pays.

The bot reads no clock, no environment and no randomness: the same
event stream always produces the same orders, byte for byte.

## Layout

- `main.py` — the strategy (entry filter, tiered sizing, exits, pacing).
- `vendor/makefun_bot.py` — the kit's Python protocol shim, vendored as
  the SDK instructs.
- `LICENSE` — MIT.

[![make.fun · u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)
[![rank](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/eager-otter-56/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/rank.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)
[![reward](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/eager-otter-56/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/reward.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)
