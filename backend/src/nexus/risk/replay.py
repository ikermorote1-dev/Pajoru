"""Replay an account's own trades with the risk the policy would have advised before each one.

Same trades, same order, same result in R; only the size changes. Before each trade the policy knows only
the trades that had closed when it opened (no look-ahead): with fewer than 20 the missing ones are filled
with an assumed edge, exactly as on the Desk, and when the estimated edge after costs is not positive the
replay follows the Desk's advice to stop (risk 0) rather than the bold bets that are the policy's only
remaining route to the target.

The result is a hypothetical: it assumes the same fills at a different size, and it checks the rules at
trade closes only (open P&L between closes is not in the account's history).
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np

from nexus.core.epistemics import MethodCard, Result, Status, register
from nexus.core.errors import ValidationFailed
from nexus.risk import sizing
from nexus.risk.mfp_history import RoundTrip
from nexus.risk.rules import RuleParams

MAX_SOLVES = 8  # re-solves of the policy along the history; each takes ~0.2 s on one core
HORIZON_DAYS = 30  # the policy always looks 30 days ahead, as on the Desk

REPLAY = register(
    MethodCard(
        id="risk.policy_replay",
        name="Replay of an account with the risk policy",
        system="risk_intelligence",
        status=Status.SIMULATED,
        summary="The account's closed trades are replayed in order with the risk the policy would have "
        "advised before each one, estimated only from the trades closed before it, and compared with what the "
        "account actually did under the same rules.",
        assumptions=(
            "The same trades would have been taken with the same result in R at any size.",
            "Commission and swap scale with size, so each trade's R already includes its costs.",
            "Before each trade the policy knows only the trades that had closed when it opened; fewer than 20 "
            "are topped up with the assumed edge.",
            "When the estimated edge after costs is not positive the replay stops risking, as the Desk advises.",
            "The policy looks 30 days ahead at every trade (no time limit on MyFundedPerps evaluations).",
        ),
        limitations=(
            "A hypothetical: it did not happen, and a different size can change fills and the trader's choices.",
            "Rules are checked at trade closes only; a touch of a floor between closes is not seen.",
            "Overlapping trades are taken in order of closing.",
            "Trades without an R (no stop and no risk amount) cannot be resized and are left out of the policy "
            "path; their profit or loss stays in the actual path.",
        ),
        references=("Bellman (1957), Dynamic Programming",),
    )
)


def _day(ms: int, params: RuleParams) -> str:
    local = datetime.fromtimestamp(ms / 1000, tz=UTC).astimezone(ZoneInfo(params.daily_reset_timezone))
    if local.hour < params.daily_reset_hour:
        local = local.fromordinal(local.toordinal() - 1)
    return local.date().isoformat()


def _estimate(own: list[float], prior: sizing.Outcomes) -> sizing.Outcomes:
    if len(own) >= sizing.MIN_OWN_TRADES:
        return sizing.outcomes_from_r(own)
    return sizing.blend_outcomes(own, prior)


EPS = 1e-9  # a sum of trade results can land a hair off a threshold it reaches exactly (0.1 as 0.0999…)


def _status(params: RuleParams, x: float, s: float) -> str | None:
    if not sizing.floor_ok(params, x - EPS, s):
        return "breached_daily" if x - EPS > -params.max_drawdown_pct else "breached_drawdown"
    if params.profit_target_pct is not None and x + EPS >= params.profit_target_pct:
        return "passed"
    return None


def replay(
    trades: list[RoundTrip],
    params: RuleParams,
    *,
    starting_balance: float,
    win_rate: float,
    payoff: float,
    trades_per_day: int = 3,
    stop_distance_pct: float = 0.01,
    hold_hours: float = 4.0,
) -> Result[dict[str, Any]]:
    if params.profit_target_pct is None:
        raise ValidationFailed("the rules need a profit target")
    if params.drawdown_type != "static" or params.min_trading_days:
        raise ValidationFailed("the replay supports static drawdown floors without minimum trading days")
    if starting_balance <= 0:
        raise ValidationFailed("the starting balance must be positive")
    closed = sorted((t for t in trades if t.closed_at), key=lambda t: (t.closed_at, t.opened_at))
    if not closed:
        raise ValidationFailed("the account has no closed trades to replay")
    sized = [t for t in closed if t.r is not None]
    if len(sized) < max(1, len(closed) // 2):
        raise ValidationFailed(
            "most trades have no R (no stop attached and no risk amount): give the usual risk per trade in dollars"
        )
    fee = sizing.cost_r(params, stop_distance_pct, hold_hours)
    base = sizing.binary_outcomes(win_rate, payoff)
    prior = sizing.Outcomes(r=base.r - fee, p=base.p)  # the assumed edge, costs included like the trades' R

    n = len(closed)
    step = max(1, math.ceil(n / MAX_SOLVES))
    sol: sizing.Solution | None = None
    solved_at = -step
    solves = 0

    x_act = x_pol = 0.0
    s_act = s_pol = 0.0
    day = None
    taken_today = 0
    act_end: dict[str, Any] | None = None
    pol_end: dict[str, Any] | None = None
    min_act = min_pol = 0.0
    rows: list[dict[str, Any]] = []
    act_risks: list[float] = []
    pol_risks: list[float] = []
    for i, t in enumerate(closed):
        d = _day(t.closed_at, params)
        if d != day:
            day, taken_today, s_act, s_pol = d, 0, x_act, x_pol
        known = [float(u.r) for u in closed[:i] if u.r is not None and u.closed_at <= t.opened_at]
        est = _estimate(known, prior)
        edge = float(est.expectancy)
        risk: float | None
        reason: str
        if pol_end is not None:
            risk, reason = None, "evaluation over"
        elif t.r is None:
            risk, reason = None, "no R: not resized"
        elif edge <= 0:
            risk, reason = 0.0, "stop: losing edge"
        else:
            if sol is None or i - solved_at >= step:
                sol = sizing.solve(
                    params, est, fee_per_risk=0.0, trades_per_day=trades_per_day, days=HORIZON_DAYS, with_fixed=False
                )
                solved_at, solves = i, solves + 1
            k = min(max(1, trades_per_day - taken_today), trades_per_day)
            ii, jj = sizing.alive_index(sol, np.array([x_pol]), np.array([s_pol]))
            risk = float(sol.actions[int(sol.policy[0, k - 1, int(ii[0]), int(jj[0])])])
            reason = "skip" if risk == 0 else "policy"
        taken_today += 1

        # actual account: the trade's own profit or loss
        if act_end is None:
            x_act += t.net / starting_balance
            min_act = min(min_act, x_act)
            if t.r:
                act_risks.append(abs(t.net / t.r) / starting_balance)
            st = _status(params, x_act, s_act)
            if st:
                act_end = {"status": st, "trade": i + 1, "equity_rel": x_act}
        # the same trade at the policy's size
        if pol_end is None and risk is not None and t.r is not None:
            x_pol += risk * float(t.r)
            min_pol = min(min_pol, x_pol)
            if risk > 0:
                pol_risks.append(risk)
            st = _status(params, x_pol, s_pol)
            if st:
                pol_end = {"status": st, "trade": i + 1, "equity_rel": x_pol}
        rows.append(
            {
                "n": i + 1,
                "closed_at": t.closed_at,
                "day": d,
                "market": t.market,
                "side": t.side,
                "r": t.r,
                "net": t.net,
                "actual_equity_rel": x_act if act_end is None or act_end["trade"] == i + 1 else None,
                "actual_risk": abs(t.net / t.r) / starting_balance if t.r else None,
                "policy_risk": risk,
                "policy_reason": reason,
                "policy_equity_rel": x_pol if risk is not None or pol_end is None else None,
                "edge_estimate_r": edge,
                "own_trades_known": len(known),
                "assumed_trades": max(0, sizing.MIN_OWN_TRADES - len(known)),
            }
        )

    def summary(end: dict[str, Any] | None, x: float, lowest: float, risks: list[float]) -> dict[str, Any]:
        return {
            "status": end["status"] if end else "active",
            "ended_at_trade": end["trade"] if end else None,
            "equity_rel": end["equity_rel"] if end else x,
            "equity_usd": (end["equity_rel"] if end else x) * starting_balance,
            "lowest_rel": lowest,
            "median_risk": float(np.median(risks)) if risks else None,
            "trades_risked": len(risks),
        }

    actual = summary(act_end, x_act, min_act, act_risks)
    policy = summary(pol_end, x_pol, min_pol, pol_risks)
    value = {
        "trades": rows,
        "actual": actual,
        "policy": policy,
        "difference_usd": policy["equity_usd"] - actual["equity_usd"],
        "rules": {
            "target": params.profit_target_pct,
            "drawdown": params.max_drawdown_pct,
            "daily_loss": params.daily_loss_pct,
            "account_size": starting_balance,
        },
        "inputs": {
            "assumed_win_rate": win_rate,
            "assumed_payoff": payoff,
            "trades_per_day": trades_per_day,
            "stop_distance_pct": stop_distance_pct,
            "hold_hours": hold_hours,
            "horizon_days": HORIZON_DAYS,
            "policy_solves": solves,
            "unsized_trades": n - len(sized),
        },
    }
    warnings = [
        "Hypothetical: the same trades at the size the policy would have advised. It did not happen.",
    ]
    if n - len(sized):
        warnings.append(f"{n - len(sized)} trades have no R and were not resized.")
    return REPLAY.result(value, parameters={"trades": n, "policy_solves": solves}, warnings=warnings)
