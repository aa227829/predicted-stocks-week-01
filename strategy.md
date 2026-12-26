# Strategy: Northstar Momentum

## Why this shape

The race is scored by annualized MPPM with relative risk aversion gamma=10
over five NYSE daily splits. For daily returns r_t (risk-free ~0.016%/day):

    MPPM(10) = (252 / -9) * ln(mean_t( ((1 + r_t)/(1 + rf_t))^-9 ))

Two of the five splits (Dec 23, Dec 24) are flat for a late entrant, so the
score is decided by the three live days (Dec 28–30). A losing day hurts
about 9x more than an equal winning day helps, and variance is penalized
directly (penalty ≈ 252 * 5 * sigma^2: 12.6 pp/yr at 1% daily vol, 3.2 pp
at 0.5%). So the strategy optimizes for **small, steady, positive days**
and treats avoiding a losing day as more important than chasing a big day.

## Parameter table (revised 2026-12-26, after 乌萨奇 review)

| Parameter | Before | After | Why / assumption |
|---|---|---|---|
| Total invested (max) | 60% | **35%** | Optimal scale f* = mu/(gamma*sigma^2) at 60% base, 1% daily vol: mu=0.05%/d -> 0.5x = 30%; mu=0.1%/d -> 1x = 60%; mu=0.2%/d -> 2x (capped). Choosing 30-40% **assumes the 3-day momentum edge is at most ~0.05-0.07%/day**, consistent with weak short-cycle momentum evidence. |
| SPY weight | 20% | **15%** | Within 乌萨奇's 15-20% band; anchor leg, lowest vol. |
| Each momentum name | 20% | **10%** | Top-2 names, 7.5-10% band. |
| Per-name stop | -1.2% | **-2.5%** | At ~2% daily single-name vol, -1.2% is 0.6 sigma (noise triggers); -2.5% is ~1.25 sigma. |
| Trim half | +2% | +2% (keep) | Take half the win, let the rest run; resets stop basis. |
| Portfolio stop | -1% (SPY day) | -1% (keep) | Market-wide down day: halve everything — sell half of each position, never liquidate. Fires at most once per trading day (one halve per day, even though the bot runs open/mid/close). At 35% invested this is a mild de-risk, kept as a circuit breaker. |
| Entry batching | all at open | **two batches** | Batch 1 = 50% of target at open; batch 2 = remainder at mid if still above 10-day SMA. If a name has fallen below its 10-day SMA, its second batch is skipped — never topped up at a later open — and the skipped notional is redirected to SPY (total still capped at 35%). Also builds the fill count. |

## MPPM scenarios (exact formula, rf 4%/yr, 3 live days + 2 flat)

| Live-day portfolio return | Daily vol | MPPM |
|---|---|---|
| +0.30%/day | 0.5% | +0.39 |
| +0.30%/day | 1.0% | +0.35 |
| +0.20%/day | 0.58% (35% invested) | +0.24 |
| +0.10%/day | 0.5% | +0.10 |
| +0.10%/day | 1.0% | +0.05 (approx. par, not negative) |
| +0.05%/day | 0.58% | +0.01 (par) |

Target: MPPM ≥ 0.2 — **assumption, no leaderboard MPPM data available**
(roughly: three live days each averaging +0.2% at ~0.5% daily vol). Hard floor:
MPPM > 0, otherwise no paid place at all.

## Rules

- **Universe**: SPY, AAPL, MSFT, NVDA, AMZN, META, GOOGL (liquid US stocks).
- **Entry** (open run each session): a name qualifies when its 5-day
  momentum is positive and its price is above its 10-day SMA (daily closes
  from Yahoo Finance). SPY gets 15% of equity; the top-2 qualifying names
  get 10% each; at most 35% invested, the rest stays cash.
- **Batch 2** (mid run, non-final days): top up held names still below
  target if still above the 10-day SMA at midday. A name that has fallen
  below its SMA gets no top-up: the skipped notional is redirected to SPY
  (if SPY is targeted; otherwise it stays cash), and it is never topped up
  at a later open. The same fresh SMA check applies to top-ups at the open
  run — below the SMA means no top-up, shortfall redirected to SPY. Total
  invested stays capped at 35%.
- **Stops** (every run): sell a name down >2.5% from entry; sell half a
  name up >2%; halve all positions (sell half of each position, never
  liquidate) if SPY is down >1% on the day — at most once per trading day.
- **Rotation** (open run): sell names that no longer qualify, buy new
  qualifiers.
- **Exit**: fixed two tranches on the final day (Wed Dec 30): sell half of
  every position at the open run (~09:35 ET) and the rest at the close run
  (15:35 ET). No fill-count condition.
- **Orders**: market, `asset_class=stock`, `time_in_force=day`, every order
  tagged `mf1.<commit8>.<n>`. Buys by notional (≤15% of equity per order,
  inside the venue's 25% size cap); sells by exact position qty.

## Fill plan (conservative counting)

- Counting rule assumed (venue text does not spell out partial fills):
  one order counts at most once, only if filled_qty > 0; a partial fill
  counts once. The BTC bind order counts in the tag denominator
  (`orders_accepted`) but is not tagged — see competition.yaml: "your
  resting mf1: bind order counts toward orders_accepted on predicted.gg
  until excluded upstream, so place at least 4 tagged race orders
  alongside your bind order (4 / 5 = 80%)".
- Planned fills: 3 names x 2 entry batches = 6, final exit always split in
  two tranches x 3 names = 6, **total 12, leaving 2 spare** over the 10 minimum.
  Trims/rotations add more. Tag ratio at 12 tagged orders: 12/13 = 92.3%.
- The bot's venue-side fill counter counts orders with filled_qty > 0
  (never fill events), matching the conservative rule.

## Manual note (Dec 30, human step — not in code)

- **Dec 30 manual halve rule**: if the first two live days (Dec 28–29) are up
  ≥ +0.4% in total, halve the position for day 3 (Dec 30) — i.e. run the final
  day at half the usual size before the fixed two-tranche exit. This is a
  human decision, not bot logic: the bot does not implement it.
- Any manual order placed under this rule must still be tagged
  `mf1.<commit8>.<n>` (continuing the bot's tag sequence) so the fill/tag
  accounting stays intact.
- Record the decision rationale at the time (two-day P&L, why halving was
  chosen) — do not halve silently.

## What it does not do

No shorting, no options, no crypto, no leverage, no leveraged ETFs, no
overnight holds past the final session, no trading outside regular NYSE
hours, no orders without a fresh quote. If Yahoo quotes are unavailable,
a run does nothing. No "reduce when ahead / concentrate when behind"
dynamic sizing: the MPPM variance penalty makes concentrating when behind
a bad trade (see below).

## Leaderboard honesty note

predicted.gg's public board is NOT this round's metric: the ranked board
is whole-record Deflated Sharpe (currently empty — nobody qualifies) and
the provisional board is 5-minute deflated markout, then profit. There is
no MPPM column and no rank-25 MPPM to read off. Its top rows (Dec 26)
are +30% in 2 days on 3x leveraged ETFs (MSTU/MSTZ/SOXS/SOXL) — exactly
the lottery play MPPM punishes in expectation: two days of +16%/+15%
then flat scores MPPM ≈ +9.6 if they dodge a down day, but one -10% day
flips it to ≈ -0.75 (below par, no prize). So the top places will likely
go to a few lucky high-variance runs; a steady MPPM 0.2-0.4 aims at the
back of the paid places, not 1st.

## Expected outcome

Honest expectation: this is a late entry with two flat days already banked.
A top-25 finish needs three steady positive days while much of the 1,448
entry field posts negative or flat scores — and a few lucky leveraged runs
will take the top spots regardless. The design maximizes the chance of
MPPM > 0 (the paid-place floor) rather than swinging for 1st place.
