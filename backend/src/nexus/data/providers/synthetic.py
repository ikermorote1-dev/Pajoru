"""Synthetic multi-asset perpetual-futures market with known ground truth.

Generative process (hourly base resolution, documented so results are interpretable):

1. **Regimes** — a two-state Markov chain (calm / stressed) with mean durations of
   ~28 days and ~8 days.
2. **Market factor** — GARCH(1,1) with regime-dependent long-run volatility
   (45 % / 110 % annualised), Student-t(5) innovations, intraday seasonality.
3. **Assets** — ``r_i = β_i·k_s·f + ε_i`` with idiosyncratic Student-t(6) noise; the
   stressed regime raises betas (k_s = 1.15), so correlations rise in stress.
4. **Shocks** — market-wide and idiosyncratic jumps of 7–12 conditional σ at
   recorded times; **volume spikes** without price shocks at recorded times.
5. **Intrabar paths** — Brownian bridges (12 sub-steps) give consistent high/low.
6. **Funding** — every 8 h, a clipped function of the trailing 8 h return plus noise.

The ground truth (regime path, shock times, volume spikes) is available through
:func:`ground_truth`, which makes detector accuracy measurable (e.g. anomaly recall).
Nothing produced here is market data: every series is flagged ``synthetic``.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from nexus.core.bars import Bars, FloatArray, IntArray
from nexus.core.errors import NotFound
from nexus.core.timeutil import HOUR_MS, resolution_ms, to_ms
from nexus.data.providers.base import (
    FetchResult,
    Funding,
    FundingResult,
    Provider,
    SourceRef,
    SymbolInfo,
)

SYNTH_START = to_ms("2021-01-01T00:00:00Z")
SYNTH_END = to_ms("2025-12-31T23:00:00Z")
HOURS_PER_YEAR = 365 * 24
SUBSTEPS = 12


@dataclass(frozen=True)
class SyntheticAsset:
    symbol: str
    base_price: float
    beta: float
    idio_vol: float  # annualised
    idio_jumps_per_year: float
    base_volume: float


UNIVERSE: tuple[SyntheticAsset, ...] = (
    SyntheticAsset("SYN-BTC", 29_000.0, 1.00, 0.18, 1.0, 9_000.0),
    SyntheticAsset("SYN-ETH", 730.0, 1.20, 0.30, 1.5, 120_000.0),
    SyntheticAsset("SYN-SOL", 1.5, 1.45, 0.55, 2.5, 2_500_000.0),
    SyntheticAsset("SYN-BNB", 38.0, 0.90, 0.35, 1.5, 300_000.0),
    SyntheticAsset("SYN-XRP", 0.22, 1.10, 0.50, 2.0, 60_000_000.0),
    SyntheticAsset("SYN-DOGE", 0.0047, 1.30, 0.75, 3.0, 900_000_000.0),
    SyntheticAsset("SYN-LINK", 11.0, 1.25, 0.55, 2.0, 1_500_000.0),
    SyntheticAsset("SYN-AVAX", 3.4, 1.40, 0.60, 2.5, 1_200_000.0),
)


@dataclass(frozen=True)
class Shock:
    ts: int
    symbols: tuple[str, ...]
    kind: str  # market_jump | idio_jump | volume_spike
    size_sigma: float


@dataclass(frozen=True)
class SyntheticMarket:
    seed: int
    ts: IntArray
    regimes: IntArray
    bars: dict[str, Bars]
    funding: dict[str, Funding]
    shocks: tuple[Shock, ...]


def _seasonality(hours: IntArray) -> FloatArray:
    """Vol multiplier by UTC hour; peak around 14–16 UTC, trough around 03–05 UTC."""
    h = (hours % 24).astype(np.float64)
    raw = 1.0 + 0.30 * np.cos(2 * np.pi * (h - 15.0) / 24.0) + 0.08 * np.cos(4 * np.pi * (h - 15.0) / 24.0)
    out: FloatArray = raw / np.sqrt(np.mean(raw**2))
    return out


def _student_t(rng: np.random.Generator, df: float, size: int | tuple[int, ...]) -> FloatArray:
    """Student-t draws scaled to unit variance."""
    out: FloatArray = rng.standard_t(df, size) / np.sqrt(df / (df - 2.0))
    return out


@lru_cache(maxsize=4)
def generate_market(seed: int = 7) -> SyntheticMarket:
    rng = np.random.Generator(np.random.PCG64(seed))
    ts = np.arange(SYNTH_START, SYNTH_END + 1, HOUR_MS, dtype=np.int64)
    n = len(ts)
    hours = (ts // HOUR_MS) % 24
    season = _seasonality(hours)

    # 1. regimes
    p_stay = np.array([1 - 1 / (28 * 24), 1 - 1 / (8 * 24)])
    u = rng.random(n)
    regimes = np.zeros(n, dtype=np.int64)
    for t in range(1, n):
        prev = regimes[t - 1]
        regimes[t] = prev if u[t] < p_stay[prev] else 1 - prev

    # 2. market factor: GARCH(1,1) with regime-dependent long-run variance.
    #    Market-wide jumps (~3 per year) enter the recursion, so volatility clusters after them.
    alpha, beta_g = 0.06, 0.92
    long_vol = np.array([0.45, 1.10]) / np.sqrt(HOURS_PER_YEAR)
    omega = (1 - alpha - beta_g) * long_vol**2
    z = _student_t(rng, 5.0, n)
    n_market_jumps = int(rng.poisson(3.0 * n / HOURS_PER_YEAR))
    jump_idx = np.sort(rng.choice(np.arange(500, n - 500), size=n_market_jumps, replace=False))
    jump_size = rng.uniform(7, 12, size=n_market_jumps) * rng.choice(
        [-1.0, 1.0], size=n_market_jumps, p=[0.6, 0.4]
    )
    jumps = np.zeros(n)
    jumps[jump_idx] = jump_size
    f = np.empty(n)
    sigma_market = np.empty(n)
    var = long_vol[0] ** 2
    for t in range(n):
        if t:
            var = omega[regimes[t]] + alpha * (f[t - 1] / season[t - 1]) ** 2 + beta_g * var
        sd = np.sqrt(var)
        sigma_market[t] = sd
        f[t] = sd * season[t] * (z[t] + jumps[t])

    shocks: list[Shock] = [
        Shock(int(ts[i]), tuple(a.symbol for a in UNIVERSE), "market_jump", float(jumps[i])) for i in jump_idx
    ]

    stress_k = np.where(regimes == 1, 1.15, 1.0)
    bars: dict[str, Bars] = {}
    funding: dict[str, Funding] = {}
    for asset in UNIVERSE:
        idio_sigma = asset.idio_vol / np.sqrt(HOURS_PER_YEAR)
        idio = idio_sigma * season * _student_t(rng, 6.0, n)
        r = asset.beta * stress_k * f + idio
        n_jumps = int(rng.poisson(asset.idio_jumps_per_year * n / HOURS_PER_YEAR))
        taken = set(jump_idx.tolist())
        candidates = np.setdiff1d(np.arange(500, n - 500), np.array(sorted(taken), dtype=np.int64))
        idx = np.sort(rng.choice(candidates, size=n_jumps, replace=False))
        total_sigma = np.sqrt((asset.beta * stress_k * sigma_market) ** 2 + idio_sigma**2) * season
        for i in idx:
            size = rng.uniform(7, 12) * rng.choice([-1.0, 1.0])
            r[i] += size * total_sigma[i]
            shocks.append(Shock(int(ts[i]), (asset.symbol,), "idio_jump", float(size)))

        # 5. intrabar Brownian bridge for consistent OHLC
        bar_sigma = total_sigma
        incr = rng.standard_normal((n, SUBSTEPS)) * (bar_sigma[:, None] / np.sqrt(SUBSTEPS))
        path = np.cumsum(incr, axis=1)
        frac = np.arange(1, SUBSTEPS + 1) / SUBSTEPS
        path = path - frac[None, :] * (path[:, -1] - r)[:, None]
        hi = np.maximum(path.max(axis=1), 0.0)
        lo = np.minimum(path.min(axis=1), 0.0)
        log_close = np.log(asset.base_price) + np.cumsum(r)
        close = np.exp(log_close)
        open_ = np.exp(np.r_[np.log(asset.base_price), log_close[:-1]])
        high = open_ * np.exp(hi)
        low = open_ * np.exp(lo)

        # volume: seasonality, volume–volatility relation, lognormal noise, recorded spikes
        abs_z = np.abs(r) / np.maximum(total_sigma, 1e-12)
        log_vol = (
            np.log(asset.base_volume)
            + 0.8 * np.log(season)
            + 0.35 * np.minimum(abs_z, 8.0)
            + 0.35 * rng.standard_normal(n)
        )
        volume = np.exp(log_vol)
        n_spikes = int(rng.poisson(2.0 * n / HOURS_PER_YEAR))
        spike_idx = np.sort(rng.choice(np.arange(500, n - 500), size=n_spikes, replace=False))
        volume[spike_idx] *= rng.uniform(8, 15, size=n_spikes)
        for i in spike_idx:
            shocks.append(Shock(int(ts[i]), (asset.symbol,), "volume_spike", 0.0))
        bars[asset.symbol] = Bars(
            ts=ts.copy(),
            open=open_,
            high=high,
            low=low,
            close=close,
            volume=volume,
            quote_volume=volume * close,
            trades=np.round(volume / asset.base_volume * 20_000),
            meta={"synthetic": True, "seed": seed},
        )

        # 6. funding every 8 hours
        f_idx = np.flatnonzero(hours % 8 == 0)
        trailing = np.array([r[max(0, i - 8) : i].sum() for i in f_idx])
        rate = np.clip(0.0001 + 0.02 * trailing + 0.00005 * rng.standard_normal(len(f_idx)), -0.0075, 0.0075)
        funding[asset.symbol] = Funding(
            ts=ts[f_idx].copy(), rate=rate, interval_hours=np.full(len(f_idx), 8.0)
        )

    shocks.sort(key=lambda s: (s.ts, s.kind, s.symbols))
    return SyntheticMarket(
        seed=seed, ts=ts, regimes=regimes, bars=bars, funding=funding, shocks=tuple(shocks)
    )


def ground_truth(symbol: str | None = None, seed: int = 7) -> dict[str, object]:
    m = generate_market(seed)
    shocks = [s for s in m.shocks if symbol is None or symbol in s.symbols]
    return {
        "seed": seed,
        "regime_changes": int(np.count_nonzero(np.diff(m.regimes))),
        "stressed_fraction": float(m.regimes.mean()),
        "shocks": [
            {"ts": s.ts, "symbols": list(s.symbols), "kind": s.kind, "size_sigma": s.size_sigma}
            for s in shocks
        ],
    }


class SyntheticProvider(Provider):
    name = "synthetic"
    display_name = "NEXUS synthetic market (documented generative model)"
    license = "Generated by NEXUS Ω (Apache-2.0). Not market data."
    update_frequency = "static (deterministic from seed)"
    synthetic = True
    supported_resolutions = ("1h", "4h", "1d")
    supports_funding = True

    def __init__(self, seed: int = 7) -> None:
        self.seed = seed

    def symbol_info(self, symbol: str) -> SymbolInfo:
        if symbol not in {a.symbol for a in UNIVERSE}:
            raise NotFound(
                f"unknown synthetic symbol {symbol}", details={"available": [a.symbol for a in UNIVERSE]}
            )
        base = symbol.split("-", 1)[1]
        return SymbolInfo(symbol, base, "USD", "synthetic", f"Synthetic perpetual {base} (seed {self.seed})")

    def fetch_bars(self, symbol: str, resolution: str, start_ms: int, end_ms: int) -> FetchResult:
        self.check_resolution(resolution)
        self.symbol_info(symbol)
        bars = generate_market(self.seed).bars[symbol]
        if resolution != "1h":
            bars = bars.resample(resolution_ms(resolution))
        sliced = bars.slice(start_ms, end_ms)
        src = SourceRef(
            url=f"nexus://synthetic/{symbol}?seed={self.seed}",
            size=len(sliced),
            note="deterministic synthetic generator",
        )
        return FetchResult(sliced, [src], ["synthetic data: not market observations"])

    def fetch_funding(self, symbol: str, start_ms: int, end_ms: int) -> FundingResult:
        self.symbol_info(symbol)
        f = generate_market(self.seed).funding[symbol]
        mask = (f.ts >= start_ms) & (f.ts <= end_ms)
        out = Funding(ts=f.ts[mask], rate=f.rate[mask], interval_hours=f.interval_hours[mask])
        return FundingResult(
            out, [SourceRef(url=f"nexus://synthetic/{symbol}/funding?seed={self.seed}")], ["synthetic data"]
        )
