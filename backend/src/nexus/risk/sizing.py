"""Optimal risk per trade for a prop-firm evaluation, by dynamic programming.

The question: given the rules (profit target, static drawdown floor, daily loss limit that resets every
day), how much should a trader with a given edge risk on the next trade to maximise the chance of passing
within a chosen number of days?

The answer depends on where the account stands. Close to the daily floor, a full-size trade can end the
evaluation; close to the target, a single winner can finish it. A fixed risk per trade ignores both. This
module solves the evaluation as a finite-horizon Markov decision process and returns the policy.

State: equity x and start-of-day equity s (both as a share of the starting balance, relative to it), the
trades left today k and the day d. Action: the risk r of the next trade (0 means skip it). A trade's R
outcome is drawn from a discrete distribution; equity moves by ``r * (R - fee_per_unit_risk)``. After each
trade the static floor, then the daily floor (s - daily limit), then the target are checked, in the same
order as the evaluation simulator. At the end of a day the start-of-day equity becomes the current equity.

The Bellman recursion runs backwards from the last day on a grid of equity values (linear interpolation
between grid points). Grid error is checked by simulating the resulting policy with continuous equity and
the exact rules (Monte Carlo); both numbers are reported.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from nexus.core.bars import FloatArray
from nexus.core.epistemics import MethodCard, Result, Status, Uncertainty, register
from nexus.core.errors import ValidationFailed
from nexus.risk.rules import RuleParams

SIZING = register(
    MethodCard(
        id="risk.optimal_sizing",
        name="Optimal risk per trade (dynamic programming)",
        system="risk_intelligence",
        status=Status.SIMULATED,
        summary="Finite-horizon Markov decision process over equity, start-of-day equity, trades left today "
        "and day; Bellman recursion on an equity grid gives the risk per trade that maximises the chance of "
        "passing. The policy is then simulated with continuous equity and the exact rules to check the grid.",
        assumptions=(
            "Trades are independent and their R outcomes follow the given distribution, whatever the size.",
            "A loss is taken at the stop: the account cannot lose more than the planned risk times the loss R.",
            "Risk is a share of the starting balance (fixed dollars), as prop firms count limits.",
            "The trader can take up to the given number of trades a day and may skip any of them.",
            "Commission and swap scale with the position size, so they cost a fixed share of the risk.",
        ),
        limitations=(
            "Equity is placed on a grid; values between grid points are interpolated. The Monte Carlo check "
            "shows the size of that error.",
            "Only static drawdown floors without a minimum number of trading days are supported.",
            "The policy is optimal for the assumed edge. If the edge is smaller than assumed, the policy "
            "risks too much; the sensitivity table shows by how much the odds fall.",
            "Real outcomes are serially dependent, and slippage can push a loss past the stop.",
        ),
        references=(
            "Bellman (1957), Dynamic Programming",
            "Dubins & Savage (1965), How to Gamble If You Must",
            "Puterman (1994), Markov Decision Processes",
        ),
    )
)

DEFAULT_ACTIONS: tuple[float, ...] = (
    0.0,
    0.001,
    0.002,
    0.0025,
    0.003,
    0.004,
    0.005,
    0.006,
    0.0075,
    0.01,
    0.0125,
    0.015,
    0.02,
    0.025,
    0.03,
)
GRID_STEPS: tuple[float, ...] = (0.0005, 0.001, 0.002, 0.0025, 0.005)
MAX_CELLS = 240
MAX_DAY_TRADE_STEPS = 600
MAX_ATOMS = 10
MIN_OWN_TRADES = 20
TIE = 1e-6  # values are float32 probabilities; smaller differences are rounding


@dataclass(frozen=True)
class Outcomes:
    """A discrete distribution of trade results in R (a loss at the stop is -1)."""

    r: FloatArray
    p: FloatArray

    @property
    def expectancy(self) -> float:
        return float(self.r @ self.p)


def binary_outcomes(win_rate: float, payoff: float) -> Outcomes:
    if not 0 < win_rate < 1:
        raise ValidationFailed("win_rate must be in (0, 1)")
    if not 0 < payoff <= 20:
        raise ValidationFailed("payoff must be in (0, 20]")
    return Outcomes(r=np.array([payoff, -1.0]), p=np.array([win_rate, 1 - win_rate]))


def outcomes_from_r(r_multiples: list[float], atoms: int = 8) -> Outcomes:
    """Compress a trader's R-multiples into at most ``atoms`` equally likely quantile buckets (bucket means).

    The mean is preserved exactly; the spread is preserved up to the within-bucket variance.
    """
    xs = np.sort(np.asarray(r_multiples, dtype=np.float64))
    if len(xs) < 10:
        raise ValidationFailed("at least 10 R-multiples are needed")
    if not np.isfinite(xs).all() or np.abs(xs).max() > 50:
        raise ValidationFailed("R-multiples must be finite and within ±50")
    k = int(min(max(2, atoms), MAX_ATOMS, len(xs)))
    parts = np.array_split(xs, k)
    r = np.array([float(p.mean()) for p in parts])
    p = np.array([len(q) / len(xs) for q in parts])
    return Outcomes(r=r, p=p)


def blend_outcomes(own_r: list[float], prior: Outcomes, full: int = MIN_OWN_TRADES) -> Outcomes:
    """The account's own trades, topped up to ``full`` trades with an assumed edge.

    With n < full trades each own trade weighs 1/full and the assumed edge fills the remaining
    (full - n)/full, so the estimate moves from the assumption to the trader's own record one trade at a
    time and reaches it, without a jump, at ``full`` trades. Both parts must already include costs.
    """
    xs = np.sort(np.asarray(own_r, dtype=np.float64))
    n = len(xs)
    if n == 0:
        return prior
    if n >= full:
        raise ValidationFailed(f"with {full} trades or more, use the trades alone")
    if not np.isfinite(xs).all() or np.abs(xs).max() > 50:
        raise ValidationFailed("R-multiples must be finite and within ±50")
    w = n / full
    parts = np.array_split(xs, min(MAX_ATOMS - len(prior.r), n))
    r = np.concatenate([[float(q.mean()) for q in parts], prior.r])
    p = np.concatenate([[w * len(q) / n for q in parts], (1 - w) * prior.p])
    return Outcomes(r=r, p=p)


def cost_r(params: RuleParams, stop_distance_pct: float, hold_hours: float) -> float:
    """Commission and swap of one trade, in R, for a stop at ``stop_distance_pct`` of the entry price."""
    return (2 * params.commission_rate_per_fill + params.swap_rate_per_day * hold_hours / 24) / stop_distance_pct


def pick_grid(params: RuleParams) -> tuple[float, int, int, int | None, bool]:
    """Equity grid step h, cells below the start to the floor, cells to the target and to the daily floor.

    Prefers the finest step that keeps the grid within ``MAX_CELLS`` and lands every threshold on a grid
    point; returns ``exact=False`` when thresholds had to be rounded to the grid.
    """
    assert params.profit_target_pct is not None
    target, dd, daily = params.profit_target_pct, params.max_drawdown_pct, params.daily_loss_pct

    def cells(v: float, h: float) -> tuple[int, bool]:
        n = round(v / h)
        return n, abs(n * h - v) < 1e-9

    for exact_only in (True, False):
        for h in GRID_STEPS:
            up, e1 = cells(target, h)
            down, e2 = cells(dd, h)
            day, e3 = cells(daily, h) if daily else (0, True)
            ok = e1 and e2 and e3
            if up + down <= MAX_CELLS and (ok or not exact_only) and up >= 2 and down >= 2:
                return h, down, up, (day if daily else None), ok
    raise ValidationFailed("the target and drawdown are too large for the equity grid")


def _shift_into(out: np.ndarray, v: np.ndarray, delta: float, n: int) -> None:
    """``out[x] = value at x + delta`` (in cells) for every grid row x, by linear interpolation.

    Every row moves by the same delta, so the interpolation weight is the same for all rows and the two
    neighbours are plain slices of ``v``. Landing at or below cell 0 (the drawdown floor) is worth 0, at or
    above cell n (the target) 1.
    """
    f = math.floor(delta)
    w = delta - f
    first = max(0, math.floor(-delta) + 1)  # first row with x + delta > 0
    last = min(n, math.ceil(n - delta) - 1)  # last row with x + delta < n
    out[:first] = 0.0
    out[last + 1 :] = 1.0
    if last >= first:
        lo, hi = first + f, last + f + 1
        np.multiply(v[lo:hi], 1.0 - w, out=out[first : last + 1])
        if w > 0:
            out[first : last + 1] += w * v[lo + 1 : hi + 1]


@dataclass
class Solution:
    h: float
    down: int
    n: int
    daily_cells: int | None
    actions: FloatArray
    start_policy: np.ndarray  # (days, n+1) action index at the first trade of each day (s = x)
    start_value: FloatArray  # (days, n+1) value at the first trade of each day
    day1: FloatArray  # (k+1, n+1, n+1) values on day 1 for k = 0..K trades left
    policy: np.ndarray  # (days, K, n+1, n+1) action index; policy[d, k-1] is used with k trades left
    fixed_start: FloatArray  # (actions,) value of always risking each action, from the start


def solve(
    params: RuleParams,
    outcomes: Outcomes,
    *,
    fee_per_risk: float,
    trades_per_day: int,
    days: int,
    actions: tuple[float, ...] = DEFAULT_ACTIONS,
    with_fixed: bool = True,
) -> Solution:
    h, down, up, daily_cells, _exact = pick_grid(params)
    n = down + up
    acts = np.asarray(actions, dtype=np.float64)
    # landing shifts in cells for every (action, outcome)
    net = outcomes.r - fee_per_risk
    deltas = acts[:, None] * net[None, :] / h  # (A, M)
    idx = np.arange(n + 1)
    alive = np.ones((n + 1, n + 1), dtype=bool)  # [x, s]
    alive[0, :] = False
    alive[:, 0] = False
    alive[:, n] = False  # nobody starts a day at the target: they have passed
    if daily_cells is not None:
        alive &= idx[:, None] > idx[None, :] - daily_cells
    terminal = np.zeros(n + 1)
    terminal[n] = 1.0

    n_out = len(net)
    # what survives the daily floor after landing, for every (action, outcome): 1 where the trade does not
    # end the day's evaluation, 0 where it does (a pass at the target is never a daily breach)
    keep = np.ones((len(acts), n_out, n + 1, n + 1), dtype=np.float32) if daily_cells is not None else None
    if keep is not None and daily_cells is not None:
        for a in range(len(acts)):
            for m in range(n_out):
                pos = idx + float(deltas[a, m])
                hit = (pos[:, None] <= (idx[None, :] - daily_cells)) & (pos < n)[:, None]
                keep[a, m][hit] = 0.0
    alive32 = alive.astype(np.float32)
    probs = outcomes.p.astype(np.float32)

    def step(v: FloatArray, a_idx: list[int]) -> tuple[FloatArray, np.ndarray]:
        v32 = v.astype(np.float32, copy=False)
        q = np.empty((len(a_idx), n + 1, n + 1), dtype=np.float32)
        tmp = np.empty((n + 1, n + 1), dtype=np.float32)
        for qi, a in enumerate(a_idx):
            acc = q[qi]
            acc.fill(0.0)
            for m in range(n_out):
                _shift_into(tmp, v32, float(deltas[a, m]), n)
                if keep is not None:
                    tmp *= keep[a, m]
                acc += probs[m] * tmp
        best = q.max(axis=0)
        near = q >= best[None] - TIE
        choice = np.argmax(near, axis=0)  # smallest risk among near-ties
        if len(a_idx) > 1 and acts[a_idx[0]] == 0:
            # skipping is only recommended when it is strictly better than every trade
            pos_near = near[1:]
            choice = np.where(pos_near.any(axis=0), 1 + np.argmax(pos_near, axis=0), 0)
        out: FloatArray = (best * alive32).astype(np.float64)
        out[n, :] = 1.0
        return out, choice

    a_all = list(range(len(acts)))
    k_max = trades_per_day
    start_policy = np.zeros((days, n + 1), dtype=np.int16)
    start_value = np.zeros((days, n + 1))
    policy = np.zeros((days, k_max, n + 1, n + 1), dtype=np.int8)
    day1 = np.zeros((k_max + 1, n + 1, n + 1))
    nxt = terminal.copy()  # value at the start of day d+1 as a function of x (beyond the horizon: 0 / passed)
    fixed_next = [terminal.copy() for _ in acts] if with_fixed else []
    for d in range(days - 1, -1, -1):
        v = np.where(alive, nxt[:, None], 0.0)
        v[n, :] = 1.0
        if d == 0:
            day1[0] = v
        for k in range(1, k_max + 1):
            v, choice = step(v, a_all)
            policy[d, k - 1] = choice
            if d == 0:
                day1[k] = v
        start_value[d] = v[idx, idx]
        start_value[d, n] = 1.0
        start_policy[d] = choice[idx, idx]
        nxt = start_value[d].copy()
        nxt[0] = 0.0
        if with_fixed:
            for a in range(len(acts)):
                fv = np.where(alive, fixed_next[a][:, None], 0.0)
                fv[n, :] = 1.0
                for _k in range(k_max):
                    fv, _ = step(fv, [a])
                fs = fv[idx, idx].copy()
                fs[n], fs[0] = 1.0, 0.0
                fixed_next[a] = fs
    fixed_start = np.array([f[down] for f in fixed_next]) if with_fixed else np.zeros(0)
    return Solution(
        h=h,
        down=down,
        n=n,
        daily_cells=daily_cells,
        actions=acts,
        start_policy=start_policy,
        start_value=start_value,
        day1=day1,
        policy=policy,
        fixed_start=fixed_start,
    )


def alive_index(sol: Solution, x: FloatArray, s: FloatArray) -> tuple[np.ndarray, np.ndarray]:
    """Grid cells for continuous (x, s), moved to the nearest cell that is still alive.

    Rounding can put an account that is just above today's floor onto the floor cell, where the policy is
    meaningless (every action is worth 0 there). Such states are read at the first cell above the floor.
    """
    j = np.clip(np.rint(np.asarray(s) / sol.h + sol.down).astype(np.int64), 1, sol.n - 1)
    lowest = 1 if sol.daily_cells is None else np.maximum(1, j - sol.daily_cells + 1)
    i = np.clip(np.rint(np.asarray(x) / sol.h + sol.down).astype(np.int64), lowest, sol.n - 1)
    return i, j


def simulate_policy(
    sol: Solution,
    params: RuleParams,
    outcomes: Outcomes,
    *,
    fee_per_risk: float,
    trades_per_day: int,
    days: int,
    n_paths: int,
    seed: int,
    fixed_action: int | None = None,
    x0: float = 0.0,
    s0: float | None = None,
    k0: int | None = None,
    keep_paths: bool = False,
) -> dict[str, Any]:
    """Monte Carlo of a policy with continuous equity and the exact rules (no grid).

    The policy is read at the nearest grid point. With ``fixed_action`` the same risk is used throughout.
    Equity values are shares of the starting balance relative to it (0 = starting balance).
    """
    assert params.profit_target_pct is not None
    rng = np.random.Generator(np.random.PCG64(seed))
    target, floor = params.profit_target_pct, -params.max_drawdown_pct
    daily = params.daily_loss_pct
    x = np.full(n_paths, x0)
    s = np.full(n_paths, x0 if s0 is None else s0)
    alive = np.ones(n_paths, dtype=bool)
    passed = np.zeros(n_paths, dtype=bool)
    failed_daily = np.zeros(n_paths, dtype=bool)
    failed_dd = np.zeros(n_paths, dtype=bool)
    risk_sum = np.zeros(n_paths)
    trades = np.zeros(n_paths)
    cum = np.cumsum(outcomes.p)
    net = outcomes.r - fee_per_risk

    for d in range(days):
        if d > 0:
            s = x.copy()
        first_k = trades_per_day if (d > 0 or k0 is None) else k0
        for k in range(first_k, 0, -1):
            if not alive.any():
                break
            if fixed_action is not None:
                a = np.full(n_paths, fixed_action)
            else:
                gi, gs = alive_index(sol, x, s)
                a = sol.policy[d, k - 1, gi, gs]
            r = sol.actions[a]
            u = rng.random(n_paths)
            m = np.minimum(np.searchsorted(cum, u, side="right"), len(cum) - 1)
            move = np.where(alive, r * net[m], 0.0)
            x = x + move
            took = alive & (r > 0)
            trades += took
            risk_sum += np.where(took, r, 0.0)
            dd_hit = alive & (x <= floor + 1e-12)
            day_hit = alive & ~dd_hit & (daily is not None) & (x <= s - (daily or 0.0) + 1e-12)
            failed_dd |= dd_hit
            failed_daily |= day_hit
            alive &= ~(dd_hit | day_hit)
            ok = alive & (x >= target - 1e-12)
            passed |= ok
            alive &= ~ok
    p = float(passed.mean())
    out: dict[str, Any] = {
        "p_pass": p,
        "se": math.sqrt(max(p * (1 - p), 1e-12) / n_paths),
        "p_fail_daily": float(failed_daily.mean()),
        "p_fail_drawdown": float(failed_dd.mean()),
        "p_unresolved": float(alive.mean()),
        "avg_trades": float(trades.mean()),
        "avg_risk": float(risk_sum.sum() / max(trades.sum(), 1)),
    }
    if keep_paths:
        out["_passed"] = passed
    return out


def _value_at(sol: Solution, k: int, x: float, s: float) -> float:
    """Day-1 value with k trades left at continuous (x, s): linear in x at the nearest start-of-day cell.

    Between today's floor and the first grid cell above it the value of that first cell is used (from there
    the trader can always skip the rest of the day), never the dead floor cell.
    """
    j = int(np.clip(round(s / sol.h + sol.down), 1, sol.n - 1))
    lowest = 1 if sol.daily_cells is None else max(1, j - sol.daily_cells + 1)
    pos = x / sol.h + sol.down
    if pos >= sol.n:
        return 1.0
    if pos <= lowest:
        return float(sol.day1[k, lowest, j])
    lo = math.floor(pos)
    w = pos - lo
    return float(sol.day1[k, lo, j] * (1 - w) + sol.day1[k, min(lo + 1, sol.n), j] * w)


def optimal_sizing(
    params: RuleParams,
    outcomes: Outcomes,
    *,
    trades_per_day: int = 3,
    days: int = 30,
    stop_distance_pct: float = 0.01,
    hold_hours: float = 0.0,
    costs_in_outcomes: bool = False,
    now: dict[str, float] | None = None,
    n_paths: int = 20_000,
    seed: int = 0,
    source: str | None = None,
) -> Result[dict[str, Any]]:
    """Solve the evaluation, check the result by simulation and package it for the API."""
    if params.profit_target_pct is None:
        raise ValidationFailed("the rules need a profit target")
    if params.drawdown_type != "static":
        raise ValidationFailed("optimal sizing supports static drawdown floors only")
    if params.min_trading_days:
        raise ValidationFailed("optimal sizing does not support a minimum number of trading days yet")
    if not 1 <= trades_per_day <= 10:
        raise ValidationFailed("trades_per_day must be 1–10")
    if not 1 <= days <= 120:
        raise ValidationFailed("days must be 1–120")
    if days * trades_per_day > MAX_DAY_TRADE_STEPS:
        raise ValidationFailed(f"days × trades per day must be at most {MAX_DAY_TRADE_STEPS}")
    if not 0.0005 <= stop_distance_pct <= 0.5:
        raise ValidationFailed("stop_distance_pct must be in [0.0005, 0.5]")
    if not 0 <= hold_hours <= 24 * 30:
        raise ValidationFailed("hold_hours must be in [0, 720]")
    if not 1_000 <= n_paths <= 100_000:
        raise ValidationFailed("n_paths must be in [1000, 100000]")
    fee = 0.0 if costs_in_outcomes else cost_r(params, stop_distance_pct, hold_hours)
    h, down, _up, _daily_cells, exact = pick_grid(params)
    warnings: list[str] = []
    if params.time_limit_days is not None and days > params.time_limit_days:
        warnings.append(f"The rules end the evaluation after {params.time_limit_days} days; the horizon was cut.")
        days = params.time_limit_days
    if params.consistency_max_day_share is not None:
        warnings.append(
            "The consistency rule (no single day above a share of the profit) is not modelled: the odds shown "
            "are for passing the other rules."
        )
    if not exact:
        warnings.append(f"Thresholds were rounded to the {h * 100:.2f} % equity grid.")
    if outcomes.expectancy - fee <= 0:
        warnings.append(
            "The expectancy after costs is not positive: no size makes this edge profitable, and the best a "
            "policy can do is take as few, well-placed risks as possible."
        )
    sol = solve(params, outcomes, fee_per_risk=fee, trades_per_day=trades_per_day, days=days, with_fixed=False)
    dp_value = float(sol.start_value[0, down])
    common: dict[str, Any] = {"fee_per_risk": fee, "trades_per_day": trades_per_day, "days": days, "n_paths": n_paths}
    mc_opt = simulate_policy(sol, params, outcomes, seed=seed, keep_paths=True, **common)
    passed_opt = mc_opt.pop("_passed")
    # every fixed risk is simulated on a quarter of the paths to find the best one, which is then simulated
    # again on all paths with the same draws as the policy (common random numbers)
    scan = {**common, "n_paths": max(1_000, n_paths // 4)}
    fixed_mc = {
        a: simulate_policy(sol, params, outcomes, seed=seed, fixed_action=a, **scan)
        for a in range(len(sol.actions))
        if sol.actions[a] > 0
    }
    best_fixed = max(fixed_mc, key=lambda a: fixed_mc[a]["p_pass"])
    mc_fixed = simulate_policy(sol, params, outcomes, seed=seed, fixed_action=best_fixed, keep_paths=True, **common)
    # both runs use the same draws, so the gain's error comes from the per-path differences (paired)
    diff = passed_opt.astype(np.float64) - mc_fixed.pop("_passed").astype(np.float64)

    # sensitivity: the same policy if the true edge is weaker (win rate scaled down) or stronger
    sens = []
    for shift in (-0.05, -0.02, 0.0, 0.02):
        alt = _shift_edge(outcomes, shift)
        if alt is None:
            continue
        p_opt = simulate_policy(sol, params, alt, seed=seed + 1, **{**common, "n_paths": min(n_paths, 5_000)})
        p_fix = simulate_policy(
            sol, params, alt, seed=seed + 1, fixed_action=best_fixed, **{**common, "n_paths": min(n_paths, 5_000)}
        )
        sens.append({"win_shift": shift, "optimal_policy": p_opt["p_pass"], "best_fixed": p_fix["p_pass"]})

    xs = [round((i - down) * h, 6) for i in range(sol.n + 1)]
    # the within-day slice on day 1 after one trade (or at the first trade when there is one trade a day)
    k_slice = trades_per_day - 1 if trades_per_day > 1 else 1
    lo_s, hi_s = max(1, down - round(0.02 / h)), min(sol.n - 1, down + round(0.06 / h))
    day_slice = {
        "trades_left": k_slice,
        "s_values": xs[lo_s : hi_s + 1],
        "risk": [
            [
                float(sol.actions[sol.policy[0, k_slice - 1, i, j]])
                if 0 < i < sol.n
                and (sol.daily_cells is None or i > j - sol.daily_cells)
                and sol.day1[k_slice, i, j] > 1e-9
                else None
                for j in range(lo_s, hi_s + 1)
            ]
            for i in range(sol.n + 1)
        ],
    }
    now_out: dict[str, Any] | None = None
    if now is not None:
        x0, s0 = float(now["equity_rel"]), float(now["day_start_rel"])
        k0 = int(now.get("trades_left_today") or trades_per_day)
        k0 = int(min(max(1, k0), trades_per_day))
        if not floor_ok(params, x0, s0):
            now_out = {"state": "breached", "risk": None}
        elif x0 >= params.profit_target_pct:
            now_out = {"state": "passed", "risk": None}
        else:
            ii, jj = alive_index(sol, np.array([x0]), np.array([s0]))
            a = int(sol.policy[0, k0 - 1, int(ii[0]), int(jj[0])])
            sim_now = simulate_policy(sol, params, outcomes, seed=seed + 2, x0=x0, s0=s0, k0=k0, **common)
            now_out = {
                "state": "active",
                "equity_rel": x0,
                "day_start_rel": s0,
                "trades_left_today": k0,
                "risk": float(sol.actions[a]),
                "risk_usd": float(sol.actions[a] * params.account_size),
                "p_pass_dp": _value_at(sol, k0, x0, s0),
                "p_pass_mc": sim_now["p_pass"],
                "se": sim_now["se"],
            }

    value: dict[str, Any] = {
        "grid": {"step": h, "equity": xs, "exact_thresholds": exact},
        "actions": [float(a) for a in sol.actions],
        "fee_per_risk": fee,
        "expectancy_r": outcomes.expectancy,
        "expectancy_after_costs_r": outcomes.expectancy - fee,
        "outcomes": {"r": [float(v) for v in outcomes.r], "p": [float(v) for v in outcomes.p]},
        "optimal": {"p_pass_dp": dp_value, **mc_opt},
        "best_fixed": {
            "risk": float(sol.actions[best_fixed]),
            **mc_fixed,
        },
        "fixed_curve": [
            {
                "risk": float(sol.actions[a]),
                "p_pass": r["p_pass"],
                "se": r["se"],
            }
            for a, r in fixed_mc.items()
        ],
        "start_of_day": {
            # None where the target is out of reach (every action is worth 0) or already reached
            "risk": [
                [float(sol.actions[a]) if 1e-9 < v < 1 else None for a, v in zip(prow, vrow, strict=True)]
                for prow, vrow in zip(sol.start_policy, sol.start_value, strict=True)
            ],
            "p_pass": [[float(v) for v in row] for row in sol.start_value],
        },
        "day_slice": day_slice,
        "now": now_out,
        "inputs": {
            "trades_per_day": trades_per_day,
            "days": days,
            "stop_distance_pct": stop_distance_pct,
            "hold_hours": hold_hours,
            "costs_in_outcomes": costs_in_outcomes,
            "source": source,
            "target": params.profit_target_pct,
            "drawdown": params.max_drawdown_pct,
            "daily_loss": params.daily_loss_pct,
            "account_size": params.account_size,
        },
        "sensitivity": sens,
    }
    gain = float(diff.mean())
    se = float(diff.std(ddof=1) / math.sqrt(len(diff)))
    return SIZING.result(
        value,
        parameters={
            "trades_per_day": trades_per_day,
            "days": days,
            "grid_step": h,
            "n_paths": n_paths,
            "stop_distance_pct": stop_distance_pct,
            "hold_hours": hold_hours,
        },
        uncertainty=Uncertainty(
            kind="ci",
            low=gain - 1.96 * se,
            high=gain + 1.96 * se,
            standard_error=se,
            level=0.95,
            note="gain of the optimal policy over the best fixed risk",
        ),
        warnings=warnings,
        seed=seed,
    )


def advise_now(
    params: RuleParams,
    outcomes: Outcomes,
    *,
    trades_per_day: int = 3,
    days: int = 30,
    stop_distance_pct: float = 0.01,
    hold_hours: float = 0.0,
    costs_in_outcomes: bool = False,
    now: dict[str, float] | None = None,
) -> dict[str, Any]:
    """The policy's advice for the next trade only: one solve, no comparison simulations.

    The same risk ``optimal_sizing`` reports in ``now`` (same grid, same lookup), for callers that need an
    answer in a fraction of the time, such as the pre-trade gate.
    """
    if params.profit_target_pct is None:
        raise ValidationFailed("the rules need a profit target")
    if params.drawdown_type != "static" or params.min_trading_days:
        raise ValidationFailed("the policy supports static drawdown floors without minimum trading days")
    fee = 0.0 if costs_in_outcomes else cost_r(params, stop_distance_pct, hold_hours)
    if params.time_limit_days is not None:
        days = min(days, params.time_limit_days)
    out: dict[str, Any] = {"expectancy_after_costs_r": float(outcomes.expectancy - fee), "now": None}
    if now is None:
        return out
    x0, s0 = float(now["equity_rel"]), float(now["day_start_rel"])
    k0 = int(min(max(1, int(now.get("trades_left_today") or trades_per_day)), trades_per_day))
    if not floor_ok(params, x0, s0):
        out["now"] = {"state": "breached", "risk": None}
    elif x0 >= params.profit_target_pct:
        out["now"] = {"state": "passed", "risk": None}
    else:
        sol = solve(params, outcomes, fee_per_risk=fee, trades_per_day=trades_per_day, days=days, with_fixed=False)
        ii, jj = alive_index(sol, np.array([x0]), np.array([s0]))
        a = int(sol.policy[0, k0 - 1, int(ii[0]), int(jj[0])])
        out["now"] = {
            "state": "active",
            "risk": float(sol.actions[a]),
            "risk_usd": float(sol.actions[a] * params.account_size),
            "p_pass_dp": _value_at(sol, k0, x0, s0),
        }
    return out


def floor_ok(params: RuleParams, x: float, s: float) -> bool:
    if x <= -params.max_drawdown_pct:
        return False
    return not (params.daily_loss_pct is not None and x <= s - params.daily_loss_pct)


def _shift_edge(o: Outcomes, shift: float) -> Outcomes | None:
    """Move ``shift`` of probability from losing to winning outcomes (or back), keeping the R values."""
    if shift == 0:
        return o
    win = o.r > 0
    pw, pl = float(o.p[win].sum()), float(o.p[~win].sum())
    if pw <= 0 or pl <= 0 or not 0 < pw + shift < 1:
        return None
    p = o.p.copy()
    p[win] *= (pw + shift) / pw
    p[~win] *= (pl - shift) / pl
    return Outcomes(r=o.r, p=p)
