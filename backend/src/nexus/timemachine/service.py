"""Financial Time Machine (System 03): point-in-time replay sessions and period comparison.

Frames are built **only** through :class:`PointInTimeView`: bars after the cursor cannot be
read, events appear at ``known_at`` (scheduled events as *upcoming*), and every derived
indicator is causal (EWMA volatility, trailing return, running drawdown, shock z-score).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from sqlalchemy.orm import Session

from nexus.core.epistemics import MethodCard, Status, register
from nexus.core.errors import NotFound, PermissionDenied, ValidationFailed
from nexus.core.hashing import snapshot_hash
from nexus.core.numerics import ewma
from nexus.core.serialize import jsonable
from nexus.core.timeutil import periods_per_year, resolution_ms
from nexus.data.access import load_window
from nexus.data.pit import PointInTimeView
from nexus.data.registry import get_series, load_bars
from nexus.db.models import ReplaySession
from nexus.events.service import event_out

REPLAY = register(
    MethodCard(
        id="timemachine.frame",
        name="Point-in-time replay frame",
        system="time_machine",
        status=Status.OBSERVED,
        summary="Bars visible at the cursor plus causal indicators computed from those bars only (EWMA volatility, "
        "trailing return, running drawdown, return-shock z-score) and the events knowable at the cursor.",
        limitations=(
            "Indicators need a warm-up: the first bars of a session have wider uncertainty.",
            "Data revisions after the fact are not modelled; the provider's current data is replayed.",
        ),
    )
)
COMPARE = register(
    MethodCard(
        id="timemachine.compare",
        name="Historical period comparison",
        system="time_machine",
        status=Status.CALCULATED,
        summary="Aligns several periods on elapsed bars, normalises each price path to 1.0 at its start and compares "
        "volatility, drawdown and return.",
    )
)

MAX_SERIES = 8


def create_session(
    s: Session,
    owner_id: str | None,
    *,
    name: str,
    series_ids: list[int],
    start: int,
    end: int,
    speed: float,
    lookback: int,
) -> ReplaySession:
    if not 1 <= len(series_ids) <= MAX_SERIES:
        raise ValidationFailed(f"a replay needs 1–{MAX_SERIES} series")
    if end <= start:
        raise ValidationFailed("end must be after start")
    snaps = []
    for sid in series_ids:
        ser = get_series(s, sid)
        if ser.kind != "ohlcv":
            raise ValidationFailed(f"series {sid} is not OHLCV")
        b = load_bars(s, sid, start, end)
        if len(b) < 10:
            raise ValidationFailed(f"series {sid} has fewer than 10 bars in the replay range")
        snaps.append(
            {
                "series_id": sid,
                "series_key": ser.key,
                "rows": len(b),
                "sha256": snapshot_hash(ser.key, b.ts, b.columns()),
            }
        )
    rs = ReplaySession(
        owner_id=owner_id,
        name=name,
        series_ids=series_ids,
        start_ts=start,
        end_ts=end,
        cursor_ts=start,
        speed=speed,
        lookback_bars=lookback,
        notes=[],
        snapshots=snaps,
    )
    s.add(rs)
    s.flush()
    return rs


def get_session_row(s: Session, session_id: str, user_id: str | None) -> ReplaySession:
    rs = s.get(ReplaySession, session_id)
    if rs is None:
        raise NotFound("replay session not found")
    if rs.owner_id is not None and rs.owner_id != user_id:
        raise PermissionDenied("not your replay session")
    return rs


def session_out(rs: ReplaySession) -> dict[str, Any]:
    return {
        "id": rs.id,
        "name": rs.name,
        "series_ids": rs.series_ids,
        "start": rs.start_ts,
        "end": rs.end_ts,
        "cursor": rs.cursor_ts,
        "speed": rs.speed,
        "lookback": rs.lookback_bars,
        "notes": rs.notes,
        "snapshots": rs.snapshots,
        "created_at": rs.created_at,
        "updated_at": rs.updated_at,
    }


def _indicators(close: np.ndarray, ppy: float) -> dict[str, float | None]:
    if len(close) < 3:
        return {"ewma_vol": None, "return_24": None, "drawdown": None, "shock_z": None}
    r = np.diff(np.log(close))
    var = ewma(r * r, 0.94)
    prior = var[-2] if len(var) > 1 else var[-1]
    z = float(r[-1] / math.sqrt(prior)) if prior > 0 else None
    k = min(24, len(close) - 1)
    peak = float(np.max(close))
    return {
        "ewma_vol": float(math.sqrt(var[-1] * ppy)),
        "return_24": float(close[-1] / close[-1 - k] - 1),
        "drawdown": float(1 - close[-1] / peak),
        "shock_z": z,
    }


def frame(s: Session, rs: ReplaySession, cursor: int, *, include_upcoming: bool = True) -> dict[str, Any]:
    if not rs.start_ts <= cursor <= rs.end_ts:
        raise ValidationFailed("cursor outside the session range", details={"start": rs.start_ts, "end": rs.end_ts})
    view = PointInTimeView(s, cursor)
    series_frames = []
    for sid in rs.series_ids:
        ser = get_series(s, int(sid))
        bars = view.recent_bars(int(sid), rs.lookback_bars)
        assert len(bars) == 0 or int(bars.ts.max()) <= cursor  # point-in-time invariant
        ppy = periods_per_year(ser.resolution)
        series_frames.append(
            {
                "series_id": ser.id,
                "symbol": ser.symbol,
                "synthetic": ser.synthetic,
                "resolution": ser.resolution,
                "bars": [
                    [
                        int(bars.ts[i]),
                        float(bars.open[i]),
                        float(bars.high[i]),
                        float(bars.low[i]),
                        float(bars.close[i]),
                        float(bars.volume[i]),
                    ]
                    for i in range(len(bars))
                ],
                "indicators": _indicators(bars.close, ppy) if len(bars) else None,
            }
        )
    events = view.events(rs.start_ts - 30 * 86_400_000, include_upcoming_scheduled=include_upcoming)
    ev_out = []
    for e in events:
        d = event_out(e)
        d["upcoming"] = e.occurs_at > cursor
        ev_out.append(d)
    progress = (cursor - rs.start_ts) / max(1, rs.end_ts - rs.start_ts)
    return {
        "session_id": rs.id,
        "cursor": cursor,
        "progress": progress,
        "series": series_frames,
        "events": ev_out,
        "status": "observed",
        "method_id": REPLAY.id,
    }


def ephemeral_frame(
    s: Session, series_ids: list[int], start: int, end: int, cursor: int, lookback: int
) -> dict[str, Any]:
    """The same point-in-time frame as a session frame, for a caller that does not save a session.

    Nothing is persisted (no notes, no stored snapshot); the read scope is enough. Saved sessions remain the
    reproducible form because they record the SHA-256 of the replayed data.
    """
    if not 1 <= len(series_ids) <= MAX_SERIES:
        raise ValidationFailed(f"a replay needs 1–{MAX_SERIES} series")
    if end <= start:
        raise ValidationFailed("end must be after start")
    for sid in series_ids:
        if get_series(s, sid).kind != "ohlcv":
            raise ValidationFailed(f"series {sid} is not OHLCV")
    transient = ReplaySession(
        name="ephemeral",
        series_ids=series_ids,
        start_ts=start,
        end_ts=end,
        cursor_ts=cursor,
        speed=1.0,
        lookback_bars=lookback,
        notes=[],
    )
    out = frame(s, transient, cursor)
    out["session_id"] = None
    return out


def step_ms(s: Session, rs: ReplaySession) -> int:
    return min(resolution_ms(get_series(s, int(sid)).resolution) for sid in rs.series_ids)


def compare_periods(s: Session, series_id: int, periods: list[dict[str, Any]]) -> Any:
    if not 2 <= len(periods) <= 8:
        raise ValidationFailed("compare 2–8 periods")
    out = []
    snaps = []
    for p in periods:
        w = load_window(s, series_id, int(p["start"]), int(p["end"]), min_bars=5)
        c = w.bars.close
        r = np.diff(np.log(c))
        ppy = periods_per_year(w.resolution)
        peak = np.maximum.accumulate(c)
        out.append(
            {
                "label": p.get("label") or f"{p['start']}",
                "start": int(w.bars.ts[0]),
                "end": int(w.bars.ts[-1]),
                "bars": len(c),
                "normalised_path": (c / c[0]).tolist(),
                "total_return": float(c[-1] / c[0] - 1),
                "annual_vol": float(r.std(ddof=1) * math.sqrt(ppy)) if len(r) > 1 else None,
                "max_drawdown": float(np.max(1 - c / peak)),
                "worst_bar": float(r.min()) if len(r) else None,
            }
        )
        snaps.append(w.snapshot.sha256)
    return COMPARE.result(
        jsonable({"series_id": series_id, "periods": out}),
        parameters={"series_id": series_id, "periods": periods},
        snapshots=snaps,
    )
