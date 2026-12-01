"""Discipline checks from an account's own trades: what happens after a loss.

Three patterns that lose evaluations and that the fills show directly:

* quick re-entries: a trade opened soon after a losing trade closed, compared with every other trade;
* sizing after a loss: the risk taken on the trade that follows a loss, against the one that follows a win;
* streaks: the longest runs of losing and winning trades.

Every figure is a plain count or average of the trades. A comparison needs at least ``MIN_GROUP`` trades on
each side; with fewer it says so instead of guessing.
"""

from __future__ import annotations

import statistics
from bisect import bisect_right
from typing import Any

from nexus.risk.mfp_history import RoundTrip

QUICK_MINUTES = 30
MIN_GROUP = 5
GAP_R = 0.25  # a difference in mean R smaller than this is reported as no clear difference


def _risk_usd(t: RoundTrip) -> float | None:
    """1 R in dollars when the trade has an R, else its notional (only used for ratios between trades)."""
    if t.r:
        return abs(t.net / t.r)
    return abs(t.entry_price * t.size) or None


def _mean(xs: list[float]) -> float | None:
    return statistics.fmean(xs) if xs else None


def _compare(a: list[float], b: list[float]) -> tuple[str, float | None]:
    """Verdict on mean R of group a against group b."""
    if len(a) < MIN_GROUP or len(b) < MIN_GROUP:
        return "too_few", None
    gap = statistics.fmean(a) - statistics.fmean(b)
    return ("worse" if gap < -GAP_R else "better" if gap > GAP_R else "similar"), gap


def discipline(trades: list[RoundTrip]) -> dict[str, Any]:
    closed = sorted((t for t in trades if t.closed_at), key=lambda t: (t.closed_at, t.opened_at))
    n = len(closed)

    # streaks by sign of the net result, in order of closing
    longest = {"loss": 0, "win": 0}
    run_sign, run = 0, 0
    for t in closed:
        sign = 1 if t.net > 0 else -1 if t.net < 0 else 0
        run = run + 1 if sign == run_sign and sign != 0 else (1 if sign != 0 else 0)
        run_sign = sign
        if sign < 0:
            longest["loss"] = max(longest["loss"], run)
        elif sign > 0:
            longest["win"] = max(longest["win"], run)

    # for each trade: the last trade that had closed when it opened
    quick: list[RoundTrip] = []
    after_loss: list[RoundTrip] = []
    after_win: list[RoundTrip] = []
    close_times = [t.closed_at for t in closed]
    for t in closed:
        i = bisect_right(close_times, t.opened_at) - 1
        while i >= 0 and closed[i] is t:
            i -= 1
        if i < 0:
            continue
        prev = closed[i]
        if prev.net < 0:
            after_loss.append(t)
            if (t.opened_at - prev.closed_at) <= QUICK_MINUTES * 60_000:
                quick.append(t)
        elif prev.net > 0:
            after_win.append(t)

    def rs(ts: list[RoundTrip]) -> list[float]:
        return [float(t.r) for t in ts if t.r is not None]

    quick_ids = {id(t) for t in quick}
    rest = [t for t in closed if id(t) not in quick_ids]
    q_verdict, q_gap = _compare(rs(quick), rs(rest))

    risk_loss = [r for t in after_loss if (r := _risk_usd(t))]
    risk_win = [r for t in after_win if (r := _risk_usd(t))]
    size_ratio = (
        statistics.median(risk_loss) / statistics.median(risk_win)
        if len(risk_loss) >= MIN_GROUP and len(risk_win) >= MIN_GROUP and statistics.median(risk_win) > 0
        else None
    )
    a_verdict, a_gap = _compare(rs(after_loss), rs(after_win))

    return {
        "trades": n,
        "min_group": MIN_GROUP,
        "quick_reentry": {
            "minutes": QUICK_MINUTES,
            "count": len(quick),
            "mean_r": _mean(rs(quick)),
            "net": round(sum(t.net for t in quick), 2),
            "rest_mean_r": _mean(rs(rest)),
            "verdict": q_verdict,
            "gap_r": q_gap,
        },
        "after_loss": {
            "count": len(after_loss),
            "mean_r": _mean(rs(after_loss)),
            "after_win_count": len(after_win),
            "after_win_mean_r": _mean(rs(after_win)),
            "verdict": a_verdict,
            "gap_r": a_gap,
            # > 1: the trade after a loss risks more than the trade after a win (median 1 R in dollars)
            "size_ratio": size_ratio,
        },
        "streaks": {"longest_losing": longest["loss"], "longest_winning": longest["win"]},
    }
