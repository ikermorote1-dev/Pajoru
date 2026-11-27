"""Acceptance B-4: every injected defect is detected."""

from __future__ import annotations

import numpy as np

from nexus.core.bars import Bars
from nexus.data.quality import assess_quality

H = 3_600_000


def _clean(n: int = 500) -> Bars:
    rng = np.random.default_rng(3)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    open_ = np.r_[100.0, close[:-1]]
    high = np.maximum(open_, close) * 1.002
    low = np.minimum(open_, close) * 0.998
    return Bars(
        ts=np.arange(n, dtype=np.int64) * H,
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=np.full(n, 10.0),
    )


def test_clean_series_scores_100() -> None:
    rep = assess_quality(_clean(), H)
    assert rep.score == 100.0 and rep.issues == [] and rep.coverage == 1.0


def test_all_injected_defects_detected() -> None:
    b = _clean()
    ts = b.ts.copy()
    ts[50] = ts[49]  # duplicate
    ts[120] += 1234  # off grid
    close = b.close.copy()
    close[200] = -1.0  # non-positive price
    low = b.low.copy()
    low[300] = b.high[300] * 1.5  # OHLC violation
    vol = b.volume.copy()
    vol[400:405] = 0.0  # zero volume
    close[450] = close[449] * 3.0  # extreme jump
    keep = np.ones(len(ts), dtype=bool)
    keep[250:260] = False  # gap of 10 bars
    raw = Bars(
        ts=ts[keep],
        open=b.open[keep],
        high=np.maximum(b.high, close)[keep],
        low=low[keep],
        close=close[keep],
        volume=vol[keep],
    )
    rep = assess_quality(raw, H)
    codes = {i.code for i in rep.issues}
    expected = {
        "duplicate_ts",
        "off_grid",
        "non_positive_price",
        "ohlc_inconsistent",
        "zero_volume",
        "extreme_jump",
        "missing_bars",
    }
    assert expected <= codes, f"missed: {expected - codes}"
    assert rep.score < 100.0
    missing = next(i for i in rep.issues if i.code == "missing_bars")
    assert missing.count >= 10


def test_empty_series() -> None:
    assert assess_quality(Bars.empty(), H).score == 0.0
