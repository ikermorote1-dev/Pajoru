"""Event Intelligence service (System 07)."""

from __future__ import annotations

import re
from typing import Any, cast

import numpy as np
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from nexus.core.epistemics import MethodCard, Result, Status, Uncertainty, register
from nexus.core.errors import NotFound, ValidationFailed
from nexus.core.serialize import jsonable
from nexus.core.timeutil import iso
from nexus.data.access import load_window
from nexus.data.providers.synthetic import ground_truth
from nexus.db.models import Event
from nexus.dna.anomalies import return_shocks
from nexus.events.study import event_study

EVENT_STUDY = register(
    MethodCard(
        id="events.event_study",
        name="Event study: abnormal returns and volatility",
        system="event_intelligence",
        status=Status.ESTIMATED,
        summary="Cumulative abnormal returns against a pre-event baseline mean, post-event volatility ratio "
        "(event bar + post window vs baseline), t-tests across events and a placebo test on random "
        "non-event dates.",
        assumptions=(
            "Baseline window is representative of normal behaviour.",
            "Events are sufficiently separated; overlapping windows weaken the tests.",
        ),
        limitations=(
            "Association around an event is not proof that the event caused the move.",
            "Event times with day precision blur intraday effects.",
            "Few events give wide intervals; the placebo p-value is reported to guard against chance.",
        ),
        references=("MacKinlay (1997) Event Studies in Economics and Finance",),
    )
)

CATEGORIES = (
    "monetary_policy",
    "protocol",
    "regulation",
    "crypto_failure",
    "banking",
    "stablecoin",
    "politics",
    "security",
    "market_structure",
    "market_shock",
    "macro_release",
    "other",
)
SLUG_RE = re.compile(r"[^a-z0-9]+")


def event_out(e: Event) -> dict[str, Any]:
    return {
        "id": e.id,
        "slug": e.slug,
        "title": e.title,
        "category": e.category,
        "description": e.description,
        "occurs_at": e.occurs_at,
        "occurs": iso(e.occurs_at),
        "known_at": e.known_at,
        "precision": e.precision,
        "scheduled": e.scheduled,
        "assets": e.assets,
        "origin": e.origin,
        "source_name": e.source_name,
        "source_url": e.source_url,
        "verification": e.verification,
        "tags": e.tags,
        "status": "observed" if e.origin == "documented" else ("calculated" if e.origin == "detected" else "simulated"),
    }


def list_events(
    s: Session,
    *,
    category: str | None = None,
    origin: str | None = None,
    start: int | None = None,
    end: int | None = None,
    q: str | None = None,
    limit: int = 500,
) -> list[Event]:
    stmt = select(Event).order_by(Event.occurs_at)
    if category:
        stmt = stmt.where(Event.category == category)
    if origin:
        stmt = stmt.where(Event.origin == origin)
    if start is not None:
        stmt = stmt.where(Event.occurs_at >= start)
    if end is not None:
        stmt = stmt.where(Event.occurs_at <= end)
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(or_(Event.title.ilike(like), Event.description.ilike(like)))
    return list(s.scalars(stmt.limit(min(limit, 2000))))


def create_documented(s: Session, data: dict[str, Any], user_id: str | None) -> Event:
    if not data.get("source_name"):
        raise ValidationFailed("documented events require a source (source_name)")
    if data.get("category") not in CATEGORIES:
        raise ValidationFailed("unknown category", details={"categories": list(CATEGORIES)})
    occurs = int(data["occurs_at"])
    known = int(data.get("known_at") or occurs)
    if not data.get("scheduled") and known < occurs:
        raise ValidationFailed("an unscheduled event cannot be known before it occurs")
    slug = SLUG_RE.sub("-", f"{data['title']}-{iso(occurs)[:10]}".lower()).strip("-")[:110]
    if s.scalar(select(Event).where(Event.slug == slug)) is not None:
        raise ValidationFailed("an event with this title and date already exists")
    ev = Event(
        slug=slug,
        title=data["title"],
        category=data["category"],
        description=data.get("description"),
        occurs_at=occurs,
        known_at=known,
        precision=data.get("precision", "day"),
        scheduled=bool(data.get("scheduled")),
        assets=data.get("assets") or ["*"],
        origin="documented",
        source_name=data["source_name"],
        source_url=data.get("source_url"),
        verification="user_submitted",
        tags=data.get("tags") or [],
        created_by=user_id,
    )
    s.add(ev)
    s.flush()
    return ev


def promote_anomalies(s: Session, series_id: int, *, threshold: float = 8.0, user_id: str | None = None) -> list[Event]:
    """Record large return shocks as *detected* events (status: calculated, cause unknown)."""
    w = load_window(s, series_id, min_bars=100)
    shocks, _ = return_shocks(w.bars.ts[1:], w.bars.log_returns(), threshold=threshold)
    created: list[Event] = []
    for a in shocks:
        slug = f"detected-{w.series.id}-{a.ts}"
        if s.scalar(select(Event).where(Event.slug == slug)) is not None:
            continue
        ev = Event(
            slug=slug,
            title=f"Detected {a.score:.1f}σ return shock on {w.series.symbol}",
            category="market_shock",
            description=a.detail + ". Cause: unknown (statistical detection only).",
            occurs_at=a.ts,
            known_at=a.ts,
            precision="hour",
            scheduled=False,
            assets=[w.series.symbol],
            origin="synthetic" if w.synthetic else "detected",
            source_name=f"Pajoru anomaly detector on series {w.series.key}",
            verification="calculated",
            tags=["detected"],
            created_by=user_id,
        )
        s.add(ev)
        created.append(ev)
    s.flush()
    return created


def study(
    s: Session,
    series_ids: list[int],
    *,
    event_ids: list[str] | None = None,
    category: str | None = None,
    synthetic_truth: bool = False,
    pre: int = 24,
    post: int = 24,
    baseline: int = 168,
    gap: int = 6,
    placebo_draws: int = 300,
    seed: int = 0,
) -> Result[dict[str, Any]]:
    if not series_ids:
        raise ValidationFailed("at least one series is required")
    if len(series_ids) > 12:
        raise ValidationFailed("at most 12 series per study")
    windows = [load_window(s, sid, min_bars=baseline + pre + post + 50) for sid in series_ids]
    events: list[dict[str, Any]]
    if synthetic_truth:
        if not all(w.series.provider == "synthetic" for w in windows):
            raise ValidationFailed("synthetic ground-truth events only apply to synthetic series")
        gt = cast(list[dict[str, Any]], ground_truth()["shocks"])
        events = [
            {"id": f"truth-{g['ts']}", "title": f"generator {g['kind']}", "occurs_at": g["ts"]}
            for g in gt
            if g["kind"] == "market_jump"
        ]
    else:
        stmt = select(Event)
        if event_ids:
            stmt = stmt.where(Event.id.in_(event_ids))
        elif category:
            stmt = stmt.where(Event.category == category)
        else:
            raise ValidationFailed("provide event_ids, category or synthetic_truth")
        events = [event_out(e) for e in s.scalars(stmt.order_by(Event.occurs_at))]
    if not events:
        raise NotFound("no matching events")
    per_asset: list[dict[str, Any]] = []
    for w in windows:
        res = event_study(
            w.bars,
            [int(e["occurs_at"]) for e in events],
            pre=pre,
            post=post,
            baseline=baseline,
            gap=gap,
            placebo_draws=placebo_draws,
            seed=seed,
        )
        bar_ms = int(w.bars.ts[1] - w.bars.ts[0])
        per_asset.append(
            {
                "series_id": w.series.id,
                "symbol": w.series.symbol,
                "synthetic": w.synthetic,
                "bar_ms": bar_ms,
                "n_events": len(res.events),
                "skipped": res.skipped,
                "offsets": res.offsets,
                "mean_car": res.mean_car,
                "car_ci_low": res.car_ci_low,
                "car_ci_high": res.car_ci_high,
                "mean_log_vol_ratio": res.mean_log_vol_ratio,
                "mean_vol_ratio": float(np.exp(res.mean_log_vol_ratio))
                if np.isfinite(res.mean_log_vol_ratio)
                else None,
                "t_stat_log_vol": res.t_stat_log_vol,
                "t_p_value": res.t_p_value,
                "placebo_p_value": res.placebo_p_value,
                "placebo_draws": res.placebo_draws,
                "mean_post_return": res.mean_post_return,
                "post_return_p_value": res.post_return_p_value,
                "events": [
                    {
                        "event_ts": ew.event_ts,
                        "vol_ratio": ew.vol_ratio,
                        "volume_ratio": ew.volume_ratio,
                        "post_return": ew.post_return,
                        "post_max_drawdown": ew.post_max_drawdown,
                    }
                    for ew in res.events
                ],
            }
        )
    value = {
        "events": [{"id": e["id"], "title": e["title"], "occurs_at": e["occurs_at"]} for e in events],
        "assets": per_asset,
        "windows": {"pre": pre, "post": post, "baseline": baseline, "gap": gap},
    }
    warnings = sorted({x for w in windows for x in w.warnings()})
    if len(events) < 5:
        warnings.append(f"only {len(events)} events: statistical power is low")
    return EVENT_STUDY.result(
        jsonable(value),
        parameters={
            "series_ids": series_ids,
            "event_ids": event_ids,
            "category": category,
            "synthetic_truth": synthetic_truth,
            "pre": pre,
            "post": post,
            "baseline": baseline,
            "gap": gap,
            "placebo_draws": placebo_draws,
        },
        snapshots=[w.snapshot.sha256 for w in windows],
        seed=seed,
        uncertainty=Uncertainty(kind="ci", level=0.95, note="t-intervals for the mean CAR path per asset"),
        warnings=warnings,
    )
