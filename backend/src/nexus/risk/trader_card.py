"""Trader Card: a one-page, shareable summary of an account read through the MyFundedPerps API.

Everything on the card is computed by this server from the account's fills (GET requests only):
* observed / calculated: trades, win rate, payoff, net result, commissions, other charges, how close the
  realized equity came to each loss floor, best and worst market and New York hour;
* estimated: the result per trade with a bootstrap 95 % interval, and a verdict that only calls an edge
  positive or negative when the interval excludes zero;
* simulated: the chance of passing under the account's own rules (Pass Map engine, the trader's own trades
  resampled), with the position on a small Pass Map and its bootstrap cloud.

The fingerprint is the SHA-256 of the fills as read, in canonical JSON. Re-reading the same fills gives the
same hash. It is a reproducibility check, not a proof of authenticity: whoever runs the server computes it.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from nexus import __version__
from nexus.core.epistemics import MethodCard, Status, register
from nexus.core.hashing import hash_object
from nexus.core.timeutil import now_ms
from nexus.risk.mfp_api import MfpClient
from nexus.risk.mfp_history import AccountData, load_account, ny, summarise_account, trades_per_day
from nexus.risk.pass_map import MIN_TRADES_FOR_POSITION, pass_map

CARD = register(
    MethodCard(
        id="risk.trader_card",
        name="Trader Card (shareable account summary from the MyFundedPerps API)",
        system="risk_intelligence",
        status=Status.CALCULATED,
        summary="Trades rebuilt from the account's fills; result per trade with a bootstrap 95 % interval; "
        "distance of the realized equity to each loss floor; chance of passing under the account's own rules "
        "from the trader's own trades (Pass Map engine); SHA-256 fingerprint of the fills read.",
        assumptions=(
            "Each trade's result is its realized P&L minus commissions; swap is reconciled from the balance and "
            "shown separately.",
            "On the map, 1 unit is the trader's average losing trade in dollars.",
        ),
        limitations=(
            "Sandbox accounts trade a simulated balance; the card says so and is not evidence of funded results.",
            "Open P&L between fills is not available, so floor touches between closing fills can be missed.",
            "Past trades do not predict future ones; the odds are simulations under stated assumptions.",
            "The fingerprint shows the card matches a set of fills; it cannot prove who computed it.",
        ),
        references=("Efron & Tibshirani (1993), An Introduction to the Bootstrap",),
    )
)

MIN_TRADES_FOR_VERDICT = 20
MIN_RISK, MAX_RISK = 0.0005, 0.1  # average loss per trade as a share of the account that the Pass Map covers
CARD_WIN_RATES: tuple[float, ...] = tuple(round(0.2 + 0.05 * i, 2) for i in range(13))  # 20 % … 80 %
CARD_PAYOFFS: tuple[float, ...] = tuple(round(0.5 + 0.5 * i, 2) for i in range(8))  # 0.5 … 4.0
CLOUD_POINTS = 120


def mask_account_number(number: str | None) -> str | None:
    if not number:
        return number
    head, _, tail = number.rpartition("-")
    # never show the whole number: a short last segment keeps at most half of its characters
    keep = tail[-4:] if len(tail) > 4 else tail[len(tail) - len(tail) // 2 :] if len(tail) > 1 else ""
    return f"{head + '-' if head else ''}••••{keep}"


def edge_verdict(nets: np.ndarray, *, seed: int) -> dict[str, Any]:
    n = len(nets)
    if n == 0:
        return {"code": "no_trades", "text": "No closed trades yet.", "mean": None, "ci95": None}
    boots = np.random.default_rng(seed).choice(nets, size=(2000, n), replace=True).mean(axis=1)
    lo, hi = (float(x) for x in np.quantile(boots, [0.025, 0.975]))
    out = {"mean": round(float(nets.mean()), 2), "ci95": [round(lo, 2), round(hi, 2)], "status": "estimated"}
    if n < MIN_TRADES_FOR_VERDICT:
        return {**out, "code": "too_few", "text": f"Fewer than {MIN_TRADES_FOR_VERDICT} trades: too early to tell."}
    if lo > 0:
        return {**out, "code": "positive", "text": "Profitable per trade; the 95 % interval is above zero."}
    if hi < 0:
        return {**out, "code": "negative", "text": "Losing per trade; the 95 % interval is below zero."}
    return {
        **out,
        "code": "undetermined",
        "text": "The 95 % interval includes zero: not yet distinguishable from luck.",
    }


def _extremes(groups: list[dict[str, Any]], label: Any) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if len(groups) < 2:
        return None, None
    best = max(groups, key=lambda g: g["net"])
    worst = min(groups, key=lambda g: g["net"])

    def view(g: dict[str, Any]) -> dict[str, Any]:
        return {"name": label(g["key"]), "net": g["net"], "trades": g["trades"]}

    return view(best), view(worst)


Odds = tuple[dict[str, Any] | None, dict[str, Any] | None, str | None]


def _odds(data: AccountData, nets: np.ndarray, *, seed: int) -> Odds:
    losses = nets[nets < 0]
    if len(nets) < MIN_TRADES_FOR_POSITION or not len(losses) or not (nets > 0).any():
        return None, None, f"needs at least {MIN_TRADES_FOR_POSITION} closed trades with both wins and losses"
    start = float(data.account["starting_balance"])
    avg_loss = float(-losses.mean())
    risk = avg_loss / start
    if not MIN_RISK <= risk <= MAX_RISK:
        # simulating another risk than the trader really takes would print odds that are not theirs
        return (
            None,
            None,
            (
                f"your average losing trade is {risk:.2%} of the account; the simulation covers "
                f"{MIN_RISK:.2%}–{MAX_RISK:.0%}"
            ),
        )
    tpd = trades_per_day(data.trades) or 1.0
    res = pass_map(
        data.params,
        risk_per_trade=risk,
        trades_per_day=tpd,
        win_rates=CARD_WIN_RATES,
        payoffs=CARD_PAYOFFS,
        n_paths=500,
        max_days=90,
        seed=seed,
        r_multiples=(nets / avg_loss).tolist(),
        costs_in_trades=True,
        source="myfundedperps",
        n_boot=400,
    )
    v = res.value
    pos = v["position"]
    own = pos.get("p_pass_own_trades")
    sim = own or pos["p_pass_two_outcome"]
    odds = {
        "status": "simulated",
        "p_pass": sim["p_pass"],
        "ci95": [round(float(x), 4) for x in sim["ci95"]],
        "basis": "own_trades" if own else "two_outcome",
        "median_days_to_pass": sim["median_days_to_pass"],
        "p_fail_daily": sim["p_fail_daily"],
        "p_fail_drawdown": sim["p_fail_drawdown"],
        "risk_per_trade": round(risk, 5),
        "trades_per_day": round(tpd, 2),
        "max_days": 90,
        "needed_win_rate": pos["needed_win_rate"],
        "share_in_passing_zone": pos["cloud_summary"]["share_in_passing_zone"],
        "method_id": "risk.pass_map",
    }
    cloud = pos.get("cloud") or []
    step = max(1, len(cloud) // CLOUD_POINTS)
    mini = {
        "win_rates": v["axes"]["win_rates"],
        "payoffs": v["axes"]["payoffs"],
        "p_pass": v["layers"]["p_pass"],
        "required_win_rate": v["required_win_rate"],
        "breakeven_win_rate": v["breakeven_win_rate"],
        "point": {"win_rate": pos["win_rate"], "payoff": pos["payoff"]},
        "cloud": cloud[::step][:CLOUD_POINTS],
        "target_p_pass": v["target_p_pass"],
    }
    return odds, mini, None


def card_from(
    data: AccountData, *, environment: str, show_account_number: bool = False, seed: int = 1
) -> dict[str, Any]:
    h = summarise_account(data, seed=seed)
    trades = data.trades
    nets = np.array([t.net for t in trades], dtype=np.float64)
    start = float(data.account["starting_balance"])
    wins, losses = nets[nets > 0], nets[nets < 0]
    summary = h["summary"]
    best_m, worst_m = _extremes(h["by_market"], str)
    best_h, worst_h = _extremes(h["by_hour_ny"], lambda k: f"{int(k):02d}:00 New York")
    odds, mini, odds_needs = _odds(data, nets, seed=seed)
    comp = h["compliance"] or {}
    number = data.account.get("account_number")
    return {
        "kind": "pajoru.trader_card",
        "version": 1,
        "environment": environment,
        "environment_note": "Sandbox account: simulated balance, not a funded account."
        if environment == "sandbox"
        else "Live MyFundedPerps account.",
        "account": {
            "number": number if show_account_number else mask_account_number(number),
            "stage": data.account.get("stage"),
            "status": data.account.get("status"),
            "starting_balance": start,
        },
        "rules": {
            "profit_target_pct": data.params.profit_target_pct,
            "daily_loss_pct": data.params.daily_loss_pct,
            "max_drawdown_pct": data.params.max_drawdown_pct,
            "drawdown_type": data.params.drawdown_type,
        },
        "period": {
            "first_trade": min(t.opened_at for t in trades) if trades else None,
            "last_trade": max(t.closed_at for t in trades) if trades else None,
            "trading_days": len({ny(t.opened_at).date() for t in trades}),
        },
        "trades": {
            "status": "calculated",
            "count": len(trades),
            "win_rate": round(float((nets > 0).mean()), 4) if len(nets) else None,
            "payoff": round(float(wins.mean() / -losses.mean()), 3) if len(wins) and len(losses) else None,
            "net_pnl": summary["net_pnl"],
            "return_pct": round(float(nets.sum()) / start, 5) if start else None,
            "commissions": summary["fees"],
            "other_charges": h["other_charges"],
            "mean_r": summary.get("mean_r"),
        },
        "edge": edge_verdict(nets, seed=seed),
        "rules_distance": {
            "status": "calculated",
            "compliance": comp.get("status"),
            "breaches": len(comp.get("breaches") or []),
            "closest_to_daily_floor": comp.get("closest_to_daily_floor"),
            "closest_to_drawdown_floor": comp.get("closest_to_drawdown_floor"),
            "daily_allowance": round(start * data.params.daily_loss_pct, 2) if data.params.daily_loss_pct else None,
            "drawdown_allowance": round(start * data.params.max_drawdown_pct, 2),
        },
        "best_market": best_m,
        "worst_market": worst_m,
        "best_hour": best_h,
        "worst_hour": worst_h,
        "odds": odds,
        "odds_needs": odds_needs,
        "map": mini,
        "fingerprint": {
            "sha256": hash_object(sorted(data.fills, key=lambda f: str(f.get("id")))),
            "fills": len(data.fills),
            "note": "SHA-256 of the fills read from the API, in canonical JSON. The same fills give the same hash.",
        },
        "computed_at": now_ms(),
        "engine_version": __version__,
        "method_id": CARD.id,
        "source": "MyFundedPerps REST API (GET only), computed by this Pajoru server",
        "disclaimer": "Past trades and simulated odds; not a prediction or investment advice.",
    }


def build_card(
    client: MfpClient,
    account_id: str | None = None,
    *,
    risk_amount: float | None = None,
    show_account_number: bool = False,
    seed: int = 1,
) -> dict[str, Any]:
    data = load_account(client, account_id, risk_amount=risk_amount)
    return card_from(data, environment=client.environment, show_account_number=show_account_number, seed=seed)
