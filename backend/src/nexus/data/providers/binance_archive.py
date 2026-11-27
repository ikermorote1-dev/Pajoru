"""Binance public data archive (https://data.binance.vision), USD-M perpetual futures.

* Monthly archives for complete months, daily archives for the current month.
* Every archive is verified against its published ``.CHECKSUM`` (SHA-256) before parsing.
* The raw zip is stored in the object store for provenance.
* Both CSV layouts are supported: header-less (older files) and with header (newer files).
"""

from __future__ import annotations

import csv
import io
import logging
import zipfile
from calendar import monthrange
from datetime import UTC, date, datetime, timedelta

import numpy as np

from nexus.core.bars import Bars
from nexus.core.errors import ChecksumMismatch, ProviderError
from nexus.core.hashing import sha256_hex
from nexus.core.objectstore import ObjectStore
from nexus.core.timeutil import epoch_to_ms, from_ms, month_starts, now_ms
from nexus.data.providers.base import (
    FetchResult,
    Funding,
    FundingResult,
    HttpClient,
    Provider,
    SourceRef,
    SymbolInfo,
)

log = logging.getLogger(__name__)

KLINE_COLUMNS = (
    "open_time",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "close_time",
    "quote_volume",
    "count",
    "taker_buy_volume",
    "taker_buy_quote_volume",
    "ignore",
)
QUOTES = ("USDT", "USDC", "BUSD")


def parse_kline_csv(text: str) -> Bars:
    """Parse a Binance kline CSV (with or without header) into Bars."""
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return Bars.empty()
    if rows[0] and not rows[0][0].strip().lstrip("-").isdigit():
        header = [h.strip() for h in rows[0]]
        if header[:6] != list(KLINE_COLUMNS[:6]):
            raise ProviderError(f"unexpected Binance kline header: {header[:6]}")
        rows = rows[1:]
    data = [r for r in rows if r and r[0].strip()]
    if not data:
        return Bars.empty()
    try:
        arr = np.array([[float(x) for x in r[:9]] for r in data], dtype=np.float64)
    except (ValueError, IndexError) as exc:
        raise ProviderError(f"malformed Binance kline row near {data[0][:3]}") from exc
    ts = np.array([epoch_to_ms(v) for v in arr[:, 0]], dtype=np.int64)
    return Bars(
        ts=ts,
        open=arr[:, 1],
        high=arr[:, 2],
        low=arr[:, 3],
        close=arr[:, 4],
        volume=arr[:, 5],
        quote_volume=arr[:, 7],
        trades=arr[:, 8],
    ).normalised()


def parse_funding_csv(text: str) -> Funding:
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return Funding.empty()
    if rows[0] and not rows[0][0].strip().isdigit():
        rows = rows[1:]
    data = [r for r in rows if r and r[0].strip()]
    if not data:
        return Funding.empty()
    ts = np.array([epoch_to_ms(float(r[0])) for r in data], dtype=np.int64)
    interval = np.array([float(r[1]) for r in data], dtype=np.float64)
    rate = np.array([float(r[2]) for r in data], dtype=np.float64)
    return Funding(ts=ts, rate=rate, interval_hours=interval).normalised()


def _read_zip_csv(blob: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        names = [n for n in zf.namelist() if n.endswith(".csv")]
        if len(names) != 1:
            raise ProviderError(f"expected exactly one CSV in archive, found {names}")
        return zf.read(names[0]).decode("utf-8")


class BinanceArchiveProvider(Provider):
    name = "binance_um"
    display_name = "Binance USD-M Futures — public data archive"
    license = (
        "Binance public market data (data.binance.vision); subject to Binance Terms of Use. "
        "Not redistributed by NEXUS; downloaded by the user."
    )
    update_frequency = "daily archives (T+1), monthly archives after month end"
    supported_resolutions = ("1m", "5m", "15m", "30m", "1h", "4h", "1d")
    supports_funding = True

    def __init__(
        self, base_url: str, store: ObjectStore | None = None, http: HttpClient | None = None
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.store = store
        self.http = http or HttpClient()

    def symbol_info(self, symbol: str) -> SymbolInfo:
        sym = symbol.upper()
        quote = next((q for q in QUOTES if sym.endswith(q)), None)
        base = sym[: -len(quote)] if quote else None
        return SymbolInfo(sym, base, quote, "crypto_perpetual", f"{sym} USD-M perpetual (Binance)")

    # ------------------------------------------------------------------ archive download
    def _download_verified(self, rel_path: str) -> tuple[bytes, SourceRef] | None:
        url = f"{self.base_url}/{rel_path}"
        resp = self.http.get(url)
        if resp.status_code == 404:
            return None
        if resp.status_code != 200:
            raise ProviderError(f"{url} returned HTTP {resp.status_code}")
        blob = resp.content
        chk = self.http.get(url + ".CHECKSUM")
        if chk.status_code != 200:
            raise ProviderError(f"checksum file missing for {url} (HTTP {chk.status_code})")
        expected = chk.text.strip().split()[0].lower()
        actual = sha256_hex(blob)
        if actual != expected:
            raise ChecksumMismatch(
                f"SHA-256 mismatch for {url}", details={"expected": expected, "actual": actual}
            )
        key = None
        if self.store is not None:
            key = f"raw/{self.name}/{rel_path.removeprefix('data/futures/um/')}"
            self.store.put(key, blob, "application/zip")
        return blob, SourceRef(url=url, sha256=actual, checksum_verified=True, size=len(blob), object_key=key)

    def _monthly_path(self, sub: str, stem: str, y: int, m: int) -> str:
        return f"data/futures/um/monthly/{sub}/{stem}-{y:04d}-{m:02d}.zip"

    def _daily_path(self, sub: str, stem: str, d: date) -> str:
        return f"data/futures/um/daily/{sub}/{stem}-{d.isoformat()}.zip"

    def _plan_files(
        self, kind: str, symbol: str, interval: str | None, start_ms: int, end_ms: int
    ) -> list[tuple[str, tuple[int, int] | None]]:
        """(relative path, (year, month) for monthly files or None for daily files).

        Monthly archives for complete past months; daily archives for the current month
        (klines only: Binance publishes funding rates as monthly archives).
        """
        today = datetime.now(UTC).date()
        current_month = (today.year, today.month)
        stem = f"{symbol}-{interval}" if interval else f"{symbol}-fundingRate"
        sub = f"{kind}/{symbol}/{interval}" if interval else f"{kind}/{symbol}"
        plan: list[tuple[str, tuple[int, int] | None]] = []
        for y, m in month_starts(start_ms, min(end_ms, now_ms())):
            if (y, m) < current_month:
                plan.append((self._monthly_path(sub, stem, y, m), (y, m)))
            elif interval is not None:
                d = max(date(y, m, 1), from_ms(start_ms).date())
                last = min(today - timedelta(days=1), from_ms(end_ms).date())
                while d <= last:
                    plan.append((self._daily_path(sub, stem, d), None))
                    d += timedelta(days=1)
        return plan

    def fetch_bars(self, symbol: str, resolution: str, start_ms: int, end_ms: int) -> FetchResult:
        self.check_resolution(resolution)
        sym = symbol.upper()
        sub, stem = f"klines/{sym}/{resolution}", f"{sym}-{resolution}"
        parts: list[Bars] = []
        sources: list[SourceRef] = []
        warnings: list[str] = []
        for rel, month in self._plan_files("klines", sym, resolution, start_ms, end_ms):
            got = self._download_verified(rel)
            if got is None and month is not None:
                # Monthly archive not published yet (first days of a month): use daily files.
                y, m = month
                daily = [
                    self._daily_path(sub, stem, date(y, m, d)) for d in range(1, monthrange(y, m)[1] + 1)
                ]
                found = 0
                for drel in daily:
                    dgot = self._download_verified(drel)
                    if dgot is not None:
                        parts.append(parse_kline_csv(_read_zip_csv(dgot[0])))
                        sources.append(dgot[1])
                        found += 1
                warnings.append(
                    f"monthly archive unavailable for {y:04d}-{m:02d}; used {found} daily files"
                    if found
                    else f"no archive for {y:04d}-{m:02d} (symbol not listed yet, or not published)"
                )
                continue
            if got is None:
                warnings.append(f"no archive at {rel} (not published yet)")
                continue
            blob, ref = got
            parts.append(parse_kline_csv(_read_zip_csv(blob)))
            sources.append(ref)
        bars = _concat(parts).slice(start_ms, end_ms)
        return FetchResult(bars=bars, sources=sources, warnings=warnings)

    def fetch_funding(self, symbol: str, start_ms: int, end_ms: int) -> FundingResult:
        sym = symbol.upper()
        parts: list[Funding] = []
        sources: list[SourceRef] = []
        warnings: list[str] = []
        for rel, _month in self._plan_files("fundingRate", sym, None, start_ms, end_ms):
            got = self._download_verified(rel)
            if got is None:
                warnings.append(f"no funding archive at {rel}")
                continue
            blob, ref = got
            parts.append(parse_funding_csv(_read_zip_csv(blob)))
            sources.append(ref)
        if not parts:
            return FundingResult(Funding.empty(), sources, warnings)
        f = Funding(
            ts=np.concatenate([p.ts for p in parts]),
            rate=np.concatenate([p.rate for p in parts]),
            interval_hours=np.concatenate([p.interval_hours for p in parts]),
        ).normalised()
        mask = (f.ts >= start_ms) & (f.ts <= end_ms)
        f = Funding(ts=f.ts[mask], rate=f.rate[mask], interval_hours=f.interval_hours[mask])
        return FundingResult(f, sources, warnings)


def _concat(parts: list[Bars]) -> Bars:
    parts = [p for p in parts if len(p)]
    if not parts:
        return Bars.empty()
    return Bars(
        ts=np.concatenate([p.ts for p in parts]),
        open=np.concatenate([p.open for p in parts]),
        high=np.concatenate([p.high for p in parts]),
        low=np.concatenate([p.low for p in parts]),
        close=np.concatenate([p.close for p in parts]),
        volume=np.concatenate([p.volume for p in parts]),
        quote_volume=np.concatenate(
            [p.quote_volume if p.quote_volume is not None else np.full(len(p), np.nan) for p in parts]
        ),
        trades=np.concatenate([p.trades if p.trades is not None else np.full(len(p), np.nan) for p in parts]),
    ).normalised()
