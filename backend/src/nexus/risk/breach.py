"""Breach engine: the probability that an account's equity touches its loss floor before the daily reset.

Inputs are the account (equity, daily-loss floor, static-drawdown floor, minutes until the reset at midnight
New York) and the open positions with their stops and targets. The price model is filtered historical
simulation (FHS) on 1-minute returns:

* 1-minute log returns of every market over a look-back window, aligned on common timestamps;
* each market's EWMA volatility (half-life ``halflife_min``) standardises its returns; the joint standardised
  vectors keep the dependence between markets and their fat tails;
* paths resample those joint vectors with a stationary bootstrap (mean block ``block_min`` minutes) and scale
  them by an EWMA volatility that evolves along each path, so calm and stormy stretches cluster;
* every minute the stops and targets are checked; a Brownian bridge gives the chance that a level was touched
  inside the minute although both minute ends are on the same side. Stops fill at the stop price minus a
  slippage allowance; closing pays the commission;
* the account equity is checked against the effective floor every minute, again with a Brownian-bridge
  correction for touches inside the minute (computed from the portfolio's volatility and correlations).
  Paths carry a survival weight instead of a 0/1 flag for these in-minute touches (lower variance).

All draws have fixed shapes that do not depend on which positions are held, so runs with the same seed share
their random numbers (common random numbers): adding or removing a position changes the answer only through
that position. This is what makes per-position contributions and the size solver stable.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from nexus.core.bars import FloatArray
from nexus.core.errors import ValidationFailed

MINUTE_MS = 60_000


@dataclass(frozen=True)
class OpenPosition:
    market: str
    side: int  # +1 long, −1 short
    size: float  # base units
    price: float  # current mark
    stop: float | None = None
    take: float | None = None

    def validate(self) -> None:
        if self.side not in (1, -1) or not self.size > 0 or not self.price > 0:
            raise ValidationFailed(f"{self.market}: side must be ±1, size and price positive")
        if self.stop is not None and (self.stop <= 0 or (self.stop - self.price) * self.side >= 0):
            raise ValidationFailed(f"{self.market}: the stop must be on the losing side of the current price")
        if self.take is not None and (self.take <= 0 or (self.take - self.price) * self.side <= 0):
            raise ValidationFailed(f"{self.market}: the target must be on the winning side of the current price")


@dataclass(frozen=True)
class Account:
    equity: float
    daily_floor: float | None
    drawdown_floor: float | None
    minutes: int  # minutes until the daily reset

    def floor(self) -> tuple[float, str]:
        floors = [(f, name) for f, name in ((self.daily_floor, "daily_loss"), (self.drawdown_floor, "drawdown")) if f]
        if not floors:
            raise ValidationFailed("the account has no loss floor")
        return max(floors)


@dataclass(frozen=True)
class Model:
    halflife_min: float = 360.0
    block_min: float = 30.0
    n_paths: int = 2000
    stop_slippage_bps: float = 5.0
    commission_rate: float = 0.0003
    bridge: bool = True
    gaussian: bool = False  # baseline: i.i.d. normal minutes at the current volatility, no clustering
    seed: int = 0
    checkpoints: int = 48


@dataclass
class History:
    """Aligned 1-minute log returns of named markets, standardised by their EWMA volatility."""

    markets: list[str]
    z: FloatArray  # n × k, demeaned standardised returns
    s2_next: FloatArray  # k, next-minute variance
    corr: FloatArray  # k × k
    lam: float
    minutes: int
    meta: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_returns(cls, markets: list[str], r: FloatArray, *, halflife_min: float) -> History:
        r = np.asarray(r, dtype=np.float64)
        if r.ndim != 2 or r.shape[1] != len(markets):
            raise ValidationFailed("returns must be an n × k matrix, one column per market")
        if r.shape[0] < 240:
            raise ValidationFailed("need at least 240 aligned minutes of history")
        lam = 0.5 ** (1.0 / halflife_min)
        n, k = r.shape
        s2 = np.empty_like(r)
        s2[0] = np.maximum(np.mean(r[: min(n, 240)] ** 2, axis=0), 1e-14)
        for t in range(1, n):
            s2[t] = lam * s2[t - 1] + (1 - lam) * r[t - 1] ** 2
        s2 = np.maximum(s2, 1e-14)
        z = r / np.sqrt(s2)
        z = z - z.mean(axis=0)
        s2_next = np.maximum(lam * s2[-1] + (1 - lam) * r[-1] ** 2, 1e-14)
        corr = np.corrcoef(z, rowvar=False) if k > 1 else np.ones((1, 1))
        corr = np.nan_to_num(np.atleast_2d(corr), nan=0.0)
        np.fill_diagonal(corr, 1.0)
        return cls(markets=list(markets), z=z, s2_next=s2_next, corr=corr, lam=lam, minutes=n)

    @classmethod
    def from_closes(cls, closes: dict[str, tuple[np.ndarray, np.ndarray]], *, halflife_min: float = 360.0) -> History:
        """Align minute closes on common timestamps; returns across a gap in the data are dropped."""
        markets = list(closes)
        common: np.ndarray | None = None
        for stamps, _ in closes.values():
            arr = np.asarray(stamps, dtype=np.int64)
            common = arr if common is None else np.intersect1d(common, arr)
        if common is None or len(common) < 241:
            raise ValidationFailed("the markets share too few common minutes of history")
        cols = []
        for m in markets:
            ts, c = (np.asarray(a) for a in closes[m])
            pos = np.searchsorted(ts, common)
            cols.append(np.log(np.asarray(c, dtype=np.float64)[pos]))
        logp = np.column_stack(cols)
        keep = np.diff(common) == MINUTE_MS
        r = np.diff(logp, axis=0)[keep]
        h = cls.from_returns(markets, r, halflife_min=halflife_min)
        h.meta = {"first_minute": int(common[0]), "last_minute": int(common[-1]), "gaps_dropped": int((~keep).sum())}
        return h

    def index(self, market: str) -> int:
        try:
            return self.markets.index(market)
        except ValueError:
            raise ValidationFailed(f"no price history for {market}") from None

    def minute_vol(self) -> dict[str, float]:
        return {m: float(math.sqrt(v)) for m, v in zip(self.markets, self.s2_next, strict=True)}


def loss_at_stop(pos: OpenPosition, slip: float, commission: float) -> float:
    """Loss if the stop fills at its price less the slippage allowance, commission included."""
    assert pos.stop is not None
    fill = pos.stop * (1 - pos.side * slip)  # the same fill as in :func:`simulate`
    return float(pos.side * pos.size * (pos.price - fill) + commission * pos.size * fill)


def _touched(
    pa: FloatArray,
    pb: FloatArray,
    var: FloatArray,
    level: FloatArray,
    active: np.ndarray,
    u: FloatArray,
    below: np.ndarray,
    bridge: bool,
) -> np.ndarray:
    """A level crossed at the end of the minute, or touched inside it (Brownian bridge in log price)."""
    with np.errstate(invalid="ignore", divide="ignore", over="ignore"):
        end = np.where(below, pb <= level, pb >= level)
        if not bridge:
            out: np.ndarray = active & end
            return out
        la, lb = np.log(pa / level), np.log(pb / level)
        pin = np.where((la * lb) > 0, np.exp(-2.0 * la * lb / np.maximum(var, 1e-18)), 0.0)
    res: np.ndarray = active & (end | (u < pin))
    return res


def simulate(hist: History, positions: list[OpenPosition], account: Account, model: Model) -> dict[str, Any]:
    """Monte Carlo of the account until the reset. Returns the breach probability and the path summaries."""
    for p in positions:
        p.validate()
    floor, binding = account.floor()
    room = account.equity - floor
    horizon = int(account.minutes)
    if horizon < 1 or horizon > 2880:
        raise ValidationFailed("minutes to the reset must be in [1, 2880]")
    base = {"floor": floor, "binding": binding, "room": room, "minutes": horizon, "n_paths": model.n_paths}
    if room <= 0:
        return {**base, "p_breach": 1.0, "se": 0.0, "already_breached": True}
    if not positions:
        flat = [account.equity] * 5
        return {**base, "p_breach": 0.0, "se": 0.0, "fan": [[0.0, *flat], [float(horizon), *flat]], "positions": []}
    n_paths = model.n_paths
    k_all = len(hist.markets)
    cols = np.array([hist.index(p.market) for p in positions], dtype=np.int64)
    m = len(positions)
    side = np.array([p.side for p in positions], dtype=np.float64)
    size = np.array([p.size for p in positions], dtype=np.float64)
    p0 = np.array([p.price for p in positions], dtype=np.float64)
    nan = float("nan")
    stop = np.array([p.stop if p.stop is not None else nan for p in positions], dtype=np.float64)
    take = np.array([p.take if p.take is not None else nan for p in positions], dtype=np.float64)
    has_stop, has_take = ~np.isnan(stop), ~np.isnan(take)
    slip = model.stop_slippage_bps / 1e4
    rho = hist.corr[np.ix_(cols, cols)] if m else np.zeros((0, 0))

    rng = np.random.Generator(np.random.PCG64(model.seed))
    n_hist = len(hist.z)
    idx = rng.integers(0, n_hist, n_paths)
    s2 = np.tile(hist.s2_next, (n_paths, 1))
    logp = np.zeros((n_paths, k_all))
    alive = np.ones((n_paths, m), dtype=bool)
    stopped = np.zeros((n_paths, m), dtype=bool)
    took = np.zeros((n_paths, m), dtype=bool)
    realized = np.zeros(n_paths)
    survival = np.ones(n_paths)
    hard = np.zeros(n_paths, dtype=bool)
    breach_minute = np.full(n_paths, np.nan)
    e_prev = np.full(n_paths, account.equity)
    marks = np.unique(np.linspace(0, horizon, model.checkpoints + 1).round().astype(int))
    fan: list[list[float]] = [[0.0, *([account.equity] * 5)]]
    jump_p = 1.0 / max(1.0, model.block_min)

    for t in range(1, horizon + 1):
        jump = rng.random(n_paths) < jump_p
        fresh = rng.integers(0, n_hist, n_paths)
        idx = np.where(jump, fresh, (idx + 1) % n_hist)
        u_stop = rng.random((n_paths, k_all))
        u_take = rng.random((n_paths, k_all))
        normal = rng.standard_normal((n_paths, k_all)) if model.gaussian else None
        z = normal if normal is not None else hist.z[idx]
        sig2 = s2 if not model.gaussian else np.broadcast_to(hist.s2_next, s2.shape)
        r = z * np.sqrt(sig2)
        prev = logp
        logp = logp + r
        if not model.gaussian:
            s2 = hist.lam * s2 + (1 - hist.lam) * r**2
        pa = p0 * np.exp(prev[:, cols])
        pb = p0 * np.exp(logp[:, cols])
        var_c = sig2[:, cols]

        long = side > 0
        below_stop = np.broadcast_to(long, (n_paths, m))
        hit_stop = _touched(pa, pb, var_c, stop, alive & has_stop, u_stop[:, cols], below_stop, model.bridge)
        can_take = alive & has_take & ~hit_stop
        hit_take = _touched(pa, pb, var_c, take, can_take, u_take[:, cols], ~below_stop, model.bridge)
        if hit_stop.any() or hit_take.any():
            # a stop that gaps fills at the worse of the stop and the minute's close
            stop_fill = np.where(long, np.minimum(stop, pb), np.maximum(stop, pb)) * (1 - side * slip)
            exit_px = np.where(hit_stop, stop_fill, np.where(hit_take, take, 0.0))
            closing = hit_stop | hit_take
            pnl = side * size * (exit_px - p0) - model.commission_rate * size * exit_px
            realized += np.where(closing, pnl, 0.0).sum(axis=1)
            stopped |= hit_stop
            took |= hit_take
            alive &= ~closing
        exposure = np.where(alive, side * size * pb, 0.0)
        e_now = account.equity + realized + (np.where(alive, side * size * (pb - p0), 0.0)).sum(axis=1)
        new_hard = (e_now <= floor) & ~hard
        breach_minute[new_hard] = t
        hard |= new_hard
        survival[hard] = 0.0
        if model.bridge:
            w = exposure * np.sqrt(var_c)
            var_e = np.einsum("ni,ij,nj->n", w, rho, w)
            ga, gb = e_prev - floor, e_now - floor
            ok = ~hard & (ga > 0) & (gb > 0) & (var_e > 0)
            with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
                p_in = np.where(ok, np.exp(-2.0 * ga * gb / np.where(var_e > 0, var_e, 1.0)), 0.0)
            survival *= 1.0 - p_in
        e_prev = e_now
        if t in marks:
            q = np.quantile(e_now, [0.05, 0.25, 0.5, 0.75, 0.95])
            fan.append([float(t), *(float(x) for x in q)])

    breach = 1.0 - survival
    p_breach = float(breach.mean())
    end_q = np.quantile(e_prev, [0.05, 0.5, 0.95])
    counts, edges = np.histogram(e_prev, bins=36)
    return {
        **base,
        "p_breach": p_breach,
        "se": float(breach.std(ddof=1) / math.sqrt(n_paths)),
        "p_hard": float(hard.mean()),
        "median_minutes_to_breach": float(np.nanmedian(breach_minute)) if hard.any() else None,
        "end_equity": {"q05": float(end_q[0]), "median": float(end_q[1]), "q95": float(end_q[2])},
        "fan": fan,
        "end_histogram": {"edges": [float(x) for x in edges], "counts": [int(x) for x in counts]},
        "positions": [
            {
                "market": pos.market,
                "p_stop": float(stopped[:, i].mean()),
                "p_take": float(took[:, i].mean()),
                "loss_at_stop": None if pos.stop is None else loss_at_stop(pos, slip, model.commission_rate),
            }
            for i, pos in enumerate(positions)
        ],
    }


def contributions(hist: History, positions: list[OpenPosition], account: Account, model: Model) -> list[float]:
    """Change in breach probability from removing each position (same random numbers)."""
    base = simulate(hist, positions, account, model)["p_breach"]
    return [
        base - simulate(hist, positions[:i] + positions[i + 1 :], account, model)["p_breach"]
        for i in range(len(positions))
    ]


def max_size(
    hist: History,
    positions: list[OpenPosition],
    candidate: OpenPosition,
    account: Account,
    model: Model,
    *,
    target: float,
    iterations: int = 14,
) -> dict[str, Any]:
    """Largest size of ``candidate`` that keeps the breach probability at or below ``target`` (bisection)."""
    if not 0 < target < 1:
        raise ValidationFailed("target must be in (0, 1)")

    def p_at(s: float) -> float:
        if s <= 0:
            return float(simulate(hist, positions, account, model)["p_breach"])
        return float(simulate(hist, [*positions, replace(candidate, size=s)], account, model)["p_breach"])

    p_now = p_at(0.0)
    if p_now > target:
        return {"size": 0.0, "p_breach": p_now, "p_without": p_now, "reason": "already above the target without it"}
    floor, _ = account.floor()
    room = account.equity - floor
    per_unit = abs(candidate.price - candidate.stop) if candidate.stop is not None else 0.01 * candidate.price
    hi = 4.0 * room / per_unit
    lo = 0.0
    p_hi = p_at(hi)
    grow = 0
    while p_hi <= target and grow < 4:
        hi *= 4
        p_hi = p_at(hi)
        grow += 1
    if p_hi <= target:
        reason = "the target is not reached in the search range"
        return {"size": hi, "p_breach": p_hi, "p_without": p_now, "reason": reason}
    p_lo = p_now
    for _ in range(iterations):
        mid = (lo + hi) / 2
        pm = p_at(mid)
        if pm <= target:
            lo, p_lo = mid, pm
        else:
            hi = mid
    return {"size": lo, "p_breach": p_lo, "p_without": p_now, "reason": None}
