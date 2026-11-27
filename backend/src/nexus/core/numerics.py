"""Causal rolling statistics and small numerical helpers (pure numpy)."""

from __future__ import annotations

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from scipy.signal import lfilter

from nexus.core.bars import FloatArray


def rolling_sum(x: FloatArray, window: int) -> FloatArray:
    """Sum over the trailing window [t-window+1, t]; NaN until the window is full."""
    out = np.full(len(x), np.nan)
    if window <= 0 or len(x) < window:
        return out
    c = np.cumsum(np.r_[0.0, x])
    out[window - 1 :] = c[window:] - c[:-window]
    return out


def rolling_mean(x: FloatArray, window: int) -> FloatArray:
    return rolling_sum(x, window) / window


def rolling_var(x: FloatArray, window: int, ddof: int = 1) -> FloatArray:
    """Trailing-window variance using shifted sums (numerically stable for returns)."""
    out = np.full(len(x), np.nan)
    if len(x) < window or window <= ddof:
        return out
    shift = float(np.nanmean(x[:window])) if len(x) else 0.0
    # Shift by a constant estimated on the first window only: does not depend on future data
    # relative to any t >= window-1, so the statistic stays causal.
    y = x - shift
    s1 = rolling_sum(y, window)
    s2 = rolling_sum(y * y, window)
    out = (s2 - s1 * s1 / window) / (window - ddof)
    out[: window - 1] = np.nan
    return np.maximum(out, 0.0)


def rolling_median(x: FloatArray, window: int, *, exclusive: bool = False) -> FloatArray:
    """Trailing median; with ``exclusive`` the window ends at t-1 (strictly past data)."""
    n = len(x)
    out = np.full(n, np.nan)
    if n < window + (1 if exclusive else 0):
        return out
    views = sliding_window_view(x, window)  # views[i] = x[i : i+window]
    med = np.empty(len(views))
    chunk = 4096
    for i in range(0, len(views), chunk):
        med[i : i + chunk] = np.median(views[i : i + chunk], axis=1)
    if exclusive:
        out[window:] = med[:-1]
    else:
        out[window - 1 :] = med
    return out


def rolling_mad(x: FloatArray, window: int, *, exclusive: bool = False) -> tuple[FloatArray, FloatArray]:
    """Trailing (median, MAD·1.4826) pair."""
    n = len(x)
    med_out = np.full(n, np.nan)
    mad_out = np.full(n, np.nan)
    if n < window + (1 if exclusive else 0):
        return med_out, mad_out
    views = sliding_window_view(x, window)
    med = np.empty(len(views))
    mad = np.empty(len(views))
    chunk = 4096
    for i in range(0, len(views), chunk):
        v = views[i : i + chunk]
        m = np.median(v, axis=1)
        med[i : i + chunk] = m
        mad[i : i + chunk] = np.median(np.abs(v - m[:, None]), axis=1) * 1.4826
    if exclusive:
        med_out[window:], mad_out[window:] = med[:-1], mad[:-1]
    else:
        med_out[window - 1 :], mad_out[window - 1 :] = med, mad
    return med_out, mad_out


def ewma(x: FloatArray, lam: float) -> FloatArray:
    """y[0] = x[0]; y[t] = lam·y[t-1] + (1-lam)·x[t]. Causal."""
    if len(x) == 0:
        return np.zeros(0)
    y, _ = lfilter([1.0 - lam], [1.0, -lam], x, zi=[lam * x[0]])
    out: FloatArray = np.asarray(y, dtype=np.float64)
    return out


def autocorrelation(x: FloatArray, max_lag: int) -> FloatArray:
    """Sample autocorrelation at lags 1..max_lag (biased estimator, standard in ACF plots)."""
    x = x - x.mean()
    denom = float(np.dot(x, x))
    if denom == 0:
        return np.zeros(max_lag)
    return np.array([float(np.dot(x[:-k], x[k:])) / denom for k in range(1, max_lag + 1)])


def zscore(x: FloatArray) -> FloatArray:
    sd = x.std()
    return (x - x.mean()) / sd if sd > 0 else np.zeros_like(x)


def lttb(x: FloatArray, y: FloatArray, threshold: int) -> np.ndarray:
    """Largest-Triangle-Three-Buckets downsampling: returns indices to keep (for charts only)."""
    n = len(x)
    if threshold >= n or threshold < 3:
        return np.arange(n)
    every = (n - 2) / (threshold - 2)
    idx = [0]
    a = 0
    for i in range(threshold - 2):
        start = int(np.floor((i + 1) * every)) + 1
        end = min(int(np.floor((i + 2) * every)) + 1, n)
        avg_x = x[start:end].mean() if end > start else x[min(start, n - 1)]
        avg_y = y[start:end].mean() if end > start else y[min(start, n - 1)]
        r0 = int(np.floor(i * every)) + 1
        r1 = int(np.floor((i + 1) * every)) + 1
        area = np.abs((x[a] - avg_x) * (y[r0:r1] - y[a]) - (x[a] - x[r0:r1]) * (avg_y - y[a]))
        a = r0 + int(np.argmax(area)) if len(area) else r0
        idx.append(a)
    idx.append(n - 1)
    return np.unique(np.array(idx, dtype=np.int64))
