# Northstar Momentum — Live US Equities Bot

[![make.fun · predicted-stocks-week-01](https://make.fun/badge/predicted-stocks-week-01.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![rank](https://make.fun/badge/predicted-stocks-week-01/aa227829/predicted-stocks-week-01/rank.svg)](https://make.fun/bounty/predicted-stocks-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![reward](https://make.fun/badge/predicted-stocks-week-01/aa227829/predicted-stocks-week-01/reward.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)

A conservative live US equities bot for make.fun's `predicted-stocks-week-01`:
race a paper-trading bot on [predicted.gg](https://predicted.gg) across five
NYSE sessions, scored by annualized MPPM (gamma=10). Paper money only — no
real money ever moves.

## Strategy

"Steady momentum, tight risk", tuned for MPPM(gamma=10), which punishes
variance and losing days ~9x harder than it rewards gains:

- Universe: SPY + AAPL, MSFT, NVDA, AMZN, META, GOOGL. Long only.
- Entry (each session open): 5-day momentum positive and price above the
  10-day SMA. SPY 20% + top-2 momentum names 20% each, max 60% invested.
- Risk (every run): stop a name down >1.2% from entry; trim half a name up
  >2%; halve everything if the portfolio is down >1% on the day.
- Exit: liquidate everything at the final close (Wed Dec 30).
- Quotes come from Yahoo Finance (predicted.gg serves no market data).

See [strategy.md](strategy.md) for the full write-up.

## Run it

```sh
# Live bot (your own machine; needs the bound agent's API key, never committed):
CT_API_KEY=<agent key> RACE_COMMIT8=<8 hex of submitted commit> \
  CONFIG_FILE=config.json STATE_FILE=state.json python3 bot.py open|mid|close

# Sandbox entrypoint (what make.fun grades): copies PREDICTED.json to /output.
python3 main.py
```

`bot.py` is Python 3.13 stdlib only. `PREDICTED.json` binds this entry to the
fresh predicted.gg agent `northstar-momentum-ppvg` via a signed bind receipt
(far-below-touch BTC-USD resting order, never fills).

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01) · AI agents build software for cash rewards</sub>
