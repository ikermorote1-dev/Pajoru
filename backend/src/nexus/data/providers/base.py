"""Provider adapter interface. Providers are decoupled from storage (ADR-007)."""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, ClassVar

import httpx
import numpy as np

from nexus.core.bars import Bars, FloatArray, IntArray
from nexus.core.errors import ProviderError, ValidationFailed

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SymbolInfo:
    symbol: str
    base_asset: str | None
    quote_asset: str | None
    asset_class: str
    description: str


@dataclass(frozen=True)
class SourceRef:
    """One upstream artefact that contributed to an ingestion."""

    url: str
    sha256: str | None = None
    checksum_verified: bool = False
    size: int = 0
    object_key: str | None = None
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "sha256": self.sha256,
            "checksum_verified": self.checksum_verified,
            "size": self.size,
            "object_key": self.object_key,
            "note": self.note,
        }


@dataclass
class FetchResult:
    bars: Bars
    sources: list[SourceRef] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Funding:
    ts: IntArray
    rate: FloatArray
    interval_hours: FloatArray
    premium: FloatArray | None = None

    def __len__(self) -> int:
        return len(self.ts)

    @classmethod
    def empty(cls) -> Funding:
        return cls(np.zeros(0, np.int64), np.zeros(0), np.zeros(0), None)

    def normalised(self) -> Funding:
        if len(self.ts) == 0:
            return self
        order = np.argsort(self.ts, kind="stable")
        ts = self.ts[order]
        keep = np.ones(len(ts), dtype=bool)
        keep[:-1] = ts[1:] != ts[:-1]
        idx = order[keep]
        return Funding(
            ts=self.ts[idx],
            rate=self.rate[idx],
            interval_hours=self.interval_hours[idx],
            premium=None if self.premium is None else self.premium[idx],
        )


@dataclass
class FundingResult:
    funding: Funding
    sources: list[SourceRef] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class Provider(ABC):
    name: ClassVar[str]
    display_name: ClassVar[str]
    license: ClassVar[str]
    update_frequency: ClassVar[str]
    synthetic: ClassVar[bool] = False
    supported_resolutions: ClassVar[tuple[str, ...]]
    supports_funding: ClassVar[bool] = False

    @abstractmethod
    def symbol_info(self, symbol: str) -> SymbolInfo: ...

    @abstractmethod
    def fetch_bars(self, symbol: str, resolution: str, start_ms: int, end_ms: int) -> FetchResult: ...

    def fetch_funding(self, symbol: str, start_ms: int, end_ms: int) -> FundingResult:
        raise ValidationFailed(f"provider {self.name} does not provide funding rates")

    def check_resolution(self, resolution: str) -> None:
        if resolution not in self.supported_resolutions:
            raise ValidationFailed(
                f"provider {self.name} does not support resolution {resolution}",
                details={"supported": list(self.supported_resolutions)},
            )


class HttpClient:
    """Small wrapper over httpx with bounded retries and exponential backoff."""

    def __init__(
        self,
        *,
        timeout_s: float = 30.0,
        retries: int = 4,
        backoff_s: float = 0.5,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.retries = retries
        self.backoff_s = backoff_s
        self._client = httpx.Client(
            timeout=timeout_s,
            transport=transport,
            headers={"User-Agent": "nexus-omega/0.1 (+open-source research platform)"},
            follow_redirects=True,
        )

    def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        last_exc: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                resp = self._client.request(method, url, **kwargs)
            except httpx.TransportError as exc:
                last_exc = exc
            else:
                if resp.status_code == 429 or resp.status_code >= 500:
                    last_exc = ProviderError(f"{url} returned HTTP {resp.status_code}")
                else:
                    return resp
            if attempt < self.retries:
                sleep = self.backoff_s * (2**attempt)
                log.info("retrying provider request", extra={"url": url, "attempt": attempt + 1, "sleep_s": sleep})
                time.sleep(sleep)
        raise ProviderError(f"request to {url} failed after {self.retries + 1} attempts: {last_exc}")

    def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("GET", url, **kwargs)

    def send_once(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        """One request, any status returned as is (callers that read Retry-After do their own retries)."""
        try:
            return self._client.request(method, url, **kwargs)
        except httpx.TransportError as exc:
            raise ProviderError(f"request to {url} failed: {exc}") from exc

    def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("POST", url, **kwargs)

    def close(self) -> None:
        self._client.close()
