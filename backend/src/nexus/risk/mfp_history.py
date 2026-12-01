"""A trader's real history from the MyFundedPerps API (read-only): trades, costs, rules and odds.

* Fills are read with ``GET /v1/fills`` (paginated) and grouped into **round trips**: a trade opens when
  the position in a market leaves flat and closes when it returns to flat (a flip closes one trade and
  opens the next).
* Net P&L per trade = realized P&L − commissions (from the fills). Swap is not attributed per trade by the
  API; the total of other charges (mostly swap) is reconciled from the account balance.
* R-multiples: when the opening fill carried an attached stop, risk = |entry − stop| × size (true R).
  Otherwise the caller's ``risk_amount`` is used, or — if absent — the trader's median stop distance (from
  trades that had a stop) applied to the trade's notional (a documented approximation, flagged per trade).
* The equity curve uses realized P&L at closing fills only (historical open P&L is not available), so
  intraday touches of a loss floor can be missed; the output says so.
* With at least 20 closed trades, the evaluation is simulated by resampling the trader's own R-multiples
  (costs already included, so the simulator adds none).
"""

from __future__ import annotations

import statistics
import threading
import time
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import numpy as np

from nexus.butterfly.prop_challenge import TradeModel, simulate_challenge
from nexus.core.epistemics import MethodCard, Status, register
from nexus.core.errors import ValidationFailed
from nexus.core.serialize import jsonable
from nexus.risk.mfp_api import MfpClient, rules_to_params
from nexus.risk.rules import RuleParams, evaluate

NY = ZoneInfo("America/New_York")
MAX_FILLS = 2_000  # 20 pages of 100: within one minute of a sandbox key's GET budget
MIN_TRADES_FOR_SIMULATION = 20

HISTORY = register(
    MethodCard(
        id="risk.mfp_history",
        name="Trading history from the MyFundedPerps API",
        system="risk_intelligence",
        status=Status.CALCULATED,
        summary="Fills grouped into round trips (flat → flat per market); net P&L = realized P&L − commissions; "
        "R from the attached stop when present; realized equity curve checked against the account's rules; "
        "evaluation odds simulated by resampling the trader's own R-multiples.",
        assumptions=(
            "Fills reported by the API are complete for the period returned (up to 5,000 most recent).",
            "Without an attached stop, 1 R is the supplied risk amount or the median stop distance of stopped trades.",
        ),
        limitations=(
            "Swap is not attributed per trade; total other charges are reconciled from the balance.",
            "Historical open P&L is not available, so floor touches between closing fills can be missed.",
            "Past trades describe past behaviour; the simulated odds assume future trades resemble them.",
        ),
        references=("MyFundedPerps API reference: GET /v1/fills",),
    )
)


@dataclass
class RoundTrip:
    market: str
    side: str
    opened_at: int
    closed_at: int
    entry_price: float
    size: float
    realized_pnl: float = 0.0
    fees: float = 0.0
    stop_price: float | None = None
    fills: int = 0
    r: float | None = None
    r_basis: str | None = None

    @property
    def net(self) -> float:
        return self.realized_pnl - self.fees

    @property
    def hours(self) -> float:
        return (self.closed_at - self.opened_at) / 3_600_000


@dataclass
class _Open:
    trade: RoundTrip
    side: str = field(default="flat")


def ny(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=UTC).astimezone(NY)


def fetch_fills(client: MfpClient, account_id: str, max_fills: int = MAX_FILLS) -> list[dict[str, Any]]:
    """Fills, newest first, page by page (opaque cursors, URL-encoded, never reused across endpoints).

    Paging stops early, keeping the newest fills, when the key's GET budget would be exceeded: a long
    history is then marked as truncated rather than burning the trader's request budget.
    """
    from nexus.risk.mfp_api import RateBudgetExhausted

    fills: list[dict[str, Any]] = []
    cursor: str | None = None
    _BUDGET_STOPPED.discard(account_id)
    while len(fills) < max_fills:
        query = {"account_id": account_id, "limit": 100, **({"cursor": cursor} if cursor else {})}
        try:
            page = client.get_page(f"/v1/fills?{urlencode(query)}")  # cursors are opaque: encode them
        except RateBudgetExhausted:
            if not fills:
                raise
            _BUDGET_STOPPED.add(account_id)
            break
        fills.extend(page.get("data") or [])
        cursor = page.get("next_cursor")
        if not page.get("has_more") or not cursor:
            break
    return fills


_BUDGET_STOPPED: set[str] = set()  # accounts whose last fill read stopped at the GET budget


def round_trips(fills: list[dict[str, Any]]) -> list[RoundTrip]:
    """Group filled orders into flat → flat trades per market (oldest first)."""
    done: list[RoundTrip] = []
    open_: dict[str, RoundTrip] = {}
    side_now: dict[str, str] = defaultdict(lambda: "flat")
    rows = [f for f in fills if f.get("status") == "filled" and f.get("fill_price")]
    rows.sort(key=lambda f: (f.get("settled_at") or f.get("requested_at") or 0, f.get("id", "")))
    for f in rows:
        mkt = f["market_id"]
        ts = int(f.get("settled_at") or f["requested_at"])
        after = f.get("position_side_after") or "flat"
        before = side_now[mkt]
        t = open_.get(mkt)
        if t is not None:
            t.realized_pnl += float(f.get("realized_pnl") or 0.0)
            t.fees += float(f.get("fee") or 0.0)
            t.fills += 1
            if after != before:  # back to flat, or flipped through flat
                t.closed_at = ts
                done.append(t)
                del open_[mkt]
                t = None
        if t is None and after != "flat" and (before != after or mkt not in open_):
            size_after = float(f.get("position_size_after") or f["size"])
            fresh = before == "flat"
            open_[mkt] = RoundTrip(
                market=f.get("symbol") or mkt,
                side=after,
                opened_at=ts,
                closed_at=ts,
                entry_price=float(f["fill_price"]),
                size=size_after,
                # a pure opening fill carries its own fee; on a flip the fee was booked to the closed trade
                fees=float(f.get("fee") or 0.0) if fresh else 0.0,
                stop_price=f.get("attached_stop_loss_price"),
                fills=1 if fresh else 0,
            )
        side_now[mkt] = after
    return done


def assign_r(trades: list[RoundTrip], risk_amount: float | None) -> str:
    """Set R per trade; returns the basis used for trades without an attached stop.

    Without a stop, 1 R is the caller's ``risk_amount`` if given; otherwise the median stop distance (as a
    share of entry price) of the trades that did carry a stop, applied to this trade's notional. Trade sizes
    vary a lot, so a fixed-dollar fallback such as the median loss would be meaningless.
    """
    fractions = [
        abs(t.entry_price - float(t.stop_price)) / t.entry_price
        for t in trades
        if t.stop_price and t.entry_price > 0 and abs(t.entry_price - float(t.stop_price)) > 0
    ]
    stop_frac = statistics.median(fractions) if len(fractions) >= 3 else None
    basis = "risk_amount" if risk_amount else "median_stop_distance" if stop_frac else "none"
    for t in trades:
        if t.stop_price:
            risk = abs(t.entry_price - float(t.stop_price)) * t.size
            if risk > 0:
                t.r, t.r_basis = t.net / risk, "attached_stop"
                continue
        if risk_amount:
            t.r, t.r_basis = t.net / risk_amount, basis
        elif stop_frac:
            t.r, t.r_basis = t.net / (stop_frac * t.entry_price * t.size), basis
    return basis


def _group(trades: list[RoundTrip], key: Any) -> list[dict[str, Any]]:
    groups: dict[Any, list[RoundTrip]] = defaultdict(list)
    for t in trades:
        groups[key(t)].append(t)
    out = []
    for k, ts in sorted(groups.items(), key=lambda kv: str(kv[0])):
        nets = [t.net for t in ts]
        out.append(
            {
                "key": k,
                "trades": len(ts),
                "net": round(sum(nets), 2),
                "win_rate": round(sum(n > 0 for n in nets) / len(ts), 3),
            }
        )
    return out


def stats(trades: list[RoundTrip]) -> dict[str, Any]:
    nets = np.array([t.net for t in trades])
    wins, losses = nets[nets > 0], nets[nets < 0]
    rs = np.array([t.r for t in trades if t.r is not None])
    out: dict[str, Any] = {
        "trades": len(trades),
        "win_rate": round(float((nets > 0).mean()), 3) if len(nets) else None,
        "net_pnl": round(float(nets.sum()), 2),
        "avg_win": round(float(wins.mean()), 2) if len(wins) else None,
        "avg_loss": round(float(losses.mean()), 2) if len(losses) else None,
        "profit_factor": round(float(wins.sum() / -losses.sum()), 3) if len(losses) and losses.sum() < 0 else None,
        "expectancy_usd": round(float(nets.mean()), 2) if len(nets) else None,
        "fees": round(sum(t.fees for t in trades), 2),
        "gross_pnl": round(sum(t.realized_pnl for t in trades), 2),
        "median_hold_hours": round(statistics.median([t.hours for t in trades]), 2) if trades else None,
        "r_trades": len(rs),
        "mean_r": round(float(rs.mean()), 3) if len(rs) else None,
    }
    if len(rs) >= 5:
        boots = np.random.default_rng(0).choice(rs, size=(2000, len(rs)), replace=True).mean(axis=1)
        out["mean_r_ci95"] = [round(float(np.quantile(boots, 0.025)), 3), round(float(np.quantile(boots, 0.975)), 3)]
    return out


def default_account_id(client: MfpClient, account_id: str | None) -> str | None:
    """The given account, else the key's first active account (else its first account)."""
    if account_id is not None:
        return account_id
    accounts = client.accounts()
    active = [a for a in accounts if a.get("status") == "active"] or accounts
    return str(active[0]["id"]) if active else None


@dataclass
class AccountData:
    """Everything read for one account: the account, its rules, the raw fills and the rebuilt trades."""

    account: dict[str, Any]
    params: RuleParams
    fills: list[dict[str, Any]]
    trades: list[RoundTrip]
    r_basis: str


ACCOUNT_CACHE_S = 30.0
_ACCOUNT_CACHE: dict[tuple[str, str | None], tuple[float, AccountData]] = {}
_ACCOUNT_CACHE_LOCK = threading.Lock()


def load_account(client: MfpClient, account_id: str | None = None, *, risk_amount: float | None = None) -> AccountData:
    """Account, effective rules and fills, shared for 30 s by every feature that reads the same account.

    The history, pass map, trader card and risk policy all need the same reads; the short cache keeps one
    visit to several pages from spending the key's GET budget several times (Errors and Rate Limits).
    """
    cache_key = (client.key_id, account_id)
    now = time.monotonic()
    with _ACCOUNT_CACHE_LOCK:
        for k in [k for k, (t, _) in _ACCOUNT_CACHE.items() if now - t > ACCOUNT_CACHE_S]:
            del _ACCOUNT_CACHE[k]
        hit = _ACCOUNT_CACHE.get(cache_key)
    if hit is not None:
        cached = hit[1]
        trades = round_trips(cached.fills)
        return AccountData(cached.account, cached.params, cached.fills, trades, assign_r(trades, risk_amount))
    resolved = default_account_id(client, account_id)
    if resolved is None:
        raise ValidationFailed("this key reaches no account")
    account = client.account(resolved)
    params = rules_to_params(account, client.policy(resolved))
    fills = fetch_fills(client, resolved)
    trades = round_trips(fills)
    data = AccountData(account, params, fills, trades, assign_r(trades, risk_amount))
    with _ACCOUNT_CACHE_LOCK:
        _ACCOUNT_CACHE[cache_key] = (time.monotonic(), data)
    return data


def reset_account_cache() -> None:
    with _ACCOUNT_CACHE_LOCK:
        _ACCOUNT_CACHE.clear()


def trades_per_day(trades: list[RoundTrip]) -> float | None:
    """Trades per New York day with at least one trade (the simulator treats every day as a trading day)."""
    if not trades:
        return None
    return min(100.0, len(trades) / max(1, len({ny(t.opened_at).date() for t in trades})))


def trade_sample(
    client: MfpClient, account_id: str | None = None, *, risk_amount: float | None = None
) -> dict[str, Any]:
    """R-multiples (net of commissions), trading frequency and rules of one account, for the Pass Map."""
    data = load_account(client, account_id, risk_amount=risk_amount)
    return {
        "account_number": data.account.get("account_number"),
        "params": data.params,
        "r_multiples": [float(t.r) for t in data.trades if t.r is not None],
        "trades": len(data.trades),
        "trades_per_day": trades_per_day(data.trades),
        "r_basis_without_stop": data.r_basis,
    }


def history(
    client: MfpClient, account_id: str | None = None, *, risk_amount: float | None = None, seed: int = 1
) -> dict[str, Any]:
    resolved = default_account_id(client, account_id)
    if resolved is None:
        return {"accounts": 0, "message": "this key reaches no account"}
    return summarise_account(load_account(client, resolved, risk_amount=risk_amount), seed=seed)


def _discipline(trades: list[RoundTrip]) -> dict[str, Any]:
    from nexus.risk.discipline import discipline

    return discipline(trades)


def summarise_account(data: AccountData, *, seed: int = 1) -> dict[str, Any]:
    account, params, fills, trades, basis = data.account, data.params, data.fills, data.trades, data.r_basis
    start = float(account["starting_balance"])

    # realized equity curve at closing fills
    closes = sorted(trades, key=lambda t: t.closed_at)
    ts = np.array(
        [closes[0].opened_at if closes else int(account.get("created_at") or 0)] + [t.closed_at for t in closes],
        dtype=np.int64,
    )
    eq = start + np.r_[0.0, np.cumsum([t.net for t in closes])]
    balance = account.get("balance")
    other = float(balance if balance is not None else start) - float(eq[-1])  # swap and other charges not in fills
    compliance = None
    if len(ts) >= 2:
        ev = evaluate(params, ts, eq)
        daily_floor, dd_floor = ev.floors["daily_loss"], ev.floors["max_drawdown"]
        to_daily = eq - daily_floor if params.daily_loss_pct else None
        compliance = {
            "status": ev.status,
            "breaches": [asdict(b) for b in ev.breaches],
            "closest_to_daily_floor": round(float(np.min(to_daily)), 2) if to_daily is not None else None,
            "closest_to_drawdown_floor": round(float(np.min(eq - dd_floor)), 2),
            "trading_days": ev.trading_days,
        }
    peak = np.maximum.accumulate(eq)

    simulation: dict[str, Any] | None = None
    rs = tuple(float(t.r) for t in trades if t.r is not None)
    if len(rs) >= MIN_TRADES_FOR_SIMULATION:
        sim_params = RuleParams(**{**params.model_dump(), "commission_rate_per_fill": 0.0, "swap_rate_per_day": 0.0})
        model = TradeModel(kind="empirical", r_multiples=rs, trades_per_day=trades_per_day(trades) or 1.0)
        grid = [0.0025, 0.005, 0.0075, 0.01, 0.015, 0.02]
        levels = simulate_challenge(sim_params, model, grid, n_paths=3000, max_days=60, seed=seed)
        best = max(levels, key=lambda o: o.p_pass)
        simulation = {
            "status": "simulated",
            "levels": [jsonable(o) for o in levels],
            "best_risk_per_trade": best.risk_per_trade,
            "best_p_pass": best.p_pass,
            "trades_per_day": round(model.trades_per_day, 2),
            "note": "Your own R-multiples resampled (commissions already included); swap reconciled separately.",
        }
    return {
        "status": "calculated",
        "account": {
            "id": account["id"],
            "account_number": account.get("account_number"),
            "starting_balance": start,
            "balance": account.get("balance"),
            "stage": account.get("stage"),
            "status": account.get("status"),
        },
        "rules": params.model_dump(),
        "fills_read": len(fills),
        "truncated": len(fills) >= MAX_FILLS or str(data.account.get("id")) in _BUDGET_STOPPED,
        "summary": stats(trades),
        "r_basis_without_stop": basis,
        "other_charges": round(other, 2),
        "equity": [[int(a), round(float(b), 2)] for a, b in zip(ts, eq, strict=True)],
        "max_drawdown_realized": round(float(np.max(peak - eq)), 2) if len(eq) else 0.0,
        "compliance": compliance,
        "by_market": _group(trades, lambda t: t.market),
        "by_side": _group(trades, lambda t: t.side),
        "by_hour_ny": _group(trades, lambda t: ny(t.opened_at).hour),
        "by_weekday": _group(trades, lambda t: ny(t.opened_at).strftime("%a")),
        "trades": [
            {**{k: v for k, v in asdict(t).items()}, "net": round(t.net, 2), "hours": round(t.hours, 2)}
            for t in sorted(trades, key=lambda t: t.closed_at, reverse=True)[:200]
        ],
        "simulation": simulation,
        "discipline": _discipline(trades),
        "simulation_needs": None
        if simulation
        else f"at least {MIN_TRADES_FOR_SIMULATION} closed trades with an R value",
        "limitations": list(HISTORY.limitations),
    }
