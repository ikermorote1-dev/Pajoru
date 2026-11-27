"""Statistical anomaly detection (System 01).

* **Return shocks** — returns scaled by the *previous* bar's EWMA volatility forecast
  (causal): z_t = r_t / σ̂_{t|t-1}.
* **Volume spikes** — robust z-score of log volume against the trailing window
  median/MAD, excluding the current bar (causal).
* **Variance breaks** — binary segmentation of a Gaussian variance-change likelihood
  (offline: uses the whole sample).

Anomalies are research objects: they are reported with their score and context, never
removed from the data.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

import numpy as np

from nexus.core.bars import Bars, FloatArray, IntArray
from nexus.core.errors import InsufficientData
from nexus.core.numerics import ewma, rolling_mad


@dataclass(frozen=True)
class Anomaly:
    ts: int
    kind: str  # return_shock | volume_spike | variance_break
    score: float
    value: float
    threshold: float
    direction: int  # +1 up, -1 down, 0 n/a
    detail: str

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def return_shocks(
    ts: IntArray, r: FloatArray, *, lam: float = 0.94, threshold: float = 5.0, warmup: int = 50
) -> tuple[list[Anomaly], FloatArray]:
    """Return shock list and the full z-score series (NaN during warm-up)."""
    if len(r) <= warmup + 1:
        raise InsufficientData(f"return shock detection needs more than {warmup + 1} returns")
    var = ewma(r * r, lam)
    forecast = np.r_[np.nan, var[:-1]]  # σ̂²_{t|t-1}: information up to t-1 only
    with np.errstate(divide="ignore", invalid="ignore"):
        z = r / np.sqrt(forecast)
    z[:warmup] = np.nan
    out = [
        Anomaly(
            ts=int(ts[i]),
            kind="return_shock",
            score=float(abs(z[i])),
            value=float(r[i]),
            threshold=threshold,
            direction=1 if r[i] > 0 else -1,
            detail=f"log return {r[i]:+.4f} = {z[i]:+.1f}× the prior EWMA volatility forecast",
        )
        for i in np.flatnonzero(np.abs(np.nan_to_num(z)) > threshold)
    ]
    return out, z


def volume_spikes(
    ts: IntArray, volume: FloatArray, *, window: int = 168, threshold: float = 6.0
) -> tuple[list[Anomaly], FloatArray]:
    v = np.log(np.maximum(volume, 1e-12))
    med, mad = rolling_mad(v, window, exclusive=True)
    with np.errstate(divide="ignore", invalid="ignore"):
        z = (v - med) / mad
    z[~np.isfinite(z)] = np.nan
    out = [
        Anomaly(
            ts=int(ts[i]),
            kind="volume_spike",
            score=float(z[i]),
            value=float(volume[i]),
            threshold=threshold,
            direction=0,
            detail=f"volume {math.exp(v[i] - med[i]):.1f}× the trailing {window}-bar median",
        )
        for i in np.flatnonzero(np.nan_to_num(z) > threshold)
    ]
    return out, z


def _segment_cost(c2: FloatArray, a: int, b: int) -> float:
    """Gaussian negative log-likelihood (up to constants) of a zero-mean segment [a, b)."""
    n = b - a
    s = (c2[b] - c2[a]) / n
    return n * math.log(max(s, 1e-300))


def variance_breaks(
    ts: IntArray, r: FloatArray, *, min_size: int = 30, max_breaks: int = 10, penalty: float | None = None
) -> list[Anomaly]:
    """Binary segmentation for changes in variance (offline / non-causal)."""
    n = len(r)
    if n < 2 * min_size:
        return []
    x = r - r.mean()
    c2 = np.r_[0.0, np.cumsum(x * x)]
    pen = penalty if penalty is not None else 3.0 * math.log(n)
    segments = [(0, n)]
    breaks: list[tuple[int, float]] = []
    while len(breaks) < max_breaks:
        best: tuple[float, int, int] | None = None  # (gain, segment index, split)
        for si, (a, b) in enumerate(segments):
            if b - a < 2 * min_size:
                continue
            full = _segment_cost(c2, a, b)
            splits = np.arange(a + min_size, b - min_size + 1)
            left_n = splits - a
            right_n = b - splits
            left = left_n * np.log(np.maximum((c2[splits] - c2[a]) / left_n, 1e-300))
            right = right_n * np.log(np.maximum((c2[b] - c2[splits]) / right_n, 1e-300))
            gains = full - (left + right)
            j = int(np.argmax(gains))
            if best is None or gains[j] > best[0]:
                best = (float(gains[j]), si, int(splits[j]))
        if best is None or best[0] < pen:
            break
        gain, si, k = best
        a, b = segments.pop(si)
        segments[si:si] = [(a, k), (k, b)]
        breaks.append((k, gain))
    out: list[Anomaly] = []
    for k, gain in sorted(breaks):
        before = float(np.std(x[max(0, k - min_size) : k]))
        after = float(np.std(x[k : k + min_size]))
        ratio = after / before if before > 0 else float("inf")
        out.append(
            Anomaly(
                ts=int(ts[k]),
                kind="variance_break",
                score=gain,
                value=ratio,
                threshold=pen,
                direction=1 if ratio > 1 else -1,
                detail=f"volatility changes by ×{ratio:.2f} (likelihood gain {gain:.1f} > penalty {pen:.1f})",
            )
        )
    return out


def detect_all(
    bars: Bars, *, shock_threshold: float = 5.0, volume_threshold: float = 6.0, volume_window: int = 168
) -> dict[str, list[Anomaly]]:
    r = bars.log_returns()
    ts = bars.ts[1:]
    shocks, _ = return_shocks(ts, r, threshold=shock_threshold)
    spikes, _ = volume_spikes(bars.ts, bars.volume, window=volume_window, threshold=volume_threshold)
    return {"return_shocks": shocks, "volume_spikes": spikes, "variance_breaks": variance_breaks(ts, r)}


@dataclass(frozen=True)
class DetectionScore:
    true_positives: int
    false_positives: int
    false_negatives: int
    precision: float
    recall: float
    f1: float


def score_detections(detected: IntArray, truth: IntArray, *, tolerance_ms: int) -> DetectionScore:
    """Match detections to ground-truth times within a tolerance (one-to-one, greedy by time)."""
    detected = np.sort(np.asarray(detected, dtype=np.int64))
    truth = np.sort(np.asarray(truth, dtype=np.int64))
    used = np.zeros(len(detected), dtype=bool)
    tp = 0
    for t in truth:
        cand = np.flatnonzero(~used & (np.abs(detected - t) <= tolerance_ms))
        if len(cand):
            used[cand[np.argmin(np.abs(detected[cand] - t))]] = True
            tp += 1
    fp = int((~used).sum())
    fn = len(truth) - tp
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return DetectionScore(tp, fp, fn, precision, recall, f1)
