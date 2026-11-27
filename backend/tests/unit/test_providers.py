"""Provider adapters against recorded real responses (no network needed)."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile

import httpx
import numpy as np
import pytest

from nexus.core.errors import ChecksumMismatch, ProviderError, ValidationFailed
from nexus.core.objectstore import MemoryObjectStore
from nexus.core.timeutil import to_ms
from nexus.data.providers.base import HttpClient
from nexus.data.providers.binance_archive import BinanceArchiveProvider, parse_funding_csv, parse_kline_csv
from nexus.data.providers.csv_import import parse_ohlcv_csv
from nexus.data.providers.hyperliquid import (
    HyperliquidProvider,
    coin_from_symbol,
    parse_candles,
    parse_funding,
)
from nexus.data.providers.synthetic import UNIVERSE, SyntheticProvider, generate_market, ground_truth

from ..conftest import FIXTURES


def _zip(name: str, text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(name, text)
    return buf.getvalue()


class TestBinanceParsing:
    def test_header_and_headerless_layouts(self) -> None:
        """Acceptance B-2: both layouts parse to the same structure."""
        with_header = parse_kline_csv((FIXTURES / "binance_um_BTCUSDT_1h_2024-01_head.csv").read_text())
        without = parse_kline_csv((FIXTURES / "binance_um_BTCUSDT_1h_2020-01_head.csv").read_text())
        assert len(with_header) == 6 and len(without) == 6
        assert with_header.ts[0] == to_ms("2024-01-01T00:00:00Z")
        assert without.ts[0] == to_ms("2020-01-01T00:00:00Z")
        assert with_header.close[0] == pytest.approx(42503.5)
        assert without.open[0] == pytest.approx(7189.43)
        assert np.all(np.diff(with_header.ts) == 3_600_000)

    def test_same_rows_identical_with_or_without_header(self) -> None:
        text = (FIXTURES / "binance_um_BTCUSDT_1h_2024-01_head.csv").read_text()
        headerless = "\n".join(text.splitlines()[1:])
        a, b = parse_kline_csv(text), parse_kline_csv(headerless)
        assert a.ts.tolist() == b.ts.tolist() and a.close.tolist() == b.close.tolist()

    def test_microsecond_timestamps(self) -> None:
        row = "1735689600000000,1,2,0.5,1.5,10,1735693199999999,15,3,1,1,0"
        assert parse_kline_csv(row).ts[0] == 1_735_689_600_000

    def test_funding(self) -> None:
        f = parse_funding_csv((FIXTURES / "binance_um_BTCUSDT_fundingRate_2024-01_head.csv").read_text())
        assert len(f) == 4 and f.interval_hours[0] == 8 and f.rate[0] == pytest.approx(0.00037409)

    def test_unexpected_header_rejected(self) -> None:
        with pytest.raises(ProviderError):
            parse_kline_csv("time,o,h,l,c,v\n1,2,3,4,5,6")


def _binance_transport(files: dict[str, bytes], checksums: dict[str, str]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path.lstrip("/")
        if path.endswith(".CHECKSUM"):
            base = path.removesuffix(".CHECKSUM")
            if base in checksums:
                return httpx.Response(200, text=f"{checksums[base]}  {base.rsplit('/', 1)[-1]}\n")
            return httpx.Response(404)
        if path in files:
            return httpx.Response(200, content=files[path])
        return httpx.Response(404)

    return httpx.MockTransport(handler)


class TestBinanceArchiveProvider:
    REL = "data/futures/um/monthly/klines/BTCUSDT/1h/BTCUSDT-1h-2024-01.zip"

    def _provider(
        self, blob: bytes, checksum: str, store: MemoryObjectStore | None = None
    ) -> BinanceArchiveProvider:
        http = HttpClient(transport=_binance_transport({self.REL: blob}, {self.REL: checksum}), retries=0)
        return BinanceArchiveProvider("https://data.binance.vision", store=store, http=http)

    def test_verified_download_is_parsed_and_archived(self) -> None:
        blob = _zip(
            "BTCUSDT-1h-2024-01.csv", (FIXTURES / "binance_um_BTCUSDT_1h_2024-01_head.csv").read_text()
        )
        store = MemoryObjectStore()
        p = self._provider(blob, hashlib.sha256(blob).hexdigest(), store)
        res = p.fetch_bars("BTCUSDT", "1h", to_ms("2024-01-01"), to_ms("2024-01-31T23:00:00Z"))
        assert len(res.bars) == 6
        assert res.sources[0].checksum_verified
        assert store.exists("raw/binance_um/monthly/klines/BTCUSDT/1h/BTCUSDT-1h-2024-01.zip")

    def test_checksum_mismatch_is_rejected(self) -> None:
        """Acceptance B-1."""
        blob = _zip(
            "BTCUSDT-1h-2024-01.csv", (FIXTURES / "binance_um_BTCUSDT_1h_2024-01_head.csv").read_text()
        )
        p = self._provider(blob, "0" * 64)
        with pytest.raises(ChecksumMismatch):
            p.fetch_bars("BTCUSDT", "1h", to_ms("2024-01-01"), to_ms("2024-01-31T23:00:00Z"))

    def test_missing_month_produces_warning_not_failure(self) -> None:
        p = self._provider(b"", "")
        res = p.fetch_bars("BTCUSDT", "1h", to_ms("2019-01-01"), to_ms("2019-01-31T23:00:00Z"))
        assert len(res.bars) == 0 and res.warnings

    def test_unsupported_resolution(self) -> None:
        with pytest.raises(ValidationFailed):
            self._provider(b"", "").fetch_bars("BTCUSDT", "2h", 0, 1)


class TestHyperliquid:
    def test_parse_recorded_candles(self) -> None:
        bars = parse_candles(
            json.loads((FIXTURES / "hyperliquid_candles_BTC_1h_2026-11-27.json").read_text())
        )
        assert len(bars) == 6
        assert np.all(np.diff(bars.ts) == 3_600_000)
        assert np.all(bars.high >= bars.low)

    def test_early_daily_history_has_zero_volume(self) -> None:
        bars = parse_candles(
            json.loads((FIXTURES / "hyperliquid_candles_BTC_1d_2023-01-01.json").read_text())
        )
        assert np.all(bars.volume == 0)  # real provider quirk the quality checker must flag

    def test_parse_funding_rounds_to_hour(self) -> None:
        f = parse_funding(json.loads((FIXTURES / "hyperliquid_funding_BTC_2024-01-01.json").read_text()))
        assert len(f) >= 3 and np.all(f.ts % 3_600_000 == 0)

    def test_pagination_requests_chunks(self) -> None:
        calls: list[dict[str, object]] = []
        candles = json.loads((FIXTURES / "hyperliquid_candles_BTC_1h_2026-11-27.json").read_text())

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            calls.append(body)
            return httpx.Response(200, json=candles if len(calls) == 1 else [])

        p = HyperliquidProvider(
            "https://api.hyperliquid.xyz", http=HttpClient(transport=httpx.MockTransport(handler))
        )
        start = candles[0]["t"]
        res = p.fetch_bars("BTC", "1h", start, start + 3_600_000 * 12_000)
        assert len(calls) == 3  # 12 000 candles / 5 000 per page
        assert len(res.bars) == 6

    def test_symbol_normalisation(self) -> None:
        assert coin_from_symbol("BTC-PERP") == "BTC"
        assert coin_from_symbol("kPEPE") == "kPEPE"


class TestCsvImport:
    def test_aliases_and_timezone(self) -> None:
        text = (
            "Date,Open,High,Low,Close,Volume\n"
            "2024-01-01 09:00,1,2,0.5,1.5,10\n"
            "2024-01-01 10:00,1.5,2,1,1.8,12\n"
        )
        bars = parse_ohlcv_csv(text, source_timezone="Europe/Madrid")
        assert bars.ts[0] == to_ms("2024-01-01T08:00:00Z")

    def test_naive_without_timezone_is_rejected(self) -> None:
        with pytest.raises(ValidationFailed):
            parse_ohlcv_csv("time,open,high,low,close\n2024-01-01 09:00,1,2,0.5,1.5\n")

    def test_missing_columns(self) -> None:
        with pytest.raises(ValidationFailed):
            parse_ohlcv_csv("time,price\n1,2\n")


class TestSynthetic:
    def test_deterministic(self) -> None:
        a = SyntheticProvider(seed=7).fetch_bars("SYN-ETH", "1h", 0, 2**62).bars
        b = SyntheticProvider(seed=7).fetch_bars("SYN-ETH", "1h", 0, 2**62).bars
        assert a.snapshot("x") == b.snapshot("x")

    def test_ohlc_consistent_and_flagged(self) -> None:
        m = generate_market(7)
        for bars in m.bars.values():
            assert np.all(bars.low <= np.minimum(bars.open, bars.close) * (1 + 1e-12))
            assert np.all(bars.high >= np.maximum(bars.open, bars.close) * (1 - 1e-12))
            assert bars.meta["synthetic"] is True
        assert SyntheticProvider.synthetic is True

    def test_ground_truth_has_all_shock_kinds(self) -> None:
        gt = ground_truth()
        kinds = {s["kind"] for s in gt["shocks"]}  # type: ignore[index]
        assert kinds == {"market_jump", "idio_jump", "volume_spike"}
        assert 0.1 < float(gt["stressed_fraction"]) < 0.4  # type: ignore[arg-type]

    def test_universe(self) -> None:
        assert len(UNIVERSE) == 8
