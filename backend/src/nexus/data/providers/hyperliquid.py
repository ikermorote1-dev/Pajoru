"""Hyperliquid public ``info`` API (https://api.hyperliquid.xyz/info).

Market data only — no keys and no signing. The API serves at most 5 000 candles
per request and only recent history per interval, so requests are paginated and
coverage is reported in the fetch warnings.
"""

from __future__ import annotations

import logging
from typing import Any

import numpy as np

from nexus.core.bars import Bars
from nexus.core.errors import ProviderError, ValidationFailed
from nexus.core.timeutil import resolution_ms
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

MAX_CANDLES = 5000
MAX_PAGES = 200


def parse_candles(payload: Any) -> Bars:
    if not isinstance(payload, list):
        raise ProviderError(f"unexpected candleSnapshot payload type {type(payload).__name__}")
    if not payload:
        return Bars.empty()
    try:
        ts = np.array([int(c["t"]) for c in payload], dtype=np.int64)
        o = np.array([float(c["o"]) for c in payload])
        h = np.array([float(c["h"]) for c in payload])
        lo = np.array([float(c["l"]) for c in payload])
        cl = np.array([float(c["c"]) for c in payload])
        v = np.array([float(c["v"]) for c in payload])
        n = np.array([float(c.get("n", np.nan)) for c in payload])
    except (KeyError, TypeError, ValueError) as exc:
        raise ProviderError(f"malformed Hyperliquid candle: {payload[0]!r}") from exc
    return Bars(ts=ts, open=o, high=h, low=lo, close=cl, volume=v, trades=n).normalised()


def parse_funding(payload: Any) -> Funding:
    if not isinstance(payload, list):
        raise ProviderError("unexpected fundingHistory payload")
    if not payload:
        return Funding.empty()
    try:
        # Funding is settled hourly on Hyperliquid; round the settlement time to the hour.
        raw_ts = np.array([int(r["time"]) for r in payload], dtype=np.int64)
        ts = (raw_ts // 3_600_000) * 3_600_000
        rate = np.array([float(r["fundingRate"]) for r in payload])
        premium = np.array([float(r.get("premium", np.nan)) for r in payload])
    except (KeyError, TypeError, ValueError) as exc:
        raise ProviderError(f"malformed Hyperliquid funding record: {payload[0]!r}") from exc
    return Funding(ts=ts, rate=rate, interval_hours=np.ones(len(ts)), premium=premium).normalised()


def coin_from_symbol(symbol: str) -> str:
    coin = symbol.strip()
    for suffix in ("-PERP", "-USD", "/USD", "USDC", "PERP"):
        if coin.upper().endswith(suffix) and len(coin) > len(suffix):
            coin = coin[: -len(suffix)]
            break
    if not coin or len(coin) > 30:
        raise ValidationFailed(f"invalid Hyperliquid symbol {symbol!r}")
    # Hyperliquid coin names are case-sensitive for some assets (e.g. 'kPEPE'); keep the input case.
    return coin


class HyperliquidProvider(Provider):
    name = "hyperliquid"
    display_name = "Hyperliquid perpetuals — public info API"
    license = "Hyperliquid public API market data; subject to Hyperliquid terms. Not redistributed by NEXUS."
    update_frequency = "real-time API; candles available for recent history only (max 5000 per request)"
    supported_resolutions = ("1m", "5m", "15m", "30m", "1h", "4h", "1d")
    supports_funding = True

    def __init__(self, api_url: str, http: HttpClient | None = None) -> None:
        self.url = api_url.rstrip("/") + "/info"
        self.http = http or HttpClient()

    def _info(self, body: dict[str, Any]) -> Any:
        resp = self.http.post(self.url, json=body)
        if resp.status_code != 200:
            raise ProviderError(f"Hyperliquid info {body.get('type')} returned HTTP {resp.status_code}")
        return resp.json()

    def symbol_info(self, symbol: str) -> SymbolInfo:
        coin = coin_from_symbol(symbol)
        return SymbolInfo(
            coin, coin, "USD", "crypto_perpetual", f"{coin} perpetual (Hyperliquid, USDC margin)"
        )

    def universe(self) -> list[dict[str, Any]]:
        meta = self._info({"type": "meta"})
        return [u for u in meta.get("universe", []) if not u.get("isDelisted")]

    def fetch_bars(self, symbol: str, resolution: str, start_ms: int, end_ms: int) -> FetchResult:
        self.check_resolution(resolution)
        coin = coin_from_symbol(symbol)
        step = resolution_ms(resolution)
        parts: list[Bars] = []
        sources: list[SourceRef] = []
        cursor = start_ms
        for _ in range(MAX_PAGES):
            if cursor > end_ms:
                break
            page_end = min(end_ms, cursor + step * MAX_CANDLES - 1)
            body = {
                "type": "candleSnapshot",
                "req": {"coin": coin, "interval": resolution, "startTime": cursor, "endTime": page_end},
            }
            bars = parse_candles(self._info(body))
            sources.append(
                SourceRef(
                    url=f"{self.url}#candleSnapshot:{coin}:{resolution}:{cursor}-{page_end}",
                    size=len(bars),
                    note="API response (no checksum published)",
                )
            )
            if len(bars):
                parts.append(bars)
            cursor = page_end + 1
        merged = _concat(parts).slice(start_ms, end_ms)
        warnings: list[str] = []
        if len(merged) and merged.ts[0] - start_ms > step:
            warnings.append(
                "Hyperliquid returned data starting later than requested; the API only serves recent "
                f"history for {resolution} candles"
            )
        return FetchResult(bars=merged, sources=sources, warnings=warnings)

    def fetch_funding(self, symbol: str, start_ms: int, end_ms: int) -> FundingResult:
        coin = coin_from_symbol(symbol)
        parts: list[Funding] = []
        sources: list[SourceRef] = []
        cursor = start_ms
        for _ in range(MAX_PAGES * 10):
            body = {"type": "fundingHistory", "coin": coin, "startTime": cursor, "endTime": end_ms}
            f = parse_funding(self._info(body))
            sources.append(SourceRef(url=f"{self.url}#fundingHistory:{coin}:{cursor}", size=len(f)))
            if len(f) == 0:
                break
            parts.append(f)
            nxt = int(f.ts.max()) + 3_600_000
            if nxt <= cursor or nxt > end_ms:
                break
            cursor = nxt
        if not parts:
            return FundingResult(Funding.empty(), sources, [])
        f = Funding(
            ts=np.concatenate([p.ts for p in parts]),
            rate=np.concatenate([p.rate for p in parts]),
            interval_hours=np.concatenate([p.interval_hours for p in parts]),
            premium=np.concatenate(
                [p.premium if p.premium is not None else np.full(len(p), np.nan) for p in parts]
            ),
        ).normalised()
        return FundingResult(f, sources, [])


def _concat(parts: list[Bars]) -> Bars:
    if not parts:
        return Bars.empty()
    return Bars(
        ts=np.concatenate([p.ts for p in parts]),
        open=np.concatenate([p.open for p in parts]),
        high=np.concatenate([p.high for p in parts]),
        low=np.concatenate([p.low for p in parts]),
        close=np.concatenate([p.close for p in parts]),
        volume=np.concatenate([p.volume for p in parts]),
        trades=np.concatenate([p.trades if p.trades is not None else np.full(len(p), np.nan) for p in parts]),
    ).normalised()
