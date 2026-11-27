"""Event studies on returns and volatility (System 07).

For each event at bar index e:

* baseline window  [e − baseline_bars − gap, e − gap)  (pre-event, excludes a gap)
* event window     [e − pre, e + post]   (offset 0 = the bar that contains the event)

Abnormal return  = r_t − mean(baseline returns)
CAR path         = cumulative abnormal return over the event window
Volatility ratio = std(returns in [e, e + post]) / std(baseline returns)

Significance of the average log volatility ratio across events is assessed with a
**placebo distribution**: the same statistic computed on randomly drawn non-event
dates (same number of events, excluding windows around real events). The empirical
p-value is the share of placebo draws at least as extreme as the observed value.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy import stats

from nexus.core.bars import Bars, FloatArray, IntArray
from nexus.core.errors import InsufficientData


@dataclass(frozen=True)
class EventWindow:
    event_ts: int
    index: int
    car: FloatArray  # length pre + post + 1
    vol_ratio: float
    volume_ratio: float
    post_return: float
    post_max_drawdown: float
    baseline_vol: float


@dataclass
class StudyResult:
    offsets: list[int]
    events: list[EventWindow]
    skipped: list[dict[str, object]]
    mean_car: FloatArray
    car_ci_low: FloatArray
    car_ci_high: FloatArray
    mean_log_vol_ratio: float
    t_stat_log_vol: float
    t_p_value: float
    placebo_p_value: float | None
    placebo_draws: int
    mean_post_return: float
    post_return_p_value: float
    extras: dict[str, object] = field(default_factory=dict)


def _window(bars: Bars, r: FloatArray, e: int, pre: int, post: int, baseline: int, gap: int) -> EventWindow | None:
    """Window around return index ``e`` (the return of the bar that contains the event).

    Offsets run from −pre to +post; offset 0 is the event bar. ``r[i]`` is the return of bar i+1.
    """
    b0, b1 = e - gap - baseline, e - gap
    if b0 < 0 or e + post >= len(r) or e - pre < 0:
        return None
    base = r[b0:b1]
    mu, sd = float(base.mean()), float(base.std(ddof=1))
    if sd <= 0:
        return None
    seg = r[e - pre : e + post + 1] - mu
    post_r = r[e : e + post + 1]  # event bar and the following `post` bars
    vol_base = bars.volume[b0 + 1 : b1 + 1].mean()
    vol_post = bars.volume[e + 1 : e + post + 2].mean()
    path = np.cumsum(post_r)
    peak = np.maximum.accumulate(np.r_[0.0, path])
    dd = float(np.max(1 - np.exp(np.r_[0.0, path] - peak)))
    return EventWindow(
        event_ts=int(bars.ts[e + 1]),
        index=e,
        car=np.cumsum(seg),
        vol_ratio=float(post_r.std(ddof=1) / sd) if len(post_r) > 1 else float("nan"),
        volume_ratio=float(vol_post / vol_base) if vol_base > 0 else float("nan"),
        post_return=float(post_r.sum()),
        post_max_drawdown=dd,
        baseline_vol=sd,
    )


def event_study(
    bars: Bars,
    event_times: list[int],
    *,
    pre: int = 24,
    post: int = 24,
    baseline: int = 168,
    gap: int = 6,
    placebo_draws: int = 500,
    seed: int = 0,
) -> StudyResult:
    """Run an event study. ``event_times`` are epoch ms; each maps to the bar containing it."""
    if len(bars) < baseline + pre + post + gap + 10:
        raise InsufficientData("series too short for the requested event windows")
    r = np.diff(np.log(bars.close))  # r[i] is the return of bar i+1
    windows: list[EventWindow] = []
    skipped: list[dict[str, object]] = []
    for t in sorted(set(event_times)):
        bar = int(np.searchsorted(bars.ts, t, side="right")) - 1  # bar containing t
        e = bar - 1  # return index of that bar
        if bar < 1 or t > bars.ts[-1]:
            skipped.append({"ts": t, "reason": "outside data range"})
            continue
        w = _window(bars, r, e, pre, post, baseline, gap)
        if w is None:
            skipped.append({"ts": t, "reason": "insufficient data around the event"})
            continue
        windows.append(w)
    if not windows:
        raise InsufficientData("no event had enough data for the requested windows", details={"skipped": skipped})
    cars = np.vstack([w.car for w in windows])
    n = len(windows)
    mean_car = cars.mean(axis=0)
    if n > 1:
        se = cars.std(axis=0, ddof=1) / math.sqrt(n)
        tcrit = stats.t.ppf(0.975, n - 1)
    else:
        se = np.full(cars.shape[1], np.nan)
        tcrit = float("nan")
    log_vr = np.log(np.array([w.vol_ratio for w in windows]))
    log_vr = log_vr[np.isfinite(log_vr)]
    if len(log_vr) > 1:
        t_res = stats.ttest_1samp(log_vr, 0.0)
        t_stat, t_p = float(t_res.statistic), float(t_res.pvalue)
    else:
        t_stat, t_p = float("nan"), float("nan")
    post_returns = np.array([w.post_return for w in windows])
    pr_p = float(stats.ttest_1samp(post_returns, 0.0).pvalue) if n > 2 else float("nan")

    # placebo distribution of the mean log volatility ratio
    placebo_p: float | None = None
    draws = 0
    lo_idx, hi_idx = baseline + gap + pre + 1, len(r) - post - 1
    excluded = np.zeros(len(r), dtype=bool)
    for w in windows:
        excluded[max(0, w.index - baseline - gap) : w.index + post + 1] = True
    candidates = np.array([i for i in range(lo_idx, hi_idx) if not excluded[i]])
    if placebo_draws > 0 and len(candidates) >= n * 3 and len(log_vr) > 0:
        rng = np.random.Generator(np.random.PCG64(seed))
        obs = float(log_vr.mean())
        null = np.empty(placebo_draws)
        for k in range(placebo_draws):
            idx = rng.choice(candidates, size=n, replace=False)
            vals = []
            for i in idx:
                pw = _window(bars, r, int(i), pre, post, baseline, gap)
                if pw is not None and np.isfinite(pw.vol_ratio) and pw.vol_ratio > 0:
                    vals.append(math.log(pw.vol_ratio))
            null[k] = np.mean(vals) if vals else np.nan
        null = null[np.isfinite(null)]
        draws = len(null)
        if draws:
            placebo_p = float((np.sum(np.abs(null) >= abs(obs)) + 1) / (draws + 1))
    return StudyResult(
        offsets=list(range(-pre, post + 1)),
        events=windows,
        skipped=skipped,
        mean_car=mean_car,
        car_ci_low=mean_car - tcrit * se,
        car_ci_high=mean_car + tcrit * se,
        mean_log_vol_ratio=float(log_vr.mean()) if len(log_vr) else float("nan"),
        t_stat_log_vol=t_stat,
        t_p_value=t_p,
        placebo_p_value=placebo_p,
        placebo_draws=draws,
        mean_post_return=float(post_returns.mean()),
        post_return_p_value=pr_p,
    )


def bar_index_of(ts: IntArray, t: int) -> int:
    return int(np.searchsorted(ts, t, side="right")) - 1
