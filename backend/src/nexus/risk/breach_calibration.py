"""Calibration study of the breach engine on historical 1-minute data, out of sample.

Each situation is drawn at random from the data:

* a start minute, and the minutes left until the next midnight in New York (the daily reset);
* one to three markets with random sides; stops (75 % of positions) between 0.2 % and 3 % away, targets on
  half of the stopped positions at 1–3 times the stop distance;
* a remaining daily room between 10 % and 100 % of a 4 % allowance on 100 000, and a portfolio whose loss at
  its stops (2 % adverse move without a stop) is 0.25–2.5 times that room.

The engine sees only the three days before the start minute. The outcome comes from the minutes after it:
did the equity touch the floor before the reset? Stops and targets are checked against each minute's high
and low (a stop first when both are touched; a stop that gaps fills at the open), and each minute's adverse
extremes of all open positions are applied together, a conservative reading of the account's marks.

Scores: Brier score and its skill over the base rate, log loss, expected calibration error, a reliability
table with Wilson intervals, the calibration intercept and slope (logistic regression of the outcome on the
forecast's log-odds) and the area under the ROC curve. Baselines: the same engine with i.i.d. Gaussian minutes
at the current volatility, the engine without the in-minute correction, and a deterministic rule (breach if
the loss at the stops exceeds the room, or a position has no stop).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np

from nexus.core.bars import FloatArray
from nexus.risk.breach import Account, History, Model, OpenPosition, loss_at_stop, simulate
from nexus.risk.metrics import wilson_interval

NY = ZoneInfo("America/New_York")
LOOKBACK_MIN = 3 * 1440
EQUITY = 100_000.0
ALLOWANCE = 4_000.0


@dataclass(frozen=True)
class Situation:
    i: int
    t0: int  # index of the start minute (its close is the current price)
    minutes: int
    markets: tuple[str, ...]
    sides: tuple[int, ...]
    stop_frac: tuple[float | None, ...]
    take_mult: tuple[float | None, ...]
    room: float
    budget_mult: float


def minutes_to_ny_midnight(ts_ms: int) -> int:
    now = datetime.fromtimestamp(ts_ms / 1000, tz=UTC).astimezone(NY)
    nxt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((nxt.timestamp() - now.timestamp()) // 60))  # real minutes, also on DST days


def draw_situations(ts: np.ndarray, markets: list[str], n: int, seed: int) -> list[Situation]:
    rng = np.random.default_rng(seed)
    out = []
    lo, hi = LOOKBACK_MIN + 1, len(ts) - 1441
    for i in range(n):
        t0 = int(rng.integers(lo, hi))
        k = int(rng.integers(1, 4))
        chosen = tuple(str(x) for x in rng.choice(markets, size=k, replace=False))
        stops = tuple(float(rng.uniform(0.002, 0.03)) if rng.random() < 0.75 else None for _ in range(k))
        takes = tuple(float(rng.uniform(1, 3)) if s is not None and rng.random() < 0.5 else None for s in stops)
        out.append(
            Situation(
                i=i,
                t0=t0,
                minutes=minutes_to_ny_midnight(int(ts[t0])),
                markets=chosen,
                sides=tuple(int(x) for x in rng.choice([-1, 1], size=k)),
                stop_frac=stops,
                take_mult=takes,
                room=float(rng.uniform(0.1, 1.0) * ALLOWANCE),
                budget_mult=float(rng.uniform(0.25, 2.5)),
            )
        )
    return out


def positions_for(s: Situation, close0: dict[str, float]) -> list[OpenPosition]:
    per = s.budget_mult * s.room / len(s.markets)
    out = []
    for m, side, sf, tm in zip(s.markets, s.sides, s.stop_frac, s.take_mult, strict=True):
        p0 = close0[m]
        dist = sf if sf is not None else 0.02
        size = per / (dist * p0)
        stop = p0 * (1 - side * sf) if sf is not None else None
        take = p0 * (1 + side * sf * tm) if sf is not None and tm is not None else None
        out.append(OpenPosition(m, side, size, p0, stop, take))
    return out


def realize(
    s: Situation, pos: list[OpenPosition], bars: dict[str, dict[str, FloatArray]], *, slip: float, commission: float
) -> tuple[bool, int | None]:
    """Did the account touch its floor before the reset, using the actual minutes after the start?"""
    a, b = s.t0 + 1, s.t0 + 1 + s.minutes
    floor = EQUITY - s.room
    t_len = b - a
    worst = np.zeros(t_len)
    for p in pos:
        o, h, lo, _ = (bars[p.market][f][a:b] for f in ("open", "high", "low", "close"))
        adverse = lo if p.side > 0 else h
        favour = h if p.side > 0 else lo
        exit_t, exit_px, kind = t_len, 0.0, None
        if p.stop is not None:
            hit = (lo <= p.stop) if p.side > 0 else (h >= p.stop)
            if hit.any():
                exit_t, kind = int(np.argmax(hit)), "stop"
                gap = (o[exit_t] < p.stop) if p.side > 0 else (o[exit_t] > p.stop)
                exit_px = float(o[exit_t] if gap else p.stop) * (1 - p.side * slip)
        if p.take is not None:
            hit_t = (favour >= p.take) if p.side > 0 else (favour <= p.take)
            hit_t[exit_t:] = False  # the stop wins a shared minute
            if hit_t.any():
                exit_t, exit_px, kind = int(np.argmax(hit_t)), float(p.take), "take"
        pnl = p.side * p.size * (adverse - p.price)
        if kind is not None:
            locked = p.side * p.size * (exit_px - p.price) - commission * p.size * exit_px
            # a stop caps the minute at its fill; a target minute may first have gone against the position
            pnl[exit_t] = locked if kind == "stop" else min(float(pnl[exit_t]), locked)
            pnl[exit_t + 1 :] = locked
        worst += pnl
    hit_floor = EQUITY + worst <= floor
    return bool(hit_floor.any()), (int(np.argmax(hit_floor)) + 1 if hit_floor.any() else None)


def rule_forecast(pos: list[OpenPosition], room: float, slip: float, commission: float) -> float:
    if any(p.stop is None for p in pos):
        return 1.0
    loss = sum(loss_at_stop(p, slip, commission) for p in pos)
    return 1.0 if loss >= room else 0.0


def scores(p: np.ndarray, y: np.ndarray, bins: int = 10) -> dict[str, Any]:
    p = np.clip(np.asarray(p, dtype=np.float64), 0.0, 1.0)
    y = np.asarray(y, dtype=np.float64)
    base = float(y.mean())
    brier = float(np.mean((p - y) ** 2))
    ref = base * (1 - base)
    pc = np.clip(p, 1e-4, 1 - 1e-4)
    table, ece = [], 0.0
    edges = np.linspace(0, 1, bins + 1)
    for j in range(bins):
        sel = (p >= edges[j]) & ((p < edges[j + 1]) if j < bins - 1 else (p <= edges[j + 1]))
        n = int(sel.sum())
        if not n:
            continue
        k = int(y[sel].sum())
        lo, hi = wilson_interval(k, n)
        mp, of = float(p[sel].mean()), k / n
        ece += n / len(p) * abs(mp - of)
        table.append(
            {
                "bin": [round(float(edges[j]), 2), round(float(edges[j + 1]), 2)],
                "n": n,
                "mean_forecast": round(mp, 4),
                "observed": round(of, 4),
                "observed_ci95": [round(lo, 4), round(hi, 4)],
            }
        )
    # calibration intercept and slope: logistic regression of y on logit(p), Newton–Raphson
    x = np.log(pc / (1 - pc))
    xm = np.column_stack([np.ones_like(x), x])
    beta = np.zeros(2)
    for _ in range(50):
        mu = 1 / (1 + np.exp(-(xm @ beta)))
        w = mu * (1 - mu) + 1e-12
        step = np.linalg.solve(xm.T @ (xm * w[:, None]) + 1e-9 * np.eye(2), xm.T @ (y - mu))
        beta += step
        if np.abs(step).max() < 1e-8:
            break
    # AUC via ranks (ties averaged)
    order = np.argsort(p, kind="mergesort")
    ranks = np.empty(len(p))
    ranks[order] = np.arange(1, len(p) + 1)
    for v in np.unique(p):
        sel = p == v
        ranks[sel] = ranks[sel].mean()
    n1, n0 = y.sum(), len(y) - y.sum()
    auc = float((ranks[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0)) if n1 and n0 else None
    return {
        "n": len(p),
        "base_rate": round(base, 4),
        "brier": round(brier, 5),
        "brier_skill": round(1 - brier / ref, 4) if ref > 0 else None,
        "log_loss": round(float(-np.mean(y * np.log(pc) + (1 - y) * np.log(1 - pc))), 5),
        "ece": round(ece, 4),
        "calibration_intercept": round(float(beta[0]), 4),
        "calibration_slope": round(float(beta[1]), 4),
        "auc": None if auc is None else round(auc, 4),
        "reliability": table,
    }


VARIANTS: dict[str, Callable[[Model], Model]] = {
    "copilot": lambda m: m,
    "gaussian_constant_vol": lambda m: replace(m, gaussian=True),
    "no_in_minute_correction": lambda m: replace(m, bridge=False),
}


def evaluate_one(s: Situation, bars: dict[str, dict[str, FloatArray]], ts: np.ndarray, model: Model) -> dict[str, Any]:
    close0 = {m: float(bars[m]["close"][s.t0]) for m in s.markets}
    pos = positions_for(s, close0)
    window = slice(s.t0 - LOOKBACK_MIN, s.t0 + 1)
    closes = {m: (ts[window], bars[m]["close"][window]) for m in s.markets}
    hist = History.from_closes(closes, halflife_min=model.halflife_min)
    acct = Account(
        equity=EQUITY, daily_floor=EQUITY - s.room, drawdown_floor=EQUITY - 1.5 * ALLOWANCE, minutes=s.minutes
    )
    slip, comm = model.stop_slippage_bps / 1e4, model.commission_rate
    y, minute = realize(s, pos, bars, slip=slip, commission=comm)
    out: dict[str, Any] = {"i": s.i, "y": int(y), "minute": minute, "minutes": s.minutes, "k": len(pos)}
    for name, f in VARIANTS.items():
        out[name] = simulate(hist, pos, acct, replace(f(model), seed=s.i))["p_breach"]
    out["stop_rule"] = rule_forecast(pos, s.room, slip, comm)
    return out


def summarise(rows: list[dict[str, Any]], meta: dict[str, Any]) -> dict[str, Any]:
    y = np.array([r["y"] for r in rows])
    result = {name: scores(np.array([r[name] for r in rows]), y) for name in [*VARIANTS, "stop_rule"]}
    return {
        **meta,
        "situations": len(rows),
        "breaches": int(y.sum()),
        "scores": result,
        "forecast_histogram": np.histogram([r["copilot"] for r in rows], bins=10, range=(0, 1))[0].tolist(),
    }


def model_dict(model: Model) -> dict[str, Any]:
    return {k: v for k, v in asdict(model).items() if k not in ("seed", "checkpoints")}


def logit(p: float) -> float:
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def load_minutes(
    symbols: list[str], start_ms: int, end_ms: int, cache_dir: str | None, base_url: str
) -> tuple[np.ndarray, dict[str, dict[str, FloatArray]], list[dict[str, Any]]]:
    """1-minute bars from SHA-256-verified Binance archives (cached as .npz), aligned on common minutes."""
    import json
    from pathlib import Path

    from nexus.data.providers.binance_archive import BinanceArchiveProvider

    provider = BinanceArchiveProvider(base_url)
    raw: dict[str, dict[str, np.ndarray]] = {}
    sources: list[dict[str, Any]] = []
    for sym in symbols:
        npz = Path(cache_dir) / f"{sym}.npz" if cache_dir else None
        src = Path(cache_dir) / f"{sym}.sources.json" if cache_dir else None
        cached: dict[str, Any] | None = None
        if npz and src and npz.exists() and src.exists():
            d = np.load(npz)
            cached = {k: d[k] for k in ("ts", "open", "high", "low", "close")}
            # a cache made for a narrower range would silently shrink the study: fetch again instead
            day = 86_400_000
            if not len(cached["ts"]) or cached["ts"][0] > start_ms + day or cached["ts"][-1] < end_ms - day:
                cached = None
        if cached is not None and src is not None:
            arrays = cached
            sources += json.loads(src.read_text())
        else:
            res = provider.fetch_bars(sym, "1m", start_ms, end_ms)
            b = res.bars
            arrays = {"ts": b.ts, "open": b.open, "high": b.high, "low": b.low, "close": b.close}
            got = [s.to_dict() for s in res.sources]
            sources += got
            if npz and src:
                npz.parent.mkdir(parents=True, exist_ok=True)
                np.savez_compressed(npz, **arrays)
                src.write_text(json.dumps(got))
        keep = (arrays["ts"] >= start_ms) & (arrays["ts"] <= end_ms)
        raw[sym] = {k: v[keep] for k, v in arrays.items()}
    common = raw[symbols[0]]["ts"]
    for sym in symbols[1:]:
        common = np.intersect1d(common, raw[sym]["ts"])
    bars = {}
    for sym in symbols:
        pos = np.searchsorted(raw[sym]["ts"], common)
        bars[sym] = {k: raw[sym][k][pos].astype(np.float64) for k in ("open", "high", "low", "close")}
    return common, bars, sources


_WORKER: dict[str, Any] = {}


def _init_worker(ts: np.ndarray, bars: dict[str, dict[str, FloatArray]], model: Model) -> None:
    _WORKER.update(ts=ts, bars=bars, model=model)


def _run_one(s: Situation) -> dict[str, Any]:
    return evaluate_one(s, _WORKER["bars"], _WORKER["ts"], _WORKER["model"])


def run_study(
    symbols: list[str],
    start_ms: int,
    end_ms: int,
    *,
    situations: int,
    seed: int,
    model: Model,
    workers: int = 1,
    cache_dir: str | None = None,
    base_url: str = "https://data.binance.vision",
    progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    from concurrent.futures import ProcessPoolExecutor

    from nexus import __version__
    from nexus.core.hashing import sha256_hex
    from nexus.core.timeutil import now_ms

    ts, bars, sources = load_minutes(symbols, start_ms, end_ms, cache_dir, base_url)
    sits = draw_situations(ts, symbols, situations, seed)
    rows: list[dict[str, Any]] = []
    if workers > 1:
        with ProcessPoolExecutor(workers, initializer=_init_worker, initargs=(ts, bars, model)) as pool:
            for r in pool.map(_run_one, sits, chunksize=8):
                rows.append(r)
                if progress and len(rows) % 100 == 0:
                    progress(len(rows), len(sits))
    else:
        _init_worker(ts, bars, model)
        for s in sits:
            rows.append(_run_one(s))
            if progress and len(rows) % 100 == 0:
                progress(len(rows), len(sits))
    lines = sorted(f"{s['url']} {s['sha256']}" for s in sources)
    meta = {
        "kind": "pajoru.breach_calibration",
        "engine_version": __version__,
        "computed_at": now_ms(),
        "seed": seed,
        "model": model_dict(model),
        "data": {
            "provider": "binance_um archives (data.binance.vision), 1-minute klines, SHA-256 verified",
            "symbols": symbols,
            "first_minute": int(ts[0]),
            "last_minute": int(ts[-1]),
            "minutes": len(ts),
            "archives": len(sources),
            "all_checksums_verified": all(s.get("checksum_verified") for s in sources),
            "archives_fingerprint": sha256_hex("\n".join(lines).encode()),
        },
        "design": {
            "lookback_minutes": LOOKBACK_MIN,
            "equity": EQUITY,
            "daily_allowance": ALLOWANCE,
            "markets_per_situation": [1, 3],
            "stop_distance": [0.002, 0.03],
            "share_with_stop": 0.75,
            "room_share_of_allowance": [0.1, 1.0],
            "loss_at_stops_over_room": [0.25, 2.5],
            "outcome": "floor touched before the next midnight New York, minute highs and lows applied together",
        },
    }
    return summarise(rows, meta) | {"rows": [{k: r[k] for k in ("y", "copilot", "minutes", "k")} for r in rows]}
