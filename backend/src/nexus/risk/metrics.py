"""Risk metrics on equity curves and return series (System 06). Pure functions."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy import stats

from nexus.core.bars import FloatArray, IntArray
from nexus.core.errors import InsufficientData, ValidationFailed


@dataclass(frozen=True)
class DrawdownEpisode:
    peak_ts: int
    trough_ts: int
    recovery_ts: int | None
    depth: float  # fraction of peak equity
    depth_amount: float
    length_bars: int  # peak → recovery (or → end if not recovered)
    recovered: bool


@dataclass
class DrawdownReport:
    max_drawdown: float
    max_drawdown_amount: float
    current_drawdown: float
    time_under_water: float  # fraction of observations below the running peak
    episodes: list[DrawdownEpisode]
    drawdown_series: FloatArray = field(repr=False)


def drawdowns(ts: IntArray, equity: FloatArray, *, top: int = 5) -> DrawdownReport:
    if len(equity) < 2:
        raise InsufficientData("drawdown analysis needs at least two equity observations")
    if np.any(equity <= 0):
        raise ValidationFailed("equity must be positive")
    peak = np.maximum.accumulate(equity)
    dd = 1.0 - equity / peak
    episodes: list[DrawdownEpisode] = []
    i, n = 0, len(equity)
    while i < n:
        if dd[i] == 0:
            i += 1
            continue
        start = i - 1  # last point at the peak
        j = i
        while j < n and dd[j] > 0:
            j += 1
        seg = slice(i, j)
        trough = i + int(np.argmax(dd[seg]))
        recovered = j < n
        episodes.append(
            DrawdownEpisode(
                peak_ts=int(ts[start]),
                trough_ts=int(ts[trough]),
                recovery_ts=int(ts[j]) if recovered else None,
                depth=float(dd[trough]),
                depth_amount=float(peak[trough] - equity[trough]),
                length_bars=int((j if recovered else n - 1) - start),
                recovered=recovered,
            )
        )
        i = j
    episodes.sort(key=lambda e: -e.depth)
    worst = episodes[0] if episodes else None
    return DrawdownReport(
        max_drawdown=worst.depth if worst else 0.0,
        max_drawdown_amount=worst.depth_amount if worst else 0.0,
        current_drawdown=float(dd[-1]),
        time_under_water=float((dd > 0).mean()),
        episodes=episodes[:top],
        drawdown_series=dd,
    )


@dataclass(frozen=True)
class TailRisk:
    level: float
    historical_var: float
    historical_es: float
    gaussian_var: float
    gaussian_es: float
    cornish_fisher_var: float
    skew: float
    excess_kurtosis: float
    n: int
    hist_var_ci: tuple[float, float]


def tail_risk(returns: FloatArray, level: float = 0.99, *, bootstrap: int = 500, seed: int = 0) -> TailRisk:
    """VaR and ES as positive loss fractions at confidence ``level`` (e.g. 0.99).

    * historical: empirical quantile; ES = mean of returns at or below the VaR quantile;
    * Gaussian: μ − zσ;  Gaussian ES: −μ + σ φ(z)/(1−level);
    * Cornish–Fisher: quantile adjusted for skewness and excess kurtosis.
    """
    r = np.asarray(returns, dtype=np.float64)
    r = r[np.isfinite(r)]
    if len(r) < 30:
        raise InsufficientData("tail risk needs at least 30 returns")
    if not 0.5 < level < 1:
        raise ValidationFailed("level must be in (0.5, 1)")
    alpha = 1 - level
    q = float(np.quantile(r, alpha))
    es = float(r[r <= q].mean())
    mu, sd = float(r.mean()), float(r.std(ddof=1))
    z = float(stats.norm.ppf(alpha))  # negative
    s = float(stats.skew(r))
    k = float(stats.kurtosis(r))
    z_cf = z + (z**2 - 1) * s / 6 + (z**3 - 3 * z) * k / 24 - (2 * z**3 - 5 * z) * s**2 / 36
    rng = np.random.Generator(np.random.PCG64(seed))
    boots: FloatArray = (
        np.quantile(rng.choice(r, size=(bootstrap, len(r)), replace=True), alpha, axis=1) if bootstrap else np.zeros(0)
    )
    ci = (float(-np.quantile(boots, 0.975)), float(-np.quantile(boots, 0.025))) if bootstrap else (math.nan, math.nan)
    return TailRisk(
        level=level,
        historical_var=-q,
        historical_es=-es,
        gaussian_var=-(mu + z * sd),
        gaussian_es=-mu + sd * float(stats.norm.pdf(z)) / alpha,
        cornish_fisher_var=-(mu + z_cf * sd),
        skew=s,
        excess_kurtosis=k,
        n=len(r),
        hist_var_ci=ci,
    )


def worst_windows(ts: IntArray, returns: FloatArray, window: int, k: int = 5) -> list[dict[str, float | int]]:
    """Worst non-overlapping cumulative log returns over ``window`` bars."""
    if len(returns) < window:
        return []
    c = np.cumsum(np.r_[0.0, returns])
    sums = c[window:] - c[:-window]
    order = np.argsort(sums)
    out: list[dict[str, float | int]] = []
    taken: list[int] = []
    for i in order:
        if any(abs(int(i) - t) < window for t in taken):
            continue
        taken.append(int(i))
        out.append(
            {
                "start": int(ts[i]),
                "end": int(ts[i + window - 1]),
                "log_return": float(sums[i]),
                "return": float(math.expm1(sums[i])),
            }
        )
        if len(out) == k:
            break
    return out


def loss_histogram(returns: FloatArray, bins: int = 60) -> dict[str, list[float]]:
    r = returns[np.isfinite(returns)]
    lo, hi = np.quantile(r, [0.001, 0.999])
    counts, edges = np.histogram(np.clip(r, lo, hi), bins=bins)
    return {"edges": edges.tolist(), "counts": counts.astype(float).tolist()}


def concentration(weights: FloatArray) -> dict[str, float]:
    w = np.abs(np.asarray(weights, dtype=np.float64))
    total = w.sum()
    if total == 0:
        return {"hhi": 0.0, "effective_n": 0.0, "max_share": 0.0}
    share = w / total
    hhi = float(np.sum(share**2))
    return {"hhi": hhi, "effective_n": 1.0 / hhi, "max_share": float(share.max())}


def fixed_fractional_size(
    equity: float, risk_fraction: float, stop_distance_pct: float, price: float
) -> dict[str, float]:
    """Position size such that a stop at ``stop_distance_pct`` loses ``risk_fraction`` of equity."""
    if equity <= 0 or price <= 0 or stop_distance_pct <= 0 or not 0 < risk_fraction < 1:
        raise ValidationFailed("invalid sizing inputs")
    risk_amount = equity * risk_fraction
    notional = risk_amount / stop_distance_pct
    return {
        "risk_amount": risk_amount,
        "notional": notional,
        "quantity": notional / price,
        "leverage": notional / equity,
    }


def vol_target_size(equity: float, target_vol: float, asset_vol: float) -> dict[str, float]:
    if asset_vol <= 0 or target_vol <= 0:
        raise ValidationFailed("volatilities must be positive")
    lev = target_vol / asset_vol
    return {"leverage": lev, "notional": equity * lev}


def kelly(returns: FloatArray, *, bootstrap: int = 1000, seed: int = 0) -> dict[str, float]:
    """Continuous Kelly fraction μ/σ² with a bootstrap interval (shows how uncertain it is)."""
    r = returns[np.isfinite(returns)]
    if len(r) < 30:
        raise InsufficientData("Kelly estimate needs at least 30 returns")
    f = float(r.mean() / r.var(ddof=1))
    rng = np.random.Generator(np.random.PCG64(seed))
    samples = rng.choice(r, size=(bootstrap, len(r)), replace=True)
    fb = samples.mean(axis=1) / samples.var(axis=1, ddof=1)
    return {
        "kelly_fraction": f,
        "half_kelly": f / 2,
        "ci_low": float(np.quantile(fb, 0.025)),
        "ci_high": float(np.quantile(fb, 0.975)),
        "n": float(len(r)),
    }


def fee_analysis(notionals: FloatArray, fees: FloatArray, pnl: FloatArray) -> dict[str, float]:
    """Fee drag: fees relative to gross PnL and traded notional."""
    total_fees = float(np.sum(fees))
    gross = float(np.sum(pnl))
    traded = float(np.sum(np.abs(notionals)))
    return {
        "total_fees": total_fees,
        "gross_pnl": gross,
        "net_pnl": gross - total_fees,
        "traded_notional": traded,
        "fee_bps_of_notional": 1e4 * total_fees / traded if traded else 0.0,
        "fees_share_of_gross_profit": total_fees / gross if gross > 0 else math.inf if total_fees else 0.0,
        "fills": float(len(fees)),
    }


def wilson_interval(successes: int, n: int, level: float = 0.95) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    z = float(stats.norm.ppf(0.5 + level / 2))
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))
