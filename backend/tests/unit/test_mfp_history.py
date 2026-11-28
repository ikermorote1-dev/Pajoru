from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from nexus.data.providers.base import HttpClient
from nexus.risk import mfp_api, mfp_history

from ..conftest import FIXTURES

T0 = 1_790_000_000_000


def fill(
    i: int,
    side: str,
    size: float,
    price: float,
    after_side: str,
    after_size: float,
    *,
    pnl: float = 0.0,
    fee: float = 1.0,
    stop: float | None = None,
    market: str = "binance|BTCUSDT",
) -> dict[str, Any]:
    return {
        "id": f"f{i:04d}",
        "market_id": market,
        "symbol": market.split("|")[1].replace("USDT", ""),
        "status": "filled",
        "side": side,
        "size": size,
        "fill_price": price,
        "fee": fee,
        "realized_pnl": pnl,
        "position_side_after": after_side,
        "position_size_after": after_size,
        "attached_stop_loss_price": stop,
        "settled_at": T0 + i * 3_600_000,
        "requested_at": T0 + i * 3_600_000,
    }


class TestRoundTrips:
    def test_add_partial_close_and_close_make_one_trade(self) -> None:
        fills = [
            fill(1, "buy", 1, 100, "long", 1, stop=98),
            fill(2, "buy", 1, 101, "long", 2),
            fill(3, "sell", 1, 103, "long", 1, pnl=2.5),
            fill(4, "sell", 1, 104, "flat", 0, pnl=3.5),
        ]
        (t,) = mfp_history.round_trips(list(reversed(fills)))  # the API returns newest first
        assert (t.side, t.entry_price, t.size, t.stop_price) == ("long", 100, 1, 98)
        assert t.realized_pnl == pytest.approx(6.0) and t.fees == pytest.approx(4.0) and t.net == pytest.approx(2.0)
        assert t.fills == 4 and t.hours == pytest.approx(3.0)

    def test_flip_closes_one_trade_and_opens_the_next(self) -> None:
        fills = [
            fill(1, "buy", 1, 100, "long", 1),
            fill(2, "sell", 3, 99, "short", 2, pnl=-1.0),  # closes the long and opens a 2-unit short
            fill(3, "buy", 2, 97, "flat", 0, pnl=4.0),
        ]
        a, b = mfp_history.round_trips(fills)
        assert (a.side, a.net) == ("long", pytest.approx(-1.0 - 2.0))
        assert (b.side, b.size, b.entry_price, b.net) == ("short", 2, 99, pytest.approx(4.0 - 1.0))

    def test_unfilled_orders_and_other_markets_are_separate(self) -> None:
        fills = [
            fill(1, "buy", 1, 100, "long", 1),
            {**fill(2, "sell", 1, 100, "flat", 0), "status": "rejected"},
            fill(3, "sell", 1, 50, "short", 1, market="binance|ETHUSDT"),
            fill(4, "sell", 1, 101, "flat", 0, pnl=1.0),
        ]
        trades = mfp_history.round_trips(fills)
        assert [t.market for t in trades] == ["BTC"]  # the ETH short is still open


class TestR:
    def test_attached_stop_gives_true_r_and_others_use_the_median_stop_distance(self) -> None:
        fills = []
        for k in range(3):  # three stopped trades, stop 2 % below entry, each loses exactly 1 R before fees
            fills += [
                fill(10 * k, "buy", 1, 100, "long", 1, fee=0, stop=98),
                fill(10 * k + 1, "sell", 1, 98, "flat", 0, pnl=-2.0, fee=0),
            ]
        fills += [fill(100, "buy", 10, 200, "long", 10, fee=0), fill(101, "sell", 10, 204, "flat", 0, pnl=40.0, fee=0)]
        trades = mfp_history.round_trips(fills)
        assert mfp_history.assign_r(trades, None) == "median_stop_distance"
        assert [t.r for t in trades[:3]] == [pytest.approx(-1.0)] * 3
        assert trades[3].r == pytest.approx(40.0 / (0.02 * 200 * 10)) and trades[3].r_basis == "median_stop_distance"
        mfp_history.assign_r(trades, 20.0)
        assert trades[3].r == pytest.approx(2.0) and trades[0].r_basis == "attached_stop"


class TestHistoryEndpoint:
    FIX = json.loads((FIXTURES / "mfp_sandbox_account.json").read_text())

    def _http(self, fills: list[dict[str, Any]], seen: list[httpx.Request]) -> HttpClient:
        newest_first = list(reversed(fills))
        pages = [newest_first[i : i + 100] for i in range(0, len(newest_first), 100)] or [[]]

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            path = request.url.path
            if path == "/v1/accounts":
                return httpx.Response(200, json={"data": [{"id": "acc_fixture_0001", "status": "active"}]})
            if path.endswith("/trading-policy"):
                return httpx.Response(200, json={"data": self.FIX["policy"]})
            if path == "/v1/fills":
                k = int(request.url.params.get("cursor") or 0)
                more = k + 1 < len(pages)
                return httpx.Response(
                    200, json={"data": pages[k], "has_more": more, "next_cursor": str(k + 1) if more else None}
                )
            return httpx.Response(
                200,
                json={"data": {**self.FIX["account"], "balance": self.FIX["account"]["starting_balance"] + net - 7.5}},
            )

        net = 0.0
        for f in fills:
            net += f["realized_pnl"] - f["fee"]
        return HttpClient(transport=httpx.MockTransport(handler), retries=0)

    def test_history_with_pagination_simulation_and_reconciliation(self) -> None:
        fills = []
        for k in range(130):  # 65 round trips: 260 fills over three pages
            win = k % 3 == 0
            fills += [
                fill(4 * k, "buy", 1, 100, "long", 1, fee=0.5, stop=99),
                fill(4 * k + 1, "sell", 1, 102 if win else 99, "flat", 0, pnl=2.0 if win else -1.0, fee=0.5),
            ]
        seen: list[httpx.Request] = []
        key = "fp_test_history_key_789"
        client = mfp_api.MfpClient(key, self._http(fills, seen))
        out = mfp_history.history(client)
        assert {r.method for r in seen} == {"GET"} and key not in json.dumps(out)
        assert sum(r.url.path == "/v1/fills" for r in seen) == 3 and out["fills_read"] == 260
        s = out["summary"]
        assert s["trades"] == 130 and s["win_rate"] == pytest.approx(44 / 130, abs=1e-3)
        assert s["fees"] == pytest.approx(130.0) and s["r_trades"] == 130
        assert out["other_charges"] == pytest.approx(-7.5)  # balance minus realized − fees (e.g. swap)
        assert out["equity"][-1][1] == pytest.approx(100_000 + 44 * 2.0 - 86 * 1.0 - 130.0)
        assert out["compliance"]["status"] in ("active", "passed", "failed")
        sim = out["simulation"]
        assert sim and sim["status"] == "simulated" and len(sim["levels"]) == 6
        assert out["by_market"][0]["key"] == "BTC" and len(out["by_hour_ny"]) >= 1

    def test_few_trades_explain_why_there_is_no_simulation(self) -> None:
        fills = [fill(1, "buy", 1, 100, "long", 1, stop=99), fill(2, "sell", 1, 101, "flat", 0, pnl=1.0)]
        out = mfp_history.history(mfp_api.MfpClient("fp_test_x", self._http(fills, [])))
        assert out["simulation"] is None and "20" in out["simulation_needs"]
