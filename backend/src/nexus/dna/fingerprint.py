"""Market behaviour fingerprints and historical analog search (System 01).

A fingerprint is a vector of interpretable statistics of a window of bars. Windows are
compared after robust standardisation of each feature across all candidate windows.
"""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass

import numpy as np
from scipy.stats import kurtosis, skew

from nexus.core.bars import Bars, FloatArray
from nexus.core.errors import InsufficientData
from nexus.core.numerics import autocorrelation

FEATURES: tuple[tuple[str, str], ...] = (
    ("ann_vol", "Annualised close-to-close volatility"),
    ("skew", "Skewness of log returns"),
    ("excess_kurtosis", "Excess kurtosis of log returns"),
    ("tail_index", "Hill tail index of |returns| (top 5 %); lower = fatter tails"),
    ("hurst", "Hurst exponent from the scaling of aggregated returns (0.5 = random walk)"),
    ("acf1", "Lag-1 autocorrelation of returns"),
    ("vol_clustering", "Sum of autocorrelations of |returns|, lags 1–10"),
    ("max_drawdown", "Maximum drawdown within the window (fraction)"),
    ("trend_strength", "Total log return divided by σ·√n"),
    ("range_ratio", "Mean high–low range relative to close-to-close σ"),
    ("volume_trend", "Slope of standardised log volume over the window"),
)
FEATURE_NAMES = tuple(name for name, _ in FEATURES)


def hill_tail_index(x: FloatArray, tail_fraction: float = 0.05) -> float:
    a = np.sort(np.abs(x[np.isfinite(x)]))[::-1]
    k = max(5, int(len(a) * tail_fraction))
    if len(a) <= k or a[k] <= 0:
        return float("nan")
    logs = np.log(a[:k] / a[k])
    m = float(logs.mean())
    return 1.0 / m if m > 0 else float("nan")


def hurst_aggregated(r: FloatArray) -> float:
    """H from std of k-period sums ∝ k^H, k in powers of two."""
    n = len(r)
    ks = [k for k in (1, 2, 4, 8, 16, 32, 64) if n // k >= 8]
    if len(ks) < 3:
        return float("nan")
    sds = []
    for k in ks:
        m = n // k
        agg = r[: m * k].reshape(m, k).sum(axis=1)
        sds.append(agg.std(ddof=1))
    sds_arr = np.array(sds)
    if np.any(sds_arr <= 0):
        return float("nan")
    slope = np.polyfit(np.log(ks), np.log(sds_arr), 1)[0]
    return float(slope)


def max_drawdown(close: FloatArray) -> float:
    peak = np.maximum.accumulate(close)
    return float(np.max(1.0 - close / peak)) if len(close) else 0.0


def fingerprint(b: Bars, periods_per_year: float) -> dict[str, float]:
    if len(b) < 10:
        raise InsufficientData("fingerprint needs at least 10 bars")
    r = b.log_returns()
    sd = float(r.std(ddof=1))
    absr = np.abs(r)
    lv = np.log(np.maximum(b.volume, 1e-12))
    lv_sd = lv.std()
    t = np.arange(len(lv))
    vol_trend = float(np.polyfit(t / len(t), (lv - lv.mean()) / lv_sd, 1)[0]) if lv_sd > 0 else 0.0
    rng = np.log(b.high / b.low)
    return {
        "ann_vol": sd * math.sqrt(periods_per_year),
        "skew": float(skew(r)),
        "excess_kurtosis": float(kurtosis(r)),
        "tail_index": hill_tail_index(r),
        "hurst": hurst_aggregated(r),
        "acf1": float(autocorrelation(r, 1)[0]),
        "vol_clustering": float(autocorrelation(absr, 10).sum()),
        "max_drawdown": max_drawdown(b.close),
        "trend_strength": float(r.sum() / (sd * math.sqrt(len(r)))) if sd > 0 else 0.0,
        "range_ratio": float(rng.mean() / sd) if sd > 0 else 0.0,
        "volume_trend": vol_trend,
    }


@dataclass(frozen=True)
class Analog:
    start: int
    end: int
    distance: float
    features: dict[str, float]
    path_correlation: float
    next_return: float | None
    next_vol: float | None


def find_analogs(
    b: Bars,
    *,
    window: int,
    step: int,
    k: int,
    horizon: int,
    periods_per_year: float,
    query_end: int | None = None,
) -> tuple[dict[str, float], list[Analog], int]:
    """Find the k historical windows whose fingerprints are closest to the query window.

    The query is the window ending at index ``query_end`` (default: last bar). Candidate
    windows must end at least ``horizon`` bars before the query starts, so their
    "next" outcome is fully observed *before* the query period (no overlap, no leakage).
    Returns (query features, analogs, number of candidates).
    """
    n = len(b)
    q_end = n - 1 if query_end is None else query_end
    q_start = q_end - window + 1
    if q_start < 0:
        raise InsufficientData("not enough bars for the query window")
    query = fingerprint(b.take(np.arange(q_start, q_end + 1)), periods_per_year)
    ends = list(range(window - 1, q_start - horizon, step))
    if len(ends) < k + 2:
        raise InsufficientData("not enough history before the query window for an analog search")
    feats = np.empty((len(ends), len(FEATURE_NAMES)))
    for i, e in enumerate(ends):
        f = fingerprint(b.take(np.arange(e - window + 1, e + 1)), periods_per_year)
        feats[i] = [f[name] for name in FEATURE_NAMES]
    qv = np.array([query[name] for name in FEATURE_NAMES])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN features in very short windows
        med = np.nanmedian(feats, axis=0)
        mad = np.nanmedian(np.abs(feats - med), axis=0) * 1.4826
    mad[~np.isfinite(mad) | (mad == 0)] = 1.0
    zf = (feats - med) / mad
    zq = (qv - med) / mad
    usable = np.isfinite(zq) & np.isfinite(med)
    d = np.sqrt(np.nansum((zf[:, usable] - zq[usable]) ** 2, axis=1) / max(int(usable.sum()), 1))
    order = np.argsort(d)
    q_path = np.log(b.close[q_start : q_end + 1] / b.close[q_start])
    chosen: list[Analog] = []
    taken: list[int] = []
    for idx in order:
        e = ends[int(idx)]
        if any(abs(e - t) < window for t in taken):
            continue  # non-overlapping analogs
        taken.append(e)
        s = e - window + 1
        path = np.log(b.close[s : e + 1] / b.close[s])
        pc = float(np.corrcoef(q_path, path)[0, 1]) if q_path.std() > 0 and path.std() > 0 else 0.0
        nxt_r: float | None = None
        nxt_v: float | None = None
        if e + horizon < n:
            seg = np.diff(np.log(b.close[e : e + horizon + 1]))
            nxt_r = float(seg.sum())
            nxt_v = float(seg.std(ddof=1) * math.sqrt(periods_per_year)) if len(seg) > 1 else None
        chosen.append(
            Analog(
                start=int(b.ts[s]),
                end=int(b.ts[e]),
                distance=float(d[int(idx)]),
                features={name: float(feats[int(idx), j]) for j, name in enumerate(FEATURE_NAMES)},
                path_correlation=pc,
                next_return=nxt_r,
                next_vol=nxt_v,
            )
        )
        if len(chosen) == k:
            break
    return query, chosen, len(ends)
