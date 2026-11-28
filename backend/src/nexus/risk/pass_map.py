"""Pass Map: the probability of passing an evaluation over a grid of win rate × payoff.

The map answers *how good does a trader have to be to pass these rules at this risk?* Every cell runs the
Prop Challenge Simulator's day-by-day engine (same rules, same checks after every trade). All cells share
the same random draws (common random numbers): path *i* sees the same uniforms and the same number of
trades per day in every cell, so neighbouring cells differ because of the edge, not because of noise.

Units: a losing trade loses 1 unit and a winning trade gains ``payoff`` units; 1 unit is the risk per
trade. A trader's position is placed on the map from their R-multiples with their **average loss** as the
unit, so win rate and payoff are read in the same terms as the map.

Position uncertainty: the trades are resampled (bootstrap) and each resample is placed on the map. The
cloud shows how far the point could move with the same trader and another draw of luck. Its share in the
passing zone and the cloud-averaged probability are summaries of that resampling, not forecasts.
"""

from __future__ import annotations

import itertools
import math
from typing import Any

import numpy as np

from nexus.butterfly.prop_challenge import (
    TradeModel,
    fee_per_trade,
    max_trades_per_day,
    run_paths,
    simulate_level,
)
from nexus.core.bars import FloatArray
from nexus.core.epistemics import MethodCard, Result, Status, Uncertainty, register
from nexus.core.errors import ValidationFailed
from nexus.risk.rules import RuleParams

PASS_MAP = register(
    MethodCard(
        id="risk.pass_map",
        name="Pass Map (odds of passing over win rate × payoff)",
        system="risk_intelligence",
        status=Status.SIMULATED,
        summary="Prop Challenge Simulator run on every cell of a win rate × payoff grid with common random "
        "numbers; the break-even line (expectancy after costs = 0) and the line where the odds reach the "
        "chosen target; a trader's position from their R-multiples with a bootstrap cloud.",
        assumptions=(
            "Each trade wins with probability p and gains the payoff, or loses 1 unit (the risk per trade).",
            "Trades are independent; trades per day follow a Poisson distribution (or a fixed count).",
            "The position uses the average loss as 1 unit, so a trader whose losses vary is summarised by two "
            "numbers; the simulation with the trader's own R-multiples is shown next to it.",
        ),
        limitations=(
            "Every cell is a simulation with a finite number of paths; the standard error is shown.",
            "Real trades are serially dependent (streaks, regimes, tilt) and can overlap in time.",
            "The bootstrap cloud treats past trades as exchangeable; it shows sampling uncertainty, not "
            "whether the edge will persist.",
        ),
        references=(
            "Feller (1968) gambler's ruin",
            "Efron & Tibshirani (1993), An Introduction to the Bootstrap",
        ),
    )
)

DEFAULT_WIN_RATES: tuple[float, ...] = tuple(round(0.2 + 0.025 * i, 4) for i in range(25))  # 20 % … 80 %
DEFAULT_PAYOFFS: tuple[float, ...] = tuple(round(0.5 + 0.25 * i, 4) for i in range(15))  # 0.5 … 4.0
MAX_CELLS = 1_000
MIN_TRADES_FOR_POSITION = 10
MIN_TRADES_FOR_OWN_SIMULATION = 20
FEW_TRADES = 30


def _check_axis(name: str, xs: tuple[float, ...], lo: float, hi: float) -> None:
    if not 3 <= len(xs) <= 41:
        raise ValidationFailed(f"{name} needs 3–41 values")
    if any(not lo < x <= hi for x in xs) or any(b <= a for a, b in itertools.pairwise(xs)):
        raise ValidationFailed(f"{name} must be increasing and within ({lo}, {hi}]")


def breakeven_win_rate(payoff: float, cost_r: float) -> float:
    """Win rate where p · payoff − (1 − p) − cost = 0."""
    return (1 + cost_r) / (1 + payoff)


def expectancy(win_rate: float | FloatArray, payoff: float | FloatArray, cost_r: float) -> Any:
    return win_rate * payoff - (1 - win_rate) - cost_r


def bilinear(z: FloatArray, xs: FloatArray, ys: FloatArray, x: FloatArray, y: FloatArray) -> FloatArray:
    """Interpolate ``z[row = y, col = x]`` at points (x, y), clipped to the grid."""
    x = np.clip(x, xs[0], xs[-1])
    y = np.clip(y, ys[0], ys[-1])
    i = np.clip(np.searchsorted(xs, x) - 1, 0, len(xs) - 2)
    j = np.clip(np.searchsorted(ys, y) - 1, 0, len(ys) - 2)
    tx = (x - xs[i]) / (xs[i + 1] - xs[i])
    ty = (y - ys[j]) / (ys[j + 1] - ys[j])
    top = (1 - tx) * z[j, i] + tx * z[j, i + 1]
    bottom = (1 - tx) * z[j + 1, i] + tx * z[j + 1, i + 1]
    out: FloatArray = (1 - ty) * top + ty * bottom
    return out


def first_crossing(xs: FloatArray, values: FloatArray, tau: float) -> tuple[float | None, bool]:
    """Smallest x where ``values`` reaches ``tau`` (linear between grid points); flag if at the grid's start."""
    for k, v in enumerate(values):
        if v >= tau:
            if k == 0:
                return float(xs[0]), True
            v0 = float(values[k - 1])
            frac = (tau - v0) / (float(v) - v0) if v != v0 else 1.0
            return float(xs[k - 1] + frac * (xs[k] - xs[k - 1])), False
    return None, False


def simulate_grid(
    params: RuleParams,
    win_rates: tuple[float, ...],
    payoffs: tuple[float, ...],
    *,
    risk_per_trade: float,
    trades_per_day: float,
    poisson_trades: bool,
    stop_distance_pct: float,
    hold_hours: float,
    n_paths: int,
    max_days: int,
    seed: int,
) -> dict[str, Any]:
    """Outcome shares per cell, rows = win rates, columns = payoffs, with common random numbers.

    A one-cell grid reproduces :func:`simulate_level` exactly for the same seed.
    """
    rows, cols = len(win_rates), len(payoffs)
    n_cells = rows * cols
    p_cell = np.repeat(np.asarray(win_rates, dtype=np.float64), cols)
    b_cell = np.tile(np.asarray(payoffs, dtype=np.float64), rows)
    p_vec = np.repeat(p_cell, n_paths)
    b_vec = np.repeat(b_cell, n_paths)
    model = TradeModel(
        kind="parametric",
        trades_per_day=trades_per_day,
        poisson_trades=poisson_trades,
        stop_distance_pct=stop_distance_pct,
        hold_hours=hold_hours,
    )
    model.validate()
    max_k = max_trades_per_day(model)
    rng = np.random.Generator(np.random.PCG64(seed))
    risk_amt = params.account_size * risk_per_trade
    fee = fee_per_trade(params, risk_amt, stop_distance_pct, hold_hours)

    def draw_k() -> np.ndarray:
        if poisson_trades:
            return np.tile(np.minimum(rng.poisson(trades_per_day, n_paths), max_k), n_cells)
        return np.full(n_cells * n_paths, int(trades_per_day))

    def draw_r() -> FloatArray:
        u = np.tile(rng.random(n_paths), n_cells)
        out: FloatArray = np.where(u < p_vec, b_vec, -1.0)
        return out

    res = run_paths(
        params,
        n_paths=n_cells * n_paths,
        risk_amt=risk_amt,
        fee=fee,
        max_days=max_days,
        draw_k=draw_k,
        draw_r=draw_r,
    )
    o = res.outcome.reshape(n_cells, n_paths)
    days = res.days_to_pass.reshape(n_cells, n_paths)
    median_days: list[float | None] = []
    for c in range(n_cells):
        d = days[c][o[c] == 1]
        median_days.append(float(np.median(d)) if len(d) else None)

    def layer(code: int) -> FloatArray:
        out: FloatArray = (o == code).mean(axis=1).reshape(rows, cols)
        return out

    return {
        "p_pass": layer(1),
        "p_fail_daily": layer(2),
        "p_fail_drawdown": layer(3),
        "p_unresolved": layer(0),
        "median_days_to_pass": [median_days[r * cols : (r + 1) * cols] for r in range(rows)],
        "cost_r": fee / risk_amt,
    }


def position_from_r(r_multiples: list[float], *, n_boot: int, seed: int) -> dict[str, Any]:
    """Win rate and payoff of a list of trades, with the average loss as 1 unit, plus bootstrap resamples."""
    r = np.asarray(r_multiples, dtype=np.float64)
    r = r[np.isfinite(r)]
    n = len(r)
    if n < MIN_TRADES_FOR_POSITION:
        raise ValidationFailed(f"a position needs at least {MIN_TRADES_FOR_POSITION} trades (got {n})")
    wins, losses = r[r > 0], r[r <= 0]
    avg_loss = float(-losses.mean()) if len(losses) else 0.0
    if not len(wins) or avg_loss <= 1e-12:
        raise ValidationFailed("a position needs at least one winning and one losing trade")
    rng = np.random.Generator(np.random.PCG64(seed))
    ps, bs = [], []
    undefined = 0
    chunk = max(1, min(n_boot, 2_000_000 // n))
    done = 0
    while done < n_boot:
        m = min(chunk, n_boot - done)
        sample = r[rng.integers(0, n, (m, n))]
        w = sample > 0
        nw = w.sum(axis=1)
        loss_sum = -np.where(w, 0.0, sample).sum(axis=1)
        ok = (nw > 0) & (nw < n) & (loss_sum > 1e-12)
        undefined += int((~ok).sum())
        win_mean = np.where(w, sample, 0.0).sum(axis=1)[ok] / nw[ok]
        loss_mean = loss_sum[ok] / (n - nw[ok])
        ps.append(nw[ok] / n)
        bs.append(win_mean / loss_mean)
        done += m
    return {
        "trades": n,
        "win_rate": len(wins) / n,
        "payoff": float(wins.mean()) / avg_loss,
        "average_loss_r": avg_loss,
        "mean_r": float(r.mean()),
        "scaled_r": (r / avg_loss).tolist(),
        "boot_win_rate": np.concatenate(ps) if ps else np.array([]),
        "boot_payoff": np.concatenate(bs) if bs else np.array([]),
        "boot_undefined": undefined,
        "n_boot": n_boot,
    }


def pass_map(
    params: RuleParams,
    *,
    risk_per_trade: float,
    trades_per_day: float,
    poisson_trades: bool = True,
    stop_distance_pct: float = 0.01,
    hold_hours: float = 0.0,
    win_rates: tuple[float, ...] = DEFAULT_WIN_RATES,
    payoffs: tuple[float, ...] = DEFAULT_PAYOFFS,
    target_p_pass: float = 0.5,
    n_paths: int = 800,
    max_days: int = 90,
    seed: int = 0,
    r_multiples: list[float] | None = None,
    point: tuple[float, float] | None = None,
    costs_in_trades: bool = False,
    source: str | None = None,
    n_boot: int = 400,
) -> Result[dict[str, Any]]:
    _check_axis("win_rates", win_rates, 0.0, 0.999)
    _check_axis("payoffs", payoffs, 0.0, 20.0)
    if len(win_rates) * len(payoffs) > MAX_CELLS:
        raise ValidationFailed(f"the map can have at most {MAX_CELLS} cells")
    if not 0 < risk_per_trade <= 0.1:
        raise ValidationFailed("risk_per_trade must be in (0, 0.1]")
    if not 0.05 <= target_p_pass <= 0.95:
        raise ValidationFailed("target_p_pass must be in [0.05, 0.95]")
    if r_multiples is not None and point is not None:
        raise ValidationFailed("give either R-multiples or a manual point, not both")
    warnings: list[str] = []
    map_params = params
    if costs_in_trades:
        # the trades' R already include commission and swap: charging them again would double count
        map_params = RuleParams(**{**params.model_dump(), "commission_rate_per_fill": 0.0, "swap_rate_per_day": 0.0})

    grid = simulate_grid(
        map_params,
        win_rates,
        payoffs,
        risk_per_trade=risk_per_trade,
        trades_per_day=trades_per_day,
        poisson_trades=poisson_trades,
        stop_distance_pct=stop_distance_pct,
        hold_hours=hold_hours,
        n_paths=n_paths,
        max_days=max_days,
        seed=seed,
    )
    cost_r = float(grid["cost_r"])
    ws = np.asarray(win_rates, dtype=np.float64)
    bs = np.asarray(payoffs, dtype=np.float64)
    z: FloatArray = grid["p_pass"]
    required = []
    for c, b in enumerate(payoffs):
        x, edge = first_crossing(ws, z[:, c], target_p_pass)
        required.append({"payoff": b, "win_rate": None if x is None else round(x, 4), "at_grid_edge": edge})

    def model_at(win_rate: float, payoff: float) -> TradeModel:
        return TradeModel(
            kind="parametric",
            win_rate=win_rate,
            reward_risk=payoff,
            trades_per_day=trades_per_day,
            poisson_trades=poisson_trades,
            stop_distance_pct=stop_distance_pct,
            hold_hours=hold_hours,
        )

    position: dict[str, Any] | None = None
    pos: dict[str, Any] = {}
    if r_multiples is not None:
        try:
            pos = position_from_r(r_multiples, n_boot=n_boot, seed=seed + 1)
        except ValidationFailed as exc:
            position = {"source": source or "r_multiples", "trades": len(r_multiples), "unavailable": exc.message}
            warnings.append(exc.message)
    if (r_multiples is not None and pos) or point is not None:
        if point is not None:
            p_hat, b_hat = point
            if not 0 < p_hat < 1 or not 0 < b_hat <= 50:
                raise ValidationFailed("a manual point needs 0 < win rate < 1 and 0 < payoff ≤ 50")
            pos = {"trades": None, "win_rate": p_hat, "payoff": b_hat}
        else:
            p_hat, b_hat = pos["win_rate"], pos["payoff"]
        sims = max(2000, n_paths * 4)
        binary = simulate_level(
            map_params, model_at(p_hat, b_hat), risk_per_trade, n_paths=sims, max_days=max_days, seed=seed
        )
        col_at_b = bilinear(z, bs, ws, np.full(len(ws), b_hat), ws)
        row_at_p = bilinear(z, bs, ws, bs, np.full(len(bs), p_hat))
        need_w, need_w_edge = first_crossing(ws, col_at_b, target_p_pass)
        need_b, need_b_edge = first_crossing(bs, row_at_p, target_p_pass)
        inside = bool(ws[0] <= p_hat <= ws[-1] and bs[0] <= b_hat <= bs[-1])
        position = {
            "source": source or ("manual" if point is not None else "r_multiples"),
            "trades": pos["trades"],
            "win_rate": round(p_hat, 4),
            "payoff": round(b_hat, 4),
            "inside_grid": inside,
            "expectancy_per_trade": round(float(expectancy(p_hat, b_hat, cost_r)), 4),
            "breakeven_win_rate": round(breakeven_win_rate(b_hat, cost_r), 4),
            "p_pass_two_outcome": {
                "status": "simulated",
                "p_pass": binary.p_pass,
                "ci95": binary.p_pass_ci,
                "p_fail_daily": binary.p_fail_daily,
                "p_fail_drawdown": binary.p_fail_drawdown,
                "median_days_to_pass": binary.median_days_to_pass,
                "n_paths": sims,
            },
            "needed_win_rate": None if need_w is None else round(need_w, 4),
            "needed_win_rate_at_grid_edge": need_w_edge,
            "needed_payoff": None if need_b is None else round(need_b, 4),
            "needed_payoff_at_grid_edge": need_b_edge,
            "margin_over_breakeven": None if need_w is None else round(need_w - breakeven_win_rate(b_hat, cost_r), 4),
        }
        if not inside:
            warnings.append("your position is outside the map; widen the axes to see it")
        if point is None:
            bw, bb = pos["boot_win_rate"], pos["boot_payoff"]
            p_interp = bilinear(z, bs, ws, bb, bw) if len(bw) else np.array([])
            outside = (bw < ws[0]) | (bw > ws[-1]) | (bb < bs[0]) | (bb > bs[-1]) if len(bw) else np.array([])
            ok_n = len(bw)
            position.update(
                {
                    "average_loss_r": round(pos["average_loss_r"], 4),
                    "mean_r": round(pos["mean_r"], 4),
                    "cloud": [[round(float(b), 3), round(float(w), 4)] for b, w in zip(bb, bw, strict=True)],
                    "cloud_summary": {
                        "status": "estimated",
                        "resamples": pos["n_boot"],
                        "undefined": pos["boot_undefined"],
                        "share_in_passing_zone": round(float((p_interp >= target_p_pass).mean()), 4) if ok_n else None,
                        "share_positive_expectancy": round(float((expectancy(bw, bb, cost_r) > 0).mean()), 4)
                        if ok_n
                        else None,
                        "mean_p_pass": round(float(p_interp.mean()), 4) if ok_n else None,
                        "share_outside_map": round(float(outside.mean()), 4) if ok_n else None,
                        "win_rate_ci95": [round(float(x), 4) for x in np.quantile(bw, [0.025, 0.975])]
                        if ok_n
                        else None,
                        "payoff_ci95": [round(float(x), 4) for x in np.quantile(bb, [0.025, 0.975])] if ok_n else None,
                    },
                }
            )
            if ok_n and float(outside.mean()) > 0.05:
                warnings.append(
                    "over 5 % of the resampled positions fall outside the map; their odds are read at the edge"
                )
            if pos["trades"] < FEW_TRADES:
                warnings.append(
                    f"only {pos['trades']} trades: the position is very uncertain (see the size of the cloud)"
                )
            if pos["trades"] >= MIN_TRADES_FOR_OWN_SIMULATION:
                own = simulate_level(
                    map_params,
                    TradeModel(
                        kind="empirical",
                        r_multiples=tuple(pos["scaled_r"]),
                        trades_per_day=trades_per_day,
                        poisson_trades=poisson_trades,
                        stop_distance_pct=stop_distance_pct,
                        hold_hours=hold_hours,
                    ),
                    risk_per_trade,
                    n_paths=sims,
                    max_days=max_days,
                    seed=seed,
                )
                position["p_pass_own_trades"] = {
                    "status": "simulated",
                    "p_pass": own.p_pass,
                    "ci95": own.p_pass_ci,
                    "p_fail_daily": own.p_fail_daily,
                    "p_fail_drawdown": own.p_fail_drawdown,
                    "median_days_to_pass": own.median_days_to_pass,
                    "n_paths": sims,
                }
    se = 0.5 / math.sqrt(n_paths)
    value = {
        "axes": {"win_rates": list(win_rates), "payoffs": list(payoffs)},
        "layers": {
            k: [[round(float(v), 4) for v in row] for row in grid[k]]
            for k in ("p_pass", "p_fail_daily", "p_fail_drawdown", "p_unresolved")
        }
        | {"median_days_to_pass": grid["median_days_to_pass"]},
        "target_p_pass": target_p_pass,
        "required_win_rate": required,
        "breakeven_win_rate": [{"payoff": b, "win_rate": round(breakeven_win_rate(b, cost_r), 4)} for b in payoffs],
        "cost_per_trade_r": round(cost_r, 5),
        "costs_in_trades": costs_in_trades,
        "inputs": {
            "risk_per_trade": risk_per_trade,
            "trades_per_day": trades_per_day,
            "poisson_trades": poisson_trades,
            "stop_distance_pct": stop_distance_pct,
            "hold_hours": hold_hours,
            "max_days": max_days,
        },
        "n_paths_per_cell": n_paths,
        "params": map_params.model_dump(),
        "position": position,
        "disclaimer": "Simulated odds under the stated assumptions; not a prediction of any trader's outcome.",
    }
    if costs_in_trades:
        warnings.append("commission and swap are already inside the trades' R, so the map charges no extra costs")
    return PASS_MAP.result(
        value,
        parameters={
            "win_rates": list(win_rates),
            "payoffs": list(payoffs),
            "risk_per_trade": risk_per_trade,
            "trades_per_day": trades_per_day,
            "n_paths": n_paths,
            "max_days": max_days,
            "target_p_pass": target_p_pass,
            "costs_in_trades": costs_in_trades,
            "source": source,
        },
        seed=seed,
        uncertainty=Uncertainty(
            kind="mc_se",
            standard_error=round(se, 4),
            note="largest Monte Carlo standard error of a cell's probability (at 50 %)",
        ),
        warnings=warnings,
    )
