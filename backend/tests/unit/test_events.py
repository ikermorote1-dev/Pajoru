"""Acceptance C-3: seed integrity, event-study power and placebo calibration."""

from __future__ import annotations

import numpy as np

from nexus.core.bars import Bars
from nexus.core.timeutil import to_ms
from nexus.events.seed import all_seed_rows
from nexus.events.study import event_study

H = 3_600_000


def test_every_seed_event_has_source_and_times() -> None:
    rows = all_seed_rows()
    assert len(rows) >= 40
    slugs = set()
    for r in rows:
        assert r["source_name"], r["slug"]
        assert r["occurs_at"] and r["known_at"] and r["precision"] in {"minute", "hour", "day"}
        assert r["slug"] not in slugs
        slugs.add(r["slug"])
        if not r["scheduled"]:
            assert r["known_at"] >= r["occurs_at"], f"unscheduled event known in advance: {r['slug']}"
        assert r["known_at"] <= r["occurs_at"] or not r["scheduled"]


def test_fomc_times_respect_daylight_saving() -> None:
    rows = {r["slug"]: r for r in all_seed_rows()}
    winter = rows["fomc-2024-01-31"]["occurs_at"]  # EST: 14:00 = 19:00 UTC
    summer = rows["fomc-2024-06-12"]["occurs_at"]  # EDT: 14:00 = 18:00 UTC
    assert winter == to_ms("2024-01-31T19:00:00Z")
    assert summer == to_ms("2024-06-12T18:00:00Z")


def _bars_with_vol_events(n: int, events: list[int], seed: int, boost: float) -> Bars:
    rng = np.random.default_rng(seed)
    sigma = np.full(n, 0.01)
    for e in events:
        sigma[e : e + 25] *= boost
    r = rng.standard_normal(n) * sigma
    close = 100 * np.exp(np.cumsum(r))
    return Bars(
        ts=np.arange(n, dtype=np.int64) * H,
        open=np.r_[100, close[:-1]],
        high=close * 1.001,
        low=close * 0.999,
        close=close,
        volume=np.ones(n),
    )


def test_event_study_detects_abnormal_volatility() -> None:
    events = list(range(1000, 9000, 400))
    bars = _bars_with_vol_events(10_000, events, 0, boost=2.5)
    res = event_study(bars, [int(bars.ts[e]) for e in events], placebo_draws=200)
    assert len(res.events) == len(events)
    assert np.exp(res.mean_log_vol_ratio) > 2.0
    assert res.t_p_value < 0.01
    assert res.placebo_p_value is not None and res.placebo_p_value < 0.01


def test_placebo_dates_are_not_significant_at_nominal_rate() -> None:
    """With no effect, p < 0.05 should occur in roughly 5 % of studies."""
    rejections = 0
    trials = 40
    for k in range(trials):
        bars = _bars_with_vol_events(6000, [], k, boost=1.0)
        fake = [int(bars.ts[i]) for i in range(800, 5200, 400)]
        res = event_study(bars, fake, placebo_draws=0)
        rejections += res.t_p_value < 0.05
    assert rejections <= 6  # ~5 % expected; generous bound for 40 trials


def test_events_outside_range_are_skipped() -> None:
    bars = _bars_with_vol_events(2000, [], 1, 1.0)
    res = event_study(bars, [int(bars.ts[1000]), int(bars.ts[-1]) + 10 * H, int(bars.ts[5])], placebo_draws=0)
    assert len(res.events) == 1 and len(res.skipped) == 2
