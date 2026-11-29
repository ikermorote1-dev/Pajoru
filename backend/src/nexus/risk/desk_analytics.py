"""Account analytics for the Desk: everything computed from one read of a MyFundedPerps account.

All figures come from the account, its effective rules and its fills (one shared, budget-paced load):

* summary: equity against the start and against the start of the day, closed trades, win rate, hold time;
* fill activity: fills per market and side in hourly buckets over the last 24 hours;
* recent fills: the latest executions, classed as open, add, reduce, close or flip from the position after;
* market ranking: each market's result per trade in R with its t-statistic, best first;
* edge drift: a local-level Kalman filter on the sequence of R results (is the edge changing?);
* exposure: net long and short notional through time, rebuilt from the fills;
* pass path: the risk policy's chance of passing evaluated at the equity after each closed trade.
"""

from __future__ import annotations

import math
from collections import defaultdict
from statistics import median
from typing import Any

from nexus.core.epistemics import MethodCard, Status, register
from nexus.risk.mfp_history import AccountData, RoundTrip, trades_per_day

DESK = register(
    MethodCard(
        id="risk.desk_analytics",
        name="Account analytics for the Desk",
        system="risk_intelligence",
        status=Status.CALCULATED,
        summary="Summary, fill activity, recent fills, per-market results, a Kalman filter on R and the net "
        "exposure path, all computed from one read of the account's fills; the pass path evaluates the risk "
        "policy's value function at the equity after each closed trade.",
        assumptions=(
            "R is the trade's net result divided by the planned risk (its stop) or by the average loss.",
            "The Kalman filter treats the expected R as a slowly drifting level observed with noise.",
        ),
        limitations=(
            "Fills older than the last read page (2,000 fills) are not included.",
            "The pass path assumes the edge measured on all past trades held at every point (look-ahead in the "
            "edge, not in the equity); it describes position, not what could have been known then.",
        ),
        references=("Harvey (1989), Forecasting, Structural Time Series Models and the Kalman Filter",),
    )
)

GRID_HOURS = 24
GRID_MARKETS = 6
RECENT = 12


def _fill_time(f: dict[str, Any]) -> int:
    return int(f.get("settled_at") or f.get("requested_at") or 0)


def summary(data: AccountData) -> dict[str, Any]:
    account, params, trades = data.account, data.params, data.trades
    risk = account.get("risk") or {}
    start = float(account["starting_balance"])
    equity = risk.get("equity")
    floor = risk.get("daily_loss_floor")
    day_start = float(floor) + params.daily_loss_pct * start if (floor is not None and params.daily_loss_pct) else None
    wins = [t for t in trades if t.net > 0]
    margin = risk.get("margin_used")
    return {
        "start": start,
        "equity": equity,
        "all_time_pnl": None if equity is None else float(equity) - start,
        "today_pnl": None if (equity is None or day_start is None) else float(equity) - day_start,
        "trades": len(trades),
        "wins": len(wins),
        "losses": len(trades) - len(wins),
        "win_rate": len(wins) / len(trades) if trades else None,
        "avg_hold_hours": sum(t.hours for t in trades) / len(trades) if trades else None,
        "trades_per_day": trades_per_day(trades),
        "margin_in_use": None if (margin is None or not equity) else float(margin) / float(equity),
        "remaining_profit_equity": risk.get("remaining_profit_equity"),
        "marks_complete": risk.get("marks_complete"),
    }


def fill_grid(fills: list[dict[str, Any]], now_ms: int) -> dict[str, Any]:
    """Fills per (market, side) in hourly buckets, oldest bucket first, over the last 24 hours."""
    lo = now_ms - GRID_HOURS * 3_600_000
    recent = [f for f in fills if _fill_time(f) >= lo]
    by_market: dict[str, int] = defaultdict(int)
    for f in recent:
        by_market[str(f.get("symbol"))] += 1
    markets = sorted(by_market, key=lambda m: -by_market[m])[:GRID_MARKETS]
    rows = []
    for m in markets:
        for side in ("buy", "sell"):
            counts = [0] * GRID_HOURS
            for f in recent:
                if str(f.get("symbol")) == m and f.get("side") == side:
                    counts[min(GRID_HOURS - 1, (_fill_time(f) - lo) // 3_600_000)] += 1
            rows.append({"market": m, "side": side, "counts": counts})
    notionals = [float(f["notional"]) for f in recent if f.get("notional") is not None]
    return {
        "hours": GRID_HOURS,
        "start_ms": lo,
        "rows": rows,
        "fills": len(recent),
        "per_hour": len(recent) / GRID_HOURS,
        "median_notional": median(notionals) if notionals else None,
        "both_sides_share": (
            sum(1 for m in markets if {f.get("side") for f in recent if str(f.get("symbol")) == m} >= {"buy", "sell"})
            / len(markets)
            if markets
            else None
        ),
    }


def recent_fills(fills: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The latest fills, newest first, with what each one did to the position."""
    ordered = sorted(fills, key=_fill_time)
    held: dict[str, float] = defaultdict(float)
    out = []
    for f in ordered:
        m = str(f.get("market_id") or f.get("symbol"))
        before = held[m]
        after_size = float(f.get("position_size_after") or 0.0)
        side_after = f.get("position_side_after")
        after = after_size if side_after == "long" else -after_size if side_after == "short" else 0.0
        held[m] = after
        if before == 0:
            action = "open"
        elif after == 0:
            action = "close"
        elif before * after < 0:
            action = "flip"
        elif abs(after) > abs(before):
            action = "add"
        else:
            action = "reduce"
        out.append(
            {
                "time": _fill_time(f),
                "symbol": f.get("symbol"),
                "side": f.get("side"),
                "size": f.get("size"),
                "price": f.get("fill_price") or f.get("price"),
                "notional": f.get("notional"),
                "realized_pnl": f.get("realized_pnl"),
                "fee": f.get("fee"),
                "action": action,
                "exit": f.get("bracket_role") or (f.get("type") if f.get("reduce_only") else None),
            }
        )
    return out[::-1][:RECENT]


def market_rank(trades: list[RoundTrip]) -> list[dict[str, Any]]:
    """Per-market results in R, ranked by t-statistic (mean R over its standard error)."""
    groups: dict[str, list[RoundTrip]] = defaultdict(list)
    for t in trades:
        groups[t.market].append(t)
    rows: list[dict[str, Any]] = []
    for market, ts in groups.items():
        rs = [float(t.r) for t in ts if t.r is not None]
        n = len(rs)
        mean = sum(rs) / n if n else None
        sd = math.sqrt(sum((r - mean) ** 2 for r in rs) / (n - 1)) if n > 1 and mean is not None else None
        # a t-statistic on fewer than 5 trades says nothing; those markets rank after, by net result
        t_stat = mean / (sd / math.sqrt(n)) if (n >= 5 and mean is not None and sd and sd > 0) else None
        rows.append(
            {
                "market": market,
                "trades": len(ts),
                "win_rate": sum(1 for t in ts if t.net > 0) / len(ts),
                "mean_r": mean,
                "t": t_stat,
                "net": sum(t.net for t in ts),
            }
        )
    rows.sort(key=lambda r: (r["t"] is None, -float(r["t"] or 0.0), -float(r["net"])))
    return rows


def edge_filter(trades: list[RoundTrip]) -> dict[str, Any] | None:
    """Local-level Kalman filter on R: R_k = mu_k + e_k, mu_k = mu_{k-1} + w_k.

    The observation variance is the sample variance of R; the level moves with a variance of 2 % of it per
    trade, so about 50 trades carry most of the weight. The prior is a zero edge with the sample variance.
    """
    rs = [float(t.r) for t in sorted(trades, key=lambda t: t.closed_at) if t.r is not None]
    if len(rs) < 5:
        return None
    mean = sum(rs) / len(rs)
    obs_var = max(1e-6, sum((r - mean) ** 2 for r in rs) / (len(rs) - 1))
    q = 0.02 * obs_var
    mu, p = 0.0, obs_var
    rows = []
    for k, r in enumerate(rs):
        p += q
        gain = p / (p + obs_var)
        innovation = r - mu
        mu += gain * innovation
        p *= 1 - gain
        rows.append({"k": k + 1, "r": r, "level": mu, "sd": math.sqrt(p), "innovation": innovation})
    last = rows[-1]
    z = last["level"] / last["sd"] if last["sd"] > 0 else 0.0
    return {
        "rows": rows,
        "level": last["level"],
        "sd": last["sd"],
        "p_positive": 0.5 * (1 + math.erf(z / math.sqrt(2))),
        "obs_sd": math.sqrt(obs_var),
    }


def exposure_path(fills: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Net, long and short notional after each fill (position size after the fill times its price)."""
    held: dict[str, float] = {}
    out = []
    for f in sorted(fills, key=_fill_time):
        price = float(f.get("fill_price") or f.get("price") or 0.0)
        size = float(f.get("position_size_after") or 0.0)
        side = f.get("position_side_after")
        held[str(f.get("market_id") or f.get("symbol"))] = (
            size * price if side == "long" else -size * price if side == "short" else 0.0
        )
        long_ = sum(v for v in held.values() if v > 0)
        short = -sum(v for v in held.values() if v < 0)
        out.append({"time": _fill_time(f), "net": long_ - short, "long": long_, "short": short})
    return out


def pass_path(data: AccountData, *, days: int = 30, n_paths: int = 4000) -> dict[str, Any]:
    """The risk policy's chance of passing, at the equity after each closed trade (30 days left each time)."""
    from nexus.risk import sizing

    rs = [float(t.r) for t in data.trades if t.r is not None]
    params = data.params
    if len(rs) < sizing.MIN_OWN_TRADES:
        return {"available": False, "reason": f"needs {sizing.MIN_OWN_TRADES} closed trades with R ({len(rs)} so far)"}
    if params.profit_target_pct is None or params.drawdown_type != "static" or params.min_trading_days:
        return {"available": False, "reason": "the risk policy supports static drawdowns without minimum days"}
    tpd = int(min(10, max(1, round(trades_per_day(data.trades) or 3))))
    outcomes = sizing.outcomes_from_r(rs)
    sol = sizing.solve(params, outcomes, fee_per_risk=0.0, trades_per_day=tpd, days=days, with_fixed=False)
    start = float(data.account["starting_balance"])
    equity = start
    points = []
    for t in sorted(data.trades, key=lambda t: t.closed_at):
        equity += t.net
        x = (equity - start) / start
        i = round(x / sol.h + sol.down)
        value = 0.0 if i <= 0 else 1.0 if i >= sol.n else float(sol.start_value[0, i])
        risk = None if i <= 0 or i >= sol.n else float(sol.actions[sol.start_policy[0, i]])
        points.append({"time": t.closed_at, "equity_rel": x, "p_pass": value, "policy_risk": risk})
    return {"available": True, "days": days, "trades_per_day": tpd, "points": points, "n_paths": n_paths}


def desk_analytics(data: AccountData, *, now_ms: int) -> dict[str, Any]:
    return {
        "method_id": DESK.id,
        "summary": summary(data),
        "fill_grid": fill_grid(data.fills, now_ms),
        "recent_fills": recent_fills(data.fills),
        "market_rank": market_rank(data.trades),
        "edge_filter": edge_filter(data.trades),
        "exposure": exposure_path(data.fills),
        "pass_path": pass_path(data),
        "fills_read": len(data.fills),
    }
