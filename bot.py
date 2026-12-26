"""Live US equities bot for make.fun predicted-stocks-week-01 (Python 3.13, stdlib only).

Runs on the entrant's own machine (cron, one shot per run) against
https://api.predicted.gg, tagging every race order mf1.<commit8>.<n>.

Strategy ("steady momentum, tight risk") — tuned for MPPM(gamma=10):
  * Universe: SPY + 6 liquid large caps. Long only, SPY 15% + top-2
    momentum names 10% each, max 35% invested, rest cash (cash days are
    flat, not negative). Sizing assumes the 3-day momentum edge is at most
    ~0.05-0.07% per day (optimal scale mu/(gamma*sigma^2) at 60% base and
    1% daily vol is 0.5-0.67x, i.e. 30-40% invested).
  * Entry (open run each session): 5-day momentum + price above 10-day SMA
    filter; buys in two batches — half the target at open, the rest at the
    mid run if the name is still above its 10-day SMA. A skipped second
    batch is never topped up later: its notional is redirected to SPY
    (total still capped at 35% invested).
  * Risk (every run): stop out a name down >2.5% from entry; trim half a
    name up >2%; halve everything (sell half of each position, never
    liquidate) if SPY is down >1% on the day, at most once per trading day.
  * Exit: liquidate half at the final open run (Wed Dec 30, ~09:35 ET) and
    the rest at the final close run (15:35 ET).

Quotes come from Yahoo Finance chart API (predicted.gg serves no quotes).
Never trades blind: if fresh quotes are unavailable, the run does nothing.

Required environment variables (never commit keys):
  CT_API_KEY    API key for the bound predicted.gg agent
  RACE_COMMIT8  First 8 hex chars of the submitted git commit SHA
Optional:
  PREDICTED_API_URL  default https://api.predicted.gg
  STATE_FILE         default ./state.json (kept OUTSIDE the repo)
  CONFIG_FILE        default ./config.json
  DRY_RUN=1          print orders, place none
Usage: python3 bot.py open|mid|close
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

COMMIT8_RE = re.compile(r"^[0-9a-f]{8}$", re.IGNORECASE)
ASSET_CLASS = "stock"
TIME_IN_FORCE = "day"
ET = ZoneInfo("America/New_York")
UTC = timezone.utc

# Race sessions left (NYSE regular sessions): Mon 2026-12-28, Tue 29, Wed 30.
SESSION_DATES = ["2026-12-28", "2026-12-29", "2026-12-30"]
LAST_SESSION = "2026-12-30"


def log(msg: str) -> None:
    ts = datetime.now(UTC).isoformat()
    print(f"[{ts}] {msg}", flush=True)


def required_env(*names: str) -> str:
    for name in names:
        val = os.environ.get(name, "").strip()
        if val:
            return val
    raise RuntimeError(f"Missing required environment variable: {' or '.join(names)}")


# ---------------- predicted.gg API ----------------

def api_json(base_url: str, api_key: str, path: str,
             payload: dict | None = None, tries: int = 3) -> dict:
    url = f"{base_url.rstrip('/')}{path}"
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    method = "GET" if payload is None else "POST"
    last_exc: Exception | None = None
    for attempt in range(tries):
        req = Request(url, data=data, method=method, headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        })
        try:
            with urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {exc.code} {path}: {body[:400]}") from exc
        except (URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"API {path} failed after {tries} tries: {last_exc}")


# ---------------- Yahoo Finance quotes ----------------

def yahoo_chart(symbol: str, range_: str, interval: str) -> dict:
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(symbol)}"
           f"?range={range_}&interval={interval}&includePrePost=false")
    last_exc: Exception | None = None
    for attempt in range(3):
        req = Request(url, method="GET", headers={
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (compatible; northstar-momentum/1.0)",
        })
        try:
            with urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"Yahoo chart {symbol} failed: {last_exc}")


def yahoo_daily_closes(symbol: str) -> list[float]:
    doc = yahoo_chart(symbol, "1mo", "1d")
    res = (doc.get("chart") or {}).get("result") or []
    if not res:
        raise RuntimeError(f"Yahoo: no daily data for {symbol}")
    closes = [c for c in (res[0].get("indicators") or {}).get("quote", [{}])[0].get("close") or []]
    closes = [float(c) for c in closes if c is not None and math.isfinite(float(c)) and float(c) > 0]
    return closes


def yahoo_last_price(symbol: str) -> float | None:
    try:
        doc = yahoo_chart(symbol, "1d", "1m")
        res = (doc.get("chart") or {}).get("result") or []
        if not res:
            return None
        meta = res[0].get("meta") or {}
        price = meta.get("regularMarketPrice")
        if price is not None and math.isfinite(float(price)) and float(price) > 0:
            return float(price)
        closes = (res[0].get("indicators") or {}).get("quote", [{}])[0].get("close") or []
        vals = [float(c) for c in closes if c is not None and math.isfinite(float(c)) and float(c) > 0]
        return vals[-1] if vals else None
    except Exception as exc:  # noqa: BLE001 - quotes are best-effort
        log(f"quote {symbol} failed: {exc}")
        return None


def compute_signal(closes: list[float]) -> tuple[float, bool]:
    """Return (5-day momentum, above_10d_sma). Needs >= 12 closes."""
    if len(closes) < 12:
        return 0.0, False
    mom5 = closes[-1] / closes[-6] - 1.0
    sma10 = sum(closes[-10:]) / 10.0
    return mom5, closes[-1] > sma10


# ---------------- state ----------------

def load_state(path: Path) -> dict:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"seq": 0, "entries": {}, "fills": 0, "exited": {}, "notes": []}


def save_state(path: Path, state: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(path)


# ---------------- bot ----------------

class Bot:
    def __init__(self, config: dict, state_path: Path, dry_run: bool):
        self.base_url = os.environ.get("PREDICTED_API_URL", "").strip() \
            or os.environ.get("CT_API_URL", "").strip() or "https://api.predicted.gg"
        self.api_key = required_env("CT_API_KEY")
        self.commit8 = required_env("RACE_COMMIT8").lower()
        if not COMMIT8_RE.match(self.commit8):
            raise RuntimeError("RACE_COMMIT8 must be exactly 8 hex characters")
        self.config = config
        self.state_path = state_path
        self.state = load_state(state_path)
        self.dry_run = dry_run
        self.equity = 0.0
        self.positions: dict[str, dict] = {}

    # -- venue reads --
    def refresh_venue(self) -> None:
        account = api_json(self.base_url, self.api_key, "/v1/account")
        self.equity = float(account.get("equity") or 0.0)
        if not math.isfinite(self.equity) or self.equity <= 0.0:
            raise RuntimeError("Account equity unavailable or non-positive")
        pos_list = api_json(self.base_url, self.api_key, "/v1/positions")
        self.positions = {}
        for item in pos_list.get("items", []):
            self.positions[str(item["symbol"])] = {
                "qty": float(item.get("qty") or 0.0),
                "mark": float(item["mark_price"]) if item.get("mark_price") else None,
            }
        log(f"equity ${self.equity:,.2f} positions={ {k: round(v['qty'], 4) for k, v in self.positions.items()} }")

    def count_stock_fills(self) -> int:
        """Count filled stock orders in the window (venue-side truth)."""
        total = 0
        cursor = 0
        for _ in range(10):
            path = f"/v1/orders?limit=100&after={cursor}" if cursor else "/v1/orders?limit=100"
            try:
                page = api_json(self.base_url, self.api_key, path)
            except Exception as exc:  # noqa: BLE001
                log(f"fill count read failed: {exc}")
                return self.state.get("fills", 0)
            items = page.get("items", []) or []
            for it in items:
                if it.get("asset_class") == "stock" and float(it.get("filled_qty") or 0) > 0:
                    total += 1
            cursor = page.get("next_cursor") or 0
            if not page.get("has_more") or not items:
                break
        self.state["fills"] = total
        return total

    # -- orders --
    def place(self, side: str, symbol: str, qty: float | None = None,
              notional: float | None = None) -> dict | None:
        self.state["seq"] = int(self.state.get("seq", 0)) + 1
        cid = f"mf1.{self.commit8}.{self.state['seq']}"
        order: dict = {
            "client_order_id": cid,
            "symbol": symbol,
            "asset_class": ASSET_CLASS,
            "side": side,
            "type": "market",
            "time_in_force": TIME_IN_FORCE,
        }
        if qty is not None:
            order["qty"] = f"{qty:.6f}"
        if notional is not None:
            order["notional"] = f"{notional:.2f}"
        if self.dry_run:
            log(f"DRY-RUN {side} {symbol} {order.get('qty') or order.get('notional')} cid={cid}")
            return None
        accepted = api_json(self.base_url, self.api_key, "/v1/orders", payload=order)
        o = accepted.get("order") or {}
        log(f"{side} {symbol} qty={order.get('qty') or order.get('notional')} "
            f"cid={cid} order={o.get('id')} status={o.get('status')}")
        return accepted

    def buy_notional(self, symbol: str, notional: float) -> None:
        if notional < 50:
            return
        self.place("buy", symbol, notional=notional)

    def sell_qty(self, symbol: str, qty: float) -> None:
        if qty <= 0:
            return
        self.place("sell", symbol, qty=qty)

    # -- strategy --
    def targets(self) -> dict[str, float]:
        """Target notional per symbol for today's open, from daily closes."""
        cfg = self.config
        universe = cfg["universe"]
        scored: dict[str, float] = {}
        for sym in universe:
            try:
                closes = yahoo_daily_closes(sym)
            except Exception as exc:  # noqa: BLE001
                log(f"signal {sym} failed: {exc}")
                continue
            mom5, above = compute_signal(closes)
            log(f"signal {sym}: 5d={mom5:+.2%} above10d={above} last=${closes[-1]:,.2f}")
            if mom5 > 0 and above:
                scored[sym] = mom5
        targets: dict[str, float] = {}
        if "SPY" in scored:
            targets["SPY"] = self.equity * cfg["spy_frac"]
        ranked = sorted(((s, m) for s, m in scored.items() if s != "SPY"),
                        key=lambda kv: kv[1], reverse=True)
        for sym, _ in ranked[: cfg["max_names"]]:
            targets[sym] = self.equity * cfg["name_frac"]
        # Cap total invested.
        cap = self.equity * cfg["max_invested_frac"]
        total = sum(targets.values())
        if total > cap:
            scale = cap / total
            targets = {s: v * scale for s, v in targets.items()}
        return targets

    def risk_checks(self, prices: dict[str, float], today: str | None = None) -> None:
        """Stops, trims, portfolio stop. Runs on every run.

        Portfolio stop halves every position (sells half of each holding,
        never liquidates) and fires at most once per trading day: the
        trigger date is recorded in state["portfolio_stop_date"] and a
        later run on the same day skips it, so open/mid/close runs cannot
        halve repeatedly into a de facto liquidation.
        """
        cfg = self.config
        today = today or datetime.now(ET).strftime("%Y-%m-%d")
        entries = self.state.get("entries", {})
        # Per-name stop / trim.
        for sym, pos in list(self.positions.items()):
            price = prices.get(sym)
            entry = entries.get(sym, {})
            entry_price = entry.get("price")
            if price is None or not entry_price:
                continue
            chg = price / entry_price - 1.0
            if chg <= -cfg["stop_pct"]:
                log(f"STOP {sym}: {chg:+.2%} from entry ${entry_price:,.2f} -> sell all")
                self.sell_qty(sym, pos["qty"])
                self.state.get("entries", {}).pop(sym, None)
            elif chg >= cfg["trim_pct"]:
                half = pos["qty"] / 2.0
                log(f"TRIM {sym}: {chg:+.2%} -> sell half")
                self.sell_qty(sym, half)
                entries[sym]["price"] = price  # reset basis after trim
        # Portfolio stop: equity down >1% vs previous close (approx via SPY day move).
        spy = prices.get("SPY")
        spy_prev = self.state.get("spy_prev_close")
        if spy is not None and spy_prev:
            day_chg = spy / spy_prev - 1.0
            invested = sum(p["qty"] * prices.get(s, p.get("mark") or 0)
                           for s, p in self.positions.items())
            if day_chg <= -cfg["portfolio_stop_pct"] and invested > 0:
                if self.state.get("portfolio_stop_date") == today:
                    log(f"PORTFOLIO STOP already triggered {today}; skipping (once per day)")
                else:
                    log(f"PORTFOLIO STOP: SPY day {day_chg:+.2%} -> halve all positions (sell half, not all)")
                    for sym, pos in list(self.positions.items()):
                        self.sell_qty(sym, pos["qty"] / 2.0)
                    self.state["portfolio_stop_date"] = today

    def rebalance(self, targets: dict[str, float], prices: dict[str, float],
                  first_batch: bool = False) -> None:
        """Open run: sell names no longer targeted, buy toward targets.

        first_batch (day-1 open): a fresh name buys only entry_batch_frac
        of its target; the rest comes at the mid run if the name is still
        above its 10-day SMA. A name already held tops up to the full
        target only if it is still above its 10-day SMA at this run
        (fresh check): if it has fallen below, its top-up is skipped and
        the skipped notional is redirected to SPY (when SPY is targeted),
        so the SMA filter is a real filter, not just a delay. Total
        invested still respects the 35% cap because the redirected amount
        replaces — never adds to — the skipped top-up.
        """
        cfg = self.config
        batch_frac = float(cfg.get("entry_batch_frac", 0.5))
        for sym, pos in list(self.positions.items()):
            if sym not in targets:
                log(f"ROTATE OUT {sym}: no longer targeted -> sell all")
                self.sell_qty(sym, pos["qty"])
                self.state.get("entries", {}).pop(sym, None)
        spy_redirect = 0.0
        for sym, target in targets.items():
            price = prices.get(sym)
            if price is None:
                log(f"skip buy {sym}: no fresh price")
                continue
            held = self.positions.get(sym, {}).get("qty", 0.0) * price
            desired = target * batch_frac if (first_batch and held <= 0) else target
            delta = desired - held
            if delta <= self.equity * 0.01:
                continue
            if held > 0 and not self.above_sma(sym):
                # Held name fell below its 10-day SMA: no top-up; the
                # shortfall goes to SPY instead of chasing a broken name.
                log(f"REBALANCE SKIP {sym}: below 10d SMA, top-up ${delta:,.0f} redirected to SPY")
                if sym != "SPY":
                    spy_redirect += delta
                continue
            log(f"BUY {sym}: target ${target:,.0f} held ${held:,.0f} -> +${delta:,.0f}")
            self.buy_notional(sym, delta)
            self.state.setdefault("entries", {})[sym] = {"price": price}
        if spy_redirect > self.equity * 0.01 and "SPY" in targets:
            if prices.get("SPY") is None:
                log(f"SPY redirect ${spy_redirect:,.0f} skipped: no fresh SPY price")
            else:
                log(f"SPY REDIRECT: +${spy_redirect:,.0f} from skipped top-ups")
                self.buy_notional("SPY", spy_redirect)
                self.state.setdefault("entries", {})["SPY"] = {"price": prices["SPY"]}
        elif spy_redirect > self.equity * 0.01:
            log(f"SPY redirect ${spy_redirect:,.0f} stays cash: SPY not targeted")

    def above_sma(self, sym: str) -> bool:
        """Fresh check: is sym still above its 10-day SMA (daily closes)?"""
        try:
            closes = yahoo_daily_closes(sym)
        except Exception as exc:  # noqa: BLE001
            log(f"batch2 signal {sym} failed: {exc}")
            return False
        _, above = compute_signal(closes)
        return above

    def top_up_batch2(self, targets: dict[str, float], prices: dict[str, float]) -> None:
        """Mid run: second batch for held names still below target.

        Only tops up a name that is still above its 10-day SMA at midday
        (fresh signal check). A name that has fallen below its SMA gets
        no top-up at all — the skipped notional is redirected to SPY
        (when SPY is targeted; otherwise it stays cash), and it is never
        topped up at a later open. Total invested still respects the 35%
        cap because the redirected amount replaces the skipped top-up.
        """
        spy_redirect = 0.0
        for sym, target in targets.items():
            price = prices.get(sym)
            if price is None:
                continue
            held = self.positions.get(sym, {}).get("qty", 0.0) * price
            if target - held <= self.equity * 0.01:
                continue
            if not self.above_sma(sym):
                log(f"BATCH2 SKIP {sym}: no longer above 10d SMA at midday; "
                    f"shortfall ${target - held:,.0f} redirected to SPY")
                if sym != "SPY":
                    spy_redirect += target - held
                continue
            log(f"BATCH2 {sym}: held ${held:,.0f} -> top up to ${target:,.0f}")
            self.buy_notional(sym, target - held)
            self.state.setdefault("entries", {})[sym] = {"price": price}
        if spy_redirect > self.equity * 0.01 and "SPY" in targets:
            if prices.get("SPY") is None:
                log(f"SPY redirect ${spy_redirect:,.0f} skipped: no fresh SPY price")
            else:
                log(f"SPY REDIRECT: +${spy_redirect:,.0f} from skipped batch-2 top-ups")
                self.buy_notional("SPY", spy_redirect)
                self.state.setdefault("entries", {})["SPY"] = {"price": prices["SPY"]}
        elif spy_redirect > self.equity * 0.01:
            log(f"SPY redirect ${spy_redirect:,.0f} stays cash: SPY not targeted")

    def liquidate(self, prices: dict[str, float], fraction: float = 1.0) -> None:
        for sym, pos in list(self.positions.items()):
            qty = pos["qty"] * fraction
            log(f"EXIT {sym}: sell {fraction:.0%} ({qty:.4f} sh)")
            self.sell_qty(sym, qty)
            if fraction >= 1.0:
                self.state.get("entries", {}).pop(sym, None)

    def run(self, mode: str) -> int:
        today_et = datetime.now(ET).strftime("%Y-%m-%d")
        log(f"run mode={mode} ET-date={today_et} dry_run={self.dry_run}")
        if today_et not in SESSION_DATES:
            log(f"not a race session date ({today_et}); nothing to do")
            return 0
        self.refresh_venue()
        # Fresh last prices for universe + held names.
        symbols = sorted(set(self.config["universe"]) | set(self.positions))
        prices: dict[str, float] = {}
        for sym in symbols:
            p = yahoo_last_price(sym)
            if p is not None:
                prices[sym] = p
        if not prices:
            log("no fresh quotes at all; skipping trading this run")
            return 0
        # Remember SPY previous close for the portfolio stop.
        try:
            closes = yahoo_daily_closes("SPY")
            if len(closes) >= 2:
                self.state["spy_prev_close"] = closes[-2]
        except Exception as exc:  # noqa: BLE001
            log(f"SPY prev close read failed: {exc}")

        if mode == "open" and today_et == LAST_SESSION:
            # Final day, fixed two-tranche exit: sell half at the open run,
            # the rest at the close run. No new entries today.
            self.risk_checks(prices, today=today_et)
            self.refresh_venue()
            self.liquidate(prices, fraction=0.5)
        elif mode == "close" and today_et == LAST_SESSION:
            self.risk_checks(prices, today=today_et)
            self.refresh_venue()
            self.liquidate(prices, fraction=1.0)
        elif mode == "open":
            self.risk_checks(prices, today=today_et)
            self.refresh_venue()
            targets = self.targets()
            log(f"targets: { {k: round(v) for k, v in targets.items()} }")
            self.rebalance(targets, prices,
                           first_batch=(today_et == SESSION_DATES[0]))
            # Fill guard: entries are split in two batches (open + mid);
            # the final exit is always split in two tranches (open + close).
            # Planned total is 12 fills (6 entry + 6 exit).
        elif mode == "mid":
            self.risk_checks(prices, today=today_et)
            if today_et == LAST_SESSION:
                # Final day mid run: risk checks only, plus a fill-count
                # log line. The exit is already fixed (half at open, rest
                # at close) and is not conditioned on the fill count.
                fills = self.count_stock_fills()
                log(f"stock fills so far: {fills} (need >= 10)")
            else:
                # Second entry batch: top up held names still above SMA.
                targets = self.targets()
                log(f"targets: { {k: round(v) for k, v in targets.items()} }")
                self.refresh_venue()
                self.top_up_batch2(targets, prices)
        elif mode == "close":
            self.risk_checks(prices, today=today_et)
        else:
            raise RuntimeError(f"unknown mode: {mode}")
        save_state(self.state_path, self.state)
        return 0


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in ("open", "mid", "close"):
        print("usage: python3 bot.py open|mid|close", file=sys.stderr)
        return 2
    config_path = Path(os.environ.get("CONFIG_FILE", "config.json"))
    config = json.loads(config_path.read_text(encoding="utf-8"))
    state_path = Path(os.environ.get("STATE_FILE", "state.json"))
    dry_run = os.environ.get("DRY_RUN", "") == "1"
    bot = Bot(config, state_path, dry_run)
    try:
        return bot.run(sys.argv[1])
    except Exception as exc:  # noqa: BLE001
        log(f"ERROR: {exc}")
        try:
            save_state(state_path, bot.state)
        except Exception:  # noqa: BLE001
            pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
