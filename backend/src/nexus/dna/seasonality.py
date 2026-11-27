"""Time-of-day and day-of-week behaviour (System 01). All times are UTC."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.stats import kruskal

from nexus.core.bars import FloatArray, IntArray
from nexus.core.errors import InsufficientData
from nexus.core.timeutil import DAY_MS, HOUR_MS

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


@dataclass(frozen=True)
class HourProfile:
    hour: int
    count: int
    mean_abs_return: float
    se_abs_return: float
    realized_vol: float
    mean_return: float
    relative_volume: float


@dataclass(frozen=True)
class SeasonalityResult:
    hours: list[HourProfile]
    heatmap: list[list[float | None]]  # [weekday][hour] mean |r| relative to overall mean
    heatmap_counts: list[list[int]]
    kruskal_h: float
    kruskal_p: float
    peak_hour: int
    trough_hour: int
    peak_to_trough: float


def hour_of_day(ts: IntArray) -> IntArray:
    out: IntArray = ((ts // HOUR_MS) % 24).astype(np.int64)
    return out


def weekday(ts: IntArray) -> IntArray:
    # 1970-01-01 was a Thursday (index 3 with Monday = 0)
    out: IntArray = (((ts // DAY_MS) + 3) % 7).astype(np.int64)
    return out


def seasonality(ts: IntArray, r: FloatArray, volume: FloatArray | None = None) -> SeasonalityResult:
    """Profiles of |return|, volatility and volume by UTC hour; Kruskal–Wallis test across hours."""
    if len(r) < 24 * 14:
        raise InsufficientData("seasonality needs at least 14 days of intraday data")
    h = hour_of_day(ts)
    wd = weekday(ts)
    a = np.abs(r)
    overall = float(a.mean())
    vol_mean = float(np.mean(volume)) if volume is not None and len(volume) else 0.0
    hours: list[HourProfile] = []
    groups = []
    for hr in range(24):
        m = h == hr
        cnt = int(m.sum())
        if cnt < 2:
            raise InsufficientData("data must be intraday (each UTC hour needs observations)")
        groups.append(a[m])
        hours.append(
            HourProfile(
                hour=hr,
                count=cnt,
                mean_abs_return=float(a[m].mean()),
                se_abs_return=float(a[m].std(ddof=1) / np.sqrt(cnt)),
                realized_vol=float(np.sqrt(np.mean(r[m] ** 2))),
                mean_return=float(r[m].mean()),
                relative_volume=float(np.mean(volume[m]) / vol_mean)
                if volume is not None and vol_mean
                else 1.0,
            )
        )
    stat, p = kruskal(*groups)
    heat: list[list[float | None]] = []
    counts: list[list[int]] = []
    for d in range(7):
        row: list[float | None] = []
        crow: list[int] = []
        for hr in range(24):
            m = (wd == d) & (h == hr)
            c = int(m.sum())
            crow.append(c)
            row.append(float(a[m].mean() / overall) if c else None)
        heat.append(row)
        counts.append(crow)
    means = np.array([hp.mean_abs_return for hp in hours])
    return SeasonalityResult(
        hours=hours,
        heatmap=heat,
        heatmap_counts=counts,
        kruskal_h=float(stat),
        kruskal_p=float(p),
        peak_hour=int(means.argmax()),
        trough_hour=int(means.argmin()),
        peak_to_trough=float(means.max() / means.min()) if means.min() > 0 else float("inf"),
    )
