#!/usr/bin/env python3
"""Historical test of the exact rules of ``mfp_bot.py`` on 15-minute bars.

Per market: EMA(20)/EMA(50) crossover on a closed bar -> entry at the next bar's open; stop 1.5 x ATR(14),
target 2 x stop; if a bar touches both, the stop is assumed first (conservative); a gap through the stop
fills at the open. Costs: 0.03 % commission per fill, 1 bp entry slippage, 2 bp stop slippage, swap 0.03 %
of notional per day charged hourly (MyFundedPerps crypto rates).

Portfolio: the bot's sizing and risk guard (0.25 % of equity per trade, at most 8 positions, worst-case
losses of open trades within the daily budget above the 40 % reserve) under the sandbox
account's rules: profit target 8 %, daily loss 4 % of starting balance from start-of-day equity (reset at
midnight New York), static drawdown 6 %. A new evaluation starts on the first day of every month.

Not modelled: the live bot's emergency close-all when equity nears the reserve. Here the bot only stops
opening for the rest of the day and open trades run to their stop or target, so the results are more
pessimistic than the live bot (a run can end as fail_daily where the live bot would have flattened first).

Usage: python backtest_mfp_bot.py  (reads the Pajoru database at var/bt/bt.db)
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import numpy as np

from nexus.config import Settings
from nexus.data.registry import load_bars
from nexus.db.models import Series
from nexus.services import Services

FEE = 0.0003
ENTRY_SLIP = 0.0001
STOP_SLIP = 0.0002
SIZING_BUFFER = (2 * 3 + 10) / 1e4  # the bot's per-unit cost allowance (fees + stop slippage)
SWAP_PER_HOUR = 0.0003 / 24
NY = ZoneInfo("America/New_York")
H = 3_600_000


def ema(x: np.ndarray, n: int) -> np.ndarray:
    out = np.empty_like(x)
    k = 2 / (n + 1)
    out[0] = x[0]
    for i in range(1, len(x)):
        out[i] = out[i - 1] + k * (x[i] - out[i - 1])
    return out


@dataclass
class Trade:
    market: str
    side: int
    entry_ts: int
    exit_ts: int
    entry: float
    exit: float
    stop_dist: float
    r: float  # P&L in units of the risk budget the bot would allocate
    exit_bar: int
    entry_bar: int


def market_trades(
    name: str, ts: np.ndarray, o: np.ndarray, h: np.ndarray, lo: np.ndarray, c: np.ndarray
) -> list[Trade]:
    fast, slow = ema(c, 20), ema(c, 50)
    prev_c = np.r_[c[0], c[:-1]]
    tr = np.maximum.reduce([h - lo, np.abs(h - prev_c), np.abs(lo - prev_c)])
    atr = np.convolve(tr, np.ones(14) / 14, mode="full")[: len(tr)]
    gap = fast - slow
    trades: list[Trade] = []
    i, n = 60, len(c)
    while i < n - 2:
        side = 1 if gap[i] > 0 >= gap[i - 1] else -1 if gap[i] < 0 <= gap[i - 1] else 0
        if side == 0 or not atr[i] > 0:
            i += 1
            continue
        e = i + 1
        entry = o[e] * (1 + side * ENTRY_SLIP)
        sd = 1.5 * atr[i]
        stop, target = entry - side * sd, entry + side * 2 * sd
        per_unit_budget = sd + entry * SIZING_BUFFER
        exit_px, j = None, e
        while j < n:
            hit_stop = lo[j] <= stop if side > 0 else h[j] >= stop
            hit_tp = h[j] >= target if side > 0 else lo[j] <= target
            if hit_stop:
                base = min(stop, o[j]) if side > 0 else max(stop, o[j]) if j > e else stop
                exit_px = base * (1 - side * STOP_SLIP)
                break
            if hit_tp:
                exit_px = target
                break
            j += 1
        if exit_px is None:
            break
        hours = max(0, (ts[j] - ts[e]) // H)
        pnl = side * (exit_px - entry) - FEE * (entry + exit_px) - SWAP_PER_HOUR * hours * entry
        trades.append(Trade(name, side, int(ts[e]), int(ts[j]), entry, exit_px, sd, pnl / per_unit_budget, j, e))
        i = j + 1
    return trades


def summarise(rs: np.ndarray) -> dict:
    if len(rs) == 0:
        return {"trades": 0}
    rng = np.random.default_rng(0)
    boots = rng.choice(rs, size=(2000, len(rs)), replace=True).mean(axis=1)
    return {
        "trades": len(rs),
        "win_rate": round(float((rs > 0).mean()), 3),
        "mean_R": round(float(rs.mean()), 4),
        "ci95_mean_R": [round(float(np.quantile(boots, 0.025)), 4), round(float(np.quantile(boots, 0.975)), 4)],
        "t_stat": round(float(rs.mean() / (rs.std(ddof=1) / math.sqrt(len(rs)))), 2) if len(rs) > 1 else None,
        "total_R": round(float(rs.sum()), 1),
    }


def ny_day(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=UTC).astimezone(NY).date().isoformat()


def challenge(trades: list[Trade], start_ms: int, end_ms: int) -> dict:
    """Portfolio run of the bot's guard from start_ms: pass / fail(daily|drawdown) / unresolved."""
    start_bal, target, dd_floor = 100_000.0, 108_000.0, 94_000.0
    daily_limit, reserve, safety = 4_000.0, 1_600.0, 120.0
    cand = sorted((t for t in trades if t.entry_ts >= start_ms and t.entry_ts < end_ms), key=lambda t: t.entry_ts)
    equity, day, day_start, halted = start_bal, ny_day(start_ms), start_bal, None
    open_: list[tuple[Trade, float, float]] = []  # (trade, risk_usd, size_in_R_units)
    events: list[tuple[int, int, object]] = [(t.entry_ts, 1, t) for t in cand]
    events.sort(key=lambda x: (x[0], x[1]))
    pending_exits: list[tuple[int, Trade, float]] = []
    taken = 0
    # a final sentinel settles the trades still open after the last entry (they exit at their recorded bar)
    events.append((max((p.exit_ts for p in cand), default=end_ms) + 1, 2, None))
    for ts, _, t in events:
        # settle exits up to now
        for ex in sorted([p for p in pending_exits if p[0] <= ts], key=lambda p: p[0]):
            pending_exits.remove(ex)
            _, tr, risk_usd = ex
            d = ny_day(ex[0])
            if d != day:
                day, day_start, halted = d, equity, None if halted != d else halted
            equity += tr.r * risk_usd
            open_ = [o for o in open_ if o[0] is not tr]
            # worst case at the moment of a loss: touch rules
            if equity <= day_start - daily_limit:
                return {"result": "fail_daily", "days": (ex[0] - start_ms) / 86_400_000, "trades": taken}
            if equity <= dd_floor:
                return {"result": "fail_drawdown", "days": (ex[0] - start_ms) / 86_400_000, "trades": taken}
            if equity >= target:
                return {"result": "pass", "days": (ex[0] - start_ms) / 86_400_000, "trades": taken}
            if equity - (day_start - daily_limit) <= reserve + safety and open_:
                halted = day  # stop opening for the rest of the day (the live bot would also close all)
        if t is None:
            break
        d = ny_day(ts)
        if d != day:
            day, day_start, halted = d, equity, None
        if halted == day or len(open_) >= 8 or any(o[0].market == t.market for o in open_):
            continue
        room = equity - (day_start - daily_limit)
        budget = min(room - reserve - safety, equity - dd_floor - reserve)
        committed = sum(o[1] for o in open_)
        risk_usd = min(0.0025 * equity, budget - committed)
        if risk_usd < 0.0005 * equity:
            continue
        open_.append((t, risk_usd, 1.0))
        pending_exits.append((t.exit_ts, t, risk_usd))
        taken += 1
    return {"result": "unresolved", "days": (end_ms - start_ms) / 86_400_000, "trades": taken}


def main() -> None:
    svc = Services.create(
        Settings(database_url="sqlite:///./var/bt/bt.db", embedded_worker=False, log_json=False), migrate=False
    )
    all_trades: list[Trade] = []
    per_market = {}
    with svc.db.session() as s:
        for ser in s.query(Series).filter(Series.kind == "ohlcv", Series.resolution == "15m").all():
            b = load_bars(s, ser.id, None, None)
            if len(b) < 500:
                continue
            tr = market_trades(ser.symbol, b.ts, b.open, b.high, b.low, b.close)
            all_trades += tr
            per_market[ser.symbol] = {**summarise(np.array([t.r for t in tr])), "from": ny_day(int(b.ts[0]))}
    svc.close()
    rs = np.array([t.r for t in all_trades])
    by_year = {}
    for y in sorted({datetime.fromtimestamp(t.entry_ts / 1000, tz=UTC).year for t in all_trades}):
        by_year[y] = summarise(
            np.array([t.r for t in all_trades if datetime.fromtimestamp(t.entry_ts / 1000, tz=UTC).year == y])
        )
    gross = np.array([t.side * (t.exit - t.entry) / (t.stop_dist + t.entry * SIZING_BUFFER) for t in all_trades])
    first = min(t.entry_ts for t in all_trades)
    last = max(t.exit_ts for t in all_trades)
    starts = []
    d = datetime.fromtimestamp(first / 1000, tz=UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    while d.timestamp() * 1000 < last - 30 * 86_400_000:
        y, m = (d.year + (d.month // 12), d.month % 12 + 1)
        d = d.replace(year=y, month=m)
        starts.append(int(d.timestamp() * 1000))
    runs = [challenge(all_trades, s0, last) for s0 in starts]
    out = {
        "all_markets": summarise(rs),
        "before_costs_mean_R": round(float(gross.mean()), 4),
        "by_year": by_year,
        "per_market": per_market,
        "challenges": {
            "starts": len(runs),
            "pass": sum(r["result"] == "pass" for r in runs),
            "fail_daily": sum(r["result"] == "fail_daily" for r in runs),
            "fail_drawdown": sum(r["result"] == "fail_drawdown" for r in runs),
            "unresolved": sum(r["result"] == "unresolved" for r in runs),
            "median_days_to_end": float(np.median([r["days"] for r in runs])) if runs else None,
            "runs": runs,
        },
    }
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
