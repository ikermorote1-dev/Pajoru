"""Data quality assessment for OHLCV series (ARCHITECTURE §6.3).

Quality checks report problems; they never silently drop or "fix" data.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from pydantic import BaseModel, Field

from nexus.core.bars import Bars
from nexus.core.timeutil import iso

MAX_EXAMPLES = 5


class QualityIssue(BaseModel):
    code: str
    severity: str  # info | warning | error
    count: int
    description: str
    examples: list[str] = Field(default_factory=list)


class QualityReport(BaseModel):
    rows: int
    first_ts: int | None
    last_ts: int | None
    expected_rows: int
    missing_rows: int
    coverage: float = Field(description="rows / expected_rows on the regular grid between first and last bar")
    score: float = Field(description="0–100 summary score; 100 means no detected issue")
    issues: list[QualityIssue]

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


def _examples(ts: np.ndarray, mask: np.ndarray) -> list[str]:
    return [iso(int(t)) for t in ts[mask][:MAX_EXAMPLES]]


def assess_quality(bars: Bars, step_ms: int, *, jump_threshold: float = 12.0) -> QualityReport:
    """Run all checks.

    ``jump_threshold`` is in robust standard deviations (median/MAD of log returns).
    """
    n = len(bars)
    issues: list[QualityIssue] = []
    if n == 0:
        return QualityReport(
            rows=0,
            first_ts=None,
            last_ts=None,
            expected_rows=0,
            missing_rows=0,
            coverage=0.0,
            score=0.0,
            issues=[QualityIssue(code="empty", severity="error", count=1, description="series has no rows")],
        )
    ts = bars.ts
    diffs = np.diff(ts)

    non_mono = diffs < 0
    if non_mono.any():
        issues.append(
            QualityIssue(
                code="non_monotonic",
                severity="error",
                count=int(non_mono.sum()),
                description="timestamps go backwards",
                examples=_examples(ts[1:], non_mono),
            )
        )
    dup = diffs == 0
    if dup.any():
        issues.append(
            QualityIssue(
                code="duplicate_ts",
                severity="error",
                count=int(dup.sum()),
                description="duplicate timestamps",
                examples=_examples(ts[1:], dup),
            )
        )
    off_grid = (ts % step_ms) != 0
    if off_grid.any():
        issues.append(
            QualityIssue(
                code="off_grid",
                severity="warning",
                count=int(off_grid.sum()),
                description="timestamps not aligned to the resolution grid",
                examples=_examples(ts, off_grid),
            )
        )

    span = int(ts.max() - ts.min())
    expected = span // step_ms + 1
    unique_rows = len(np.unique(ts))
    missing = max(0, expected - unique_rows)
    if missing:
        gap_mask = diffs > step_ms
        issues.append(
            QualityIssue(
                code="missing_bars",
                severity="warning",
                count=missing,
                description=f"{missing} bars missing on the expected grid ({int(gap_mask.sum())} gaps)",
                examples=_examples(ts[:-1], gap_mask),
            )
        )

    o, h, lo, c = bars.open, bars.high, bars.low, bars.close
    finite = np.isfinite(o) & np.isfinite(h) & np.isfinite(lo) & np.isfinite(c)
    if (~finite).any():
        issues.append(
            QualityIssue(
                code="non_finite",
                severity="error",
                count=int((~finite).sum()),
                description="NaN or infinite prices",
                examples=_examples(ts, ~finite),
            )
        )
    nonpos = finite & ((o <= 0) | (h <= 0) | (lo <= 0) | (c <= 0))
    if nonpos.any():
        issues.append(
            QualityIssue(
                code="non_positive_price",
                severity="error",
                count=int(nonpos.sum()),
                description="zero or negative prices",
                examples=_examples(ts, nonpos),
            )
        )
    eps = 1e-12
    ohlc_bad = finite & ((lo > np.minimum(o, c) * (1 + eps)) | (h < np.maximum(o, c) * (1 - eps)) | (lo > h))
    if ohlc_bad.any():
        issues.append(
            QualityIssue(
                code="ohlc_inconsistent",
                severity="error",
                count=int(ohlc_bad.sum()),
                description="low > min(open, close) or high < max(open, close)",
                examples=_examples(ts, ohlc_bad),
            )
        )
    zero_vol = bars.volume <= 0
    if zero_vol.any():
        issues.append(
            QualityIssue(
                code="zero_volume",
                severity="info",
                count=int(zero_vol.sum()),
                description="bars with zero volume (illiquid period or provider back-fill)",
                examples=_examples(ts, zero_vol),
            )
        )

    valid = finite & ~nonpos
    if valid.sum() > 30:
        lc = np.log(c[valid])
        r = np.diff(lc)
        med = np.median(r)
        mad = np.median(np.abs(r - med)) * 1.4826
        if mad > 0:
            z = np.abs(r - med) / mad
            jumps = z > jump_threshold
            if jumps.any():
                issues.append(
                    QualityIssue(
                        code="extreme_jump",
                        severity="info",
                        count=int(jumps.sum()),
                        description=f"log-return jumps above {jump_threshold:g} robust σ "
                        "(kept; may be genuine market events)",
                        examples=_examples(ts[valid][1:], jumps),
                    )
                )

    penalty = 0.0
    for issue in issues:
        frac = issue.count / max(n, 1)
        weight = {"error": 60.0, "warning": 25.0, "info": 3.0}[issue.severity]
        penalty += weight * min(1.0, frac * 20)
    score = max(0.0, round(100.0 - penalty, 1))
    return QualityReport(
        rows=n,
        first_ts=int(ts.min()),
        last_ts=int(ts.max()),
        expected_rows=int(expected),
        missing_rows=int(missing),
        coverage=round(unique_rows / expected, 6) if expected else 0.0,
        score=score,
        issues=issues,
    )
