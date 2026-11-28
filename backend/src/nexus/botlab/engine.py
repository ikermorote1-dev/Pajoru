"""Bot Lab engine: honest backtests of rule-based bots with bracket exits and prop-firm costs.

Execution model (identical to a bot that acts when a bar closes):
* a signal on a **closed** bar i enters at the open of bar i+1 (plus entry slippage);
* stop = ``stop_atr`` × ATR(``atr_period``) from the entry, target = ``target_r`` × that distance;
* when one bar touches both, the **stop is assumed first** (conservative); a gap through the stop fills at
  the open, then stop slippage applies; ``max_hold_bars`` closes at that bar's close;
* costs: commission per fill on both fills, swap per day charged on every whole hour held.
R = net P&L per unit ÷ stop distance (gross R is reported too, to show what costs take).

Selection honesty: with a parameter grid, the best combination is chosen on the **training** period only
(first ``train_frac`` of the timeline) and judged on the later **test** period it never saw. The Deflated
Sharpe Ratio of the chosen combination accounts for the number of combinations tried.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from nexus.core.bars import Bars, FloatArray, IntArray
from nexus.core.errors import ValidationFailed
from nexus.quant.stats import deflated_sharpe

STRATEGIES: dict[str, dict[str, Any]] = {
    "ema_cross": {
        "label": "EMA crossover (trend)",
        "params": {"fast": [20], "slow": [50]},
        "doc": "Long when the fast EMA crosses above the slow EMA, short when it crosses below.",
    },
    "breakout": {
        "label": "Donchian breakout (trend)",
        "params": {"lookback": [20]},
        "doc": "Long when the close exceeds the highest high of the previous N bars, short below the lowest low.",
    },
    "rsi_reversion": {
        "label": "RSI reversion (mean reversion)",
        "params": {"period": [14], "lower": [30], "upper": [70]},
        "doc": "Long when RSI crosses back above the lower band, short when it crosses back below the upper band.",
    },
}

MFP_CRYPTO_COSTS = {
    "commission_per_fill": 0.0003,
    "entry_slippage_bps": 1.0,
    "stop_slippage_bps": 2.0,
    "swap_per_day": 0.0003,
}
MAX_COMBOS = 36


@dataclass(frozen=True)
class Exits:
    stop_atr: float = 1.5
    target_r: float = 2.0
    atr_period: int = 14
    max_hold_bars: int | None = None


@dataclass(frozen=True)
class Costs:
    commission_per_fill: float = 0.0003
    entry_slippage_bps: float = 1.0
    stop_slippage_bps: float = 2.0
    swap_per_day: float = 0.0003


@dataclass(frozen=True)
class Trade:
    market: str
    side: int
    entry_ts: int
    exit_ts: int
    entry: float
    exit: float
    stop_dist: float
    r: float
    gross_r: float
    exit_reason: str


# --------------------------------------------------------------------------- indicators (causal)
def ema(x: FloatArray, n: int) -> FloatArray:
    out = np.empty_like(x)
    k = 2 / (n + 1)
    out[0] = x[0]
    for i in range(1, len(x)):
        out[i] = out[i - 1] + k * (x[i] - out[i - 1])
    return out


def atr(h: FloatArray, lo: FloatArray, c: FloatArray, n: int) -> FloatArray:
    prev = np.r_[c[0], c[:-1]]
    tr = np.maximum.reduce([h - lo, np.abs(h - prev), np.abs(lo - prev)])
    out = np.full(len(c), np.nan)
    if len(tr) >= n:
        cs = np.cumsum(tr)
        out[n - 1 :] = (cs[n - 1 :] - np.r_[0.0, cs[:-n]]) / n
    return out


def rsi(c: FloatArray, n: int) -> FloatArray:
    d = np.diff(c, prepend=c[0])
    up, dn = np.clip(d, 0, None), np.clip(-d, 0, None)
    a = 1 / n
    au, ad = np.empty_like(c), np.empty_like(c)
    au[0], ad[0] = up[0], dn[0]
    for i in range(1, len(c)):
        au[i] = (1 - a) * au[i - 1] + a * up[i]
        ad[i] = (1 - a) * ad[i - 1] + a * dn[i]
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = np.where(ad > 0, au / ad, np.inf)
    return 100 - 100 / (1 + rs)


def signals(kind: str, bars: Bars, p: dict[str, float]) -> IntArray:
    """+1 / −1 on the bar where an entry condition first becomes true (uses data up to that bar only)."""
    c, h, lo = bars.close, bars.high, bars.low
    sig = np.zeros(len(c), dtype=np.int64)
    if kind == "ema_cross":
        fast, slow = int(p["fast"]), int(p["slow"])
        if fast >= slow:
            raise ValidationFailed("ema_cross needs fast < slow")
        gap = ema(c, fast) - ema(c, slow)
        sig[1:] = np.where((gap[1:] > 0) & (gap[:-1] <= 0), 1, np.where((gap[1:] < 0) & (gap[:-1] >= 0), -1, 0))
        sig[:slow] = 0
    elif kind == "breakout":
        n = int(p["lookback"])
        if n < 2:
            raise ValidationFailed("breakout needs lookback ≥ 2")
        hh = np.full(len(c), np.nan)
        ll = np.full(len(c), np.nan)
        for i in range(n, len(c)):
            hh[i], ll[i] = h[i - n : i].max(), lo[i - n : i].min()
        up, dn = c > hh, c < ll
        sig[1:] = np.where(up[1:] & ~up[:-1], 1, np.where(dn[1:] & ~dn[:-1], -1, 0))
    elif kind == "rsi_reversion":
        r = rsi(c, int(p["period"]))
        lower, upper = float(p["lower"]), float(p["upper"])
        if not 0 < lower < upper < 100:
            raise ValidationFailed("rsi_reversion needs 0 < lower < upper < 100")
        sig[1:] = np.where((r[1:] > lower) & (r[:-1] <= lower), 1, np.where((r[1:] < upper) & (r[:-1] >= upper), -1, 0))
        sig[: int(p["period"]) + 1] = 0
    else:
        raise ValidationFailed(f"unknown strategy {kind!r}", details={"available": sorted(STRATEGIES)})
    return sig


# --------------------------------------------------------------------------- execution
def backtest_market(market: str, bars: Bars, sig: IntArray, exits: Exits, costs: Costs) -> list[Trade]:
    ts, o, h, lo, c = bars.ts, bars.open, bars.high, bars.low, bars.close
    a = atr(h, lo, c, exits.atr_period)
    n = len(c)
    trades: list[Trade] = []
    i = max(exits.atr_period, 1)
    hour = 3_600_000
    while i < n - 1:
        side = int(sig[i])
        if side == 0 or not np.isfinite(a[i]) or a[i] <= 0:
            i += 1
            continue
        e = i + 1
        entry = o[e] * (1 + side * costs.entry_slippage_bps / 1e4)
        sd = exits.stop_atr * a[i]
        stop, target = entry - side * sd, entry + side * exits.target_r * sd
        last = n - 1 if exits.max_hold_bars is None else min(n - 1, e + exits.max_hold_bars - 1)
        hs, ls = h[e : last + 1], lo[e : last + 1]
        hit_stop = (ls <= stop) if side > 0 else (hs >= stop)
        hit_tp = (hs >= target) if side > 0 else (ls <= target)
        k_stop = int(np.argmax(hit_stop)) if hit_stop.any() else None
        k_tp = int(np.argmax(hit_tp)) if hit_tp.any() else None
        if k_stop is not None and (k_tp is None or k_stop <= k_tp):  # same bar: stop first
            j = e + k_stop
            base = stop if j == e else (min(stop, o[j]) if side > 0 else max(stop, o[j]))
            exit_px, reason = base * (1 - side * costs.stop_slippage_bps / 1e4), "stop"
        elif k_tp is not None:
            j, exit_px, reason = e + k_tp, target, "target"
        elif exits.max_hold_bars is not None and last < n - 1:
            j, exit_px, reason = last, c[last], "time"
        else:
            break  # still open at the end of the data: not counted
        hours = max(0, int((ts[j] - ts[e]) // hour))
        gross = side * (exit_px - entry)
        net = gross - costs.commission_per_fill * (entry + exit_px) - costs.swap_per_day / 24 * hours * entry
        trades.append(
            Trade(
                market,
                side,
                int(ts[e]),
                int(ts[j]),
                float(entry),
                float(exit_px),
                float(sd),
                float(net / sd),
                float(gross / sd),
                reason,
            )
        )
        i = j + 1
    return trades


def summarise(rs: FloatArray, seed: int = 0) -> dict[str, Any]:
    n = len(rs)
    if n == 0:
        return {"trades": 0, "mean_r": None, "ci95": None, "t_stat": None, "win_rate": None, "total_r": 0.0}
    boots = np.random.default_rng(seed).choice(rs, size=(2000, n), replace=True).mean(axis=1)
    sd = float(rs.std(ddof=1)) if n > 1 else 0.0
    return {
        "trades": int(n),
        "mean_r": round(float(rs.mean()), 4),
        "ci95": [round(float(np.quantile(boots, 0.025)), 4), round(float(np.quantile(boots, 0.975)), 4)],
        "t_stat": round(float(rs.mean() / (sd / math.sqrt(n))), 2) if sd > 0 else None,
        "win_rate": round(float((rs > 0).mean()), 3),
        "total_r": round(float(rs.sum()), 2),
    }


def _valid(kind: str, p: dict[str, float]) -> bool:
    if kind == "ema_cross":
        return 1 <= p["fast"] < p["slow"]
    if kind == "rsi_reversion":
        return int(p["period"]) >= 1 and 0 < p["lower"] < p["upper"] < 100
    return int(p.get("lookback", 2)) >= 2


def expand_grid(kind: str, grid: dict[str, list[float]] | None) -> list[dict[str, float]]:
    base = {k: v for k, v in STRATEGIES[kind]["params"].items()} if kind in STRATEGIES else {}
    merged = {**base, **(grid or {})}
    unknown = set(merged) - set(base)
    if unknown:
        raise ValidationFailed(f"unknown parameters for {kind}: {sorted(unknown)}")
    keys = sorted(merged)
    total = math.prod(len(merged[k]) for k in keys)
    if total > 50 * MAX_COMBOS:  # refuse before materialising a huge Cartesian product
        raise ValidationFailed(f"the grid must have 1–{MAX_COMBOS} combinations", details={"combinations": total})
    combos = [dict(zip(keys, vals, strict=True)) for vals in itertools.product(*(merged[k] for k in keys))]
    combos = [p for p in combos if _valid(kind, p)]  # combinations that cannot work are dropped
    if not combos or len(combos) > MAX_COMBOS:
        raise ValidationFailed(f"the grid must have 1–{MAX_COMBOS} combinations", details={"combinations": len(combos)})
    return combos


def verdict(test: dict[str, Any]) -> dict[str, str]:
    if test["trades"] < 30:
        return {"code": "too_few_trades", "text": "Fewer than 30 test trades: no conclusion is possible."}
    lo = test["ci95"][0]
    if lo > 0:
        return {"code": "edge_survived", "text": "Positive out of sample with a 95 % interval above zero after costs."}
    if test["mean_r"] > 0:
        return {"code": "inconclusive", "text": "Positive out of sample, but the 95 % interval includes zero."}
    return {"code": "no_edge", "text": "Not profitable out of sample after costs."}


def challenge_runs(
    trades: list[Trade],
    rules: dict[str, Any],
    *,
    risk_pct: float,
    max_positions: int,
    reserve_frac: float,
    start_ms: int,
    end_ms: int,
) -> dict[str, Any]:
    """Monthly evaluation starts over [start_ms, end_ms): pass / fail_daily / fail_drawdown / stalled / unresolved.

    Every trade has a stop, so open losses are bounded by the risk committed; equity is updated at exits
    (gaps beyond the stop are included through the stop-slippage model). ``stalled``: the reserve guard no
    longer leaves room for a minimum trade, so the bot stops before reaching either floor or the target.
    """
    size = float(rules["account_size"])
    target = size * (1 + rules["profit_target_pct"]) if rules.get("profit_target_pct") else math.inf
    dd_floor = size * (1 - rules["max_drawdown_pct"])
    daily_amt = size * rules["daily_loss_pct"] if rules.get("daily_loss_pct") else math.inf
    reserve = reserve_frac * (daily_amt if math.isfinite(daily_amt) else size * rules["max_drawdown_pct"])
    day_ms = 86_400_000
    ordered = sorted(trades, key=lambda t: t.entry_ts)
    outcomes: list[dict[str, Any]] = []
    s0 = start_ms
    while s0 < end_ms - 20 * day_ms:
        eq, day, day_start = size, s0 // day_ms, size
        open_: list[tuple[Trade, float]] = []
        result, last_ts, stalled = "unresolved", s0, False

        def settle(open_: list[tuple[Trade, float]], until_ts: float) -> None:
            """Apply the exits of open trades up to ``until_ts`` (in exit order), checking the rules."""
            nonlocal eq, day, day_start, last_ts, result
            for tr, risk in sorted([o for o in open_ if o[0].exit_ts <= until_ts], key=lambda o: o[0].exit_ts):
                open_.remove((tr, risk))
                if tr.exit_ts // day_ms != day:
                    day, day_start = tr.exit_ts // day_ms, eq
                eq += tr.r * risk
                last_ts = tr.exit_ts
                if eq <= day_start - daily_amt:
                    result = "fail_daily"
                elif eq <= dd_floor:
                    result = "fail_drawdown"
                elif eq >= target:
                    result = "pass"
                if result != "unresolved":
                    return

        for t in (x for x in ordered if x.entry_ts >= s0):
            settle(open_, t.entry_ts)
            if result != "unresolved":
                break
            if t.entry_ts // day_ms != day:
                day, day_start = t.entry_ts // day_ms, eq
            if len(open_) >= max_positions or any(o[0].market == t.market for o in open_):
                continue
            room = min(eq - (day_start - daily_amt), eq - dd_floor) - reserve
            free = room - sum(r for _, r in open_)
            risk = min(risk_pct / 100 * eq, free)
            if risk < 0.1 * risk_pct / 100 * eq:
                stalled = not open_
                if stalled and eq - dd_floor - reserve < 0.1 * risk_pct / 100 * eq:
                    break  # no room left above the drawdown reserve: the bot cannot trade again
                continue
            open_.append((t, risk))
            stalled = False  # a trade opened again: an earlier lack of room was temporary
        if result == "unresolved":
            settle(open_, math.inf)  # trades still open after the last entry close at their recorded exits
        if result == "unresolved" and stalled:
            result = "stalled"
        outcomes.append(
            {"start": s0, "result": result, "equity": round(eq, 2), "days": round((last_ts - s0) / day_ms, 1)}
        )
        s0 += 30 * day_ms
    counts = {
        k: sum(o["result"] == k for o in outcomes)
        for k in ("pass", "fail_daily", "fail_drawdown", "stalled", "unresolved")
    }
    return {"starts": len(outcomes), **counts, "runs": outcomes}


def run(
    data: dict[str, Bars],
    kind: str,
    grid: dict[str, list[float]] | None,
    exits: Exits,
    costs: Costs,
    *,
    train_frac: float = 0.6,
    rules: dict[str, Any] | None = None,
    risk_pct: float = 0.25,
    max_positions: int = 8,
    reserve_frac: float = 0.4,
    seed: int = 0,
) -> dict[str, Any]:
    if kind not in STRATEGIES:
        raise ValidationFailed(f"unknown strategy {kind!r}", details={"available": sorted(STRATEGIES)})
    if not 0.2 <= train_frac <= 0.9:
        raise ValidationFailed("train_frac must be in [0.2, 0.9]")
    combos = expand_grid(kind, grid)
    all_ts = np.concatenate([b.ts for b in data.values()])
    split = int(np.quantile(all_ts, train_frac))
    table = []
    by_combo: list[list[Trade]] = []
    for p in combos:
        trades = [t for m, b in data.items() for t in backtest_market(m, b, signals(kind, b, p), exits, costs)]
        by_combo.append(trades)
        tr = np.array([t.r for t in trades if t.entry_ts < split])
        te = np.array([t.r for t in trades if t.entry_ts >= split])
        table.append({"params": p, "train": summarise(tr, seed), "test": summarise(te, seed)})
    eligible = [k for k, row in enumerate(table) if row["train"]["trades"] >= 30] or list(range(len(table)))
    best = max(
        eligible, key=lambda k: table[k]["train"]["mean_r"] if table[k]["train"]["mean_r"] is not None else -math.inf
    )
    chosen = by_combo[best]
    train_r = np.array([t.r for t in chosen if t.entry_ts < split])
    test_trades = [t for t in chosen if t.entry_ts >= split]
    dsr = deflated_sharpe(train_r, n_trials=len(combos)) if len(train_r) >= 10 else None
    per_market = {m: {**summarise(np.array([t.r for t in test_trades if t.market == m]), seed)} for m in data}
    years: dict[str, list[float]] = {}
    for t in chosen:
        years.setdefault(str(np.datetime64(t.entry_ts, "ms").astype("datetime64[Y]")), []).append(t.r)
    curve, acc = [], 0.0
    for t in sorted(chosen, key=lambda t: t.exit_ts):
        acc += t.r
        curve.append([t.exit_ts, round(acc, 3)])
    step = max(1, len(curve) // 1500)
    test_summary = table[best]["test"]
    out: dict[str, Any] = {
        "strategy": kind,
        "combinations": len(combos),
        "split_ts": split,
        "chosen": table[best]["params"],
        "train": table[best]["train"],
        "test": test_summary,
        "test_gross_mean_r": round(float(np.mean([t.gross_r for t in test_trades])), 4) if test_trades else None,
        "deflated_sharpe_train": {k: round(float(v), 4) for k, v in dsr.items()} if dsr else None,
        "verdict": verdict(test_summary),
        "grid": table,
        "per_market_test": per_market,
        "by_year": {y: summarise(np.array(v), seed) for y, v in sorted(years.items())},
        "exit_reasons_test": {r: sum(t.exit_reason == r for t in test_trades) for r in ("stop", "target", "time")},
        "cumulative_r": curve[::step],
        # the test-period trades in entry order, for the Pass Map
        "test_r": [round(float(t.r), 4) for t in sorted(test_trades, key=lambda t: t.entry_ts)],
        "test_trades_per_day": round(  # capped like the Pass Map's input (at most 100 per day)
            min(100.0, len(test_trades) / max(1.0, (max(t.exit_ts for t in test_trades) - split) / 86_400_000)), 4
        )
        if test_trades
        else None,
        "test_avg_hold_hours": round(float(np.mean([(t.exit_ts - t.entry_ts) / 3_600_000 for t in test_trades])), 2)
        if test_trades
        else None,
    }
    if rules is not None and test_trades:
        out["challenge_test"] = challenge_runs(
            test_trades,
            rules,
            risk_pct=risk_pct,
            max_positions=max_positions,
            reserve_frac=reserve_frac,
            start_ms=split,
            end_ms=int(max(t.exit_ts for t in test_trades)),
        )
    return out
