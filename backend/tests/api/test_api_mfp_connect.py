"""Keys are sent once and held server-side; the browser keeps only an expiring connection token."""

from __future__ import annotations

import json

import httpx
import pytest

from nexus.data.providers.base import HttpClient

from ..conftest import FIXTURES
from .conftest import Ctx


@pytest.fixture
def mfp(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str | None]]:
    from nexus.risk import mfp_api

    fix = json.loads((FIXTURES / "mfp_sandbox_account.json").read_text())
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.headers.get("Authorization")))
        path = request.url.path
        if path == "/v1/accounts":
            return httpx.Response(200, json={"data": [{"id": "acc_fixture_0001", "status": "active"}]})
        if path.endswith("/trading-policy"):
            return httpx.Response(200, json={"data": fix["policy"]})
        if path == "/v1/positions":
            return httpx.Response(200, json={"data": []})
        if path == "/v1/fills":
            fill = {
                "id": "f1",
                "settled_at": 1_795_000_000_000,
                "symbol": "BTC",
                "market_id": "binance|BTCUSDT",
                "side": "buy",
                "size": 0.01,
                "fill_price": 60_000,
                "notional": 600,
                "fee": 0.2,
                "realized_pnl": 0,
                "position_side_after": "long",
                "position_size_after": 0.01,
            }
            return httpx.Response(200, json={"data": [fill], "has_more": False})
        return httpx.Response(200, json={"data": fix["account"]})

    monkeypatch.setattr(
        mfp_api, "HttpClient", lambda **kw: HttpClient(transport=httpx.MockTransport(handler), retries=0)
    )
    return seen


def test_connect_holds_the_key_and_returns_a_token(api: Ctx, mfp: list[tuple[str, str | None]]) -> None:
    key = "fp_test_secretkey123"
    r = api.post("/api/v1/risk/mfp/connect", json={"api_key": key})
    assert r.status_code == 200, r.text
    body = r.json()
    token = body["connection"]
    assert token.startswith("mfpc_") and key not in r.text and body["environment"] == "sandbox"
    assert "beta" in body["notice"]
    # later requests carry only the token; the server still talks to MyFundedPerps with the key
    snap = api.post("/api/v1/risk/mfp/snapshot", json={"api_key": token})
    assert snap.status_code == 200, snap.text
    assert key not in snap.text and token not in snap.text
    assert all(auth == f"Bearer {key}" for method, auth in mfp) and {m for m, _ in mfp} == {"GET"}
    # dropped tokens stop working
    assert api.post("/api/v1/risk/mfp/disconnect", json={"connection": token}).json() == {"dropped": True}
    gone = api.post("/api/v1/risk/mfp/snapshot", json={"api_key": token})
    assert gone.status_code == 422 and "expired" in gone.text


def test_unknown_token_is_refused(api: Ctx, mfp: list[tuple[str, str | None]]) -> None:
    r = api.post("/api/v1/risk/mfp/snapshot", json={"api_key": "mfpc_not-a-real-token"})
    assert r.status_code == 422 and not mfp


def test_desk_analytics_from_one_account_read(api: Ctx, mfp: list[tuple[str, str | None]]) -> None:
    token = api.post("/api/v1/risk/mfp/connect", json={"api_key": "fp_test_desk"}).json()["connection"]
    r = api.post("/api/v1/risk/mfp/desk", json={"api_key": token})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["method_id"] == "risk.desk_analytics" and d["environment"] == "sandbox"
    assert "••••" in d["account_number"] and d["fills_read"] == 1
    assert d["recent_fills"][0]["action"] == "open" and d["exposure"][0]["net"] == 600
    assert d["pass_path"]["available"] is False and d["summary"]["start"] > 0
    reads = len(mfp)
    api.post("/api/v1/risk/mfp/desk", json={"api_key": token})
    assert len(mfp) == reads  # the second visit within 30 s uses the shared read


def test_demo_replays_a_recorded_sandbox_account_without_any_network(api: Ctx) -> None:
    r = api.post("/api/v1/risk/mfp/connect", json={"api_key": "demo"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["environment"] == "sandbox" and body["demo_recorded_at"] > 0 and body["accounts"] == 1
    desk = api.post("/api/v1/risk/mfp/desk", json={"api_key": body["connection"]}).json()
    assert desk["demo_recorded_at"] == body["demo_recorded_at"] and desk["fills_read"] > 0
    assert desk["summary"]["trades"] > 0 and "••••" in desk["account_number"]
    policy = api.post("/api/v1/risk/policy", json={"mfp": {"api_key": body["connection"]}, "days": 5, "n_paths": 1000})
    assert policy.status_code == 200 and policy.json()["value"]["account"]["environment"] == "sandbox"
    # what the account cost comes from the account and /v1/account-summary; a sandbox account costs nothing
    assert policy.json()["value"]["account"]["funding"] == {
        "challenge_price": 0,
        "spent_all_accounts": 0,
        "payouts_all_accounts": 0,
        "accounts": 1,
    }
    # 17 own trades, topped up to 20 with the assumed edge; this sandbox account loses after costs
    v = policy.json()["value"]
    assert v["account"]["trades"] == 17 and v["account"]["assumed_trades"] == 3
    assert v["account"]["own_expectancy_r"] < 0 and v["expectancy_after_costs_r"] < 0


def test_demo_cards_cannot_be_published(api: Ctx) -> None:
    token = api.post("/api/v1/risk/mfp/connect", json={"api_key": "demo"}).json()["connection"]
    r = api.post("/api/v1/risk/mfp/card/publish", json={"api_key": token})
    assert r.status_code == 422 and "demo" in r.text


def test_robustness_report_is_served(api: Ctx) -> None:
    r = api.get("/api/v1/risk/policy/robustness")
    assert r.status_code == 200 and len(r.json()["cells"]) == 12


def test_demo_replay_resizes_the_recorded_trades_without_look_ahead(api: Ctx) -> None:
    token = api.post("/api/v1/risk/mfp/connect", json={"api_key": "demo"}).json()["connection"]
    r = api.post("/api/v1/risk/policy/replay", json={"api_key": token})
    assert r.status_code == 200, r.text
    body = r.json()
    v = body["value"]
    assert body["status"] == "simulated" and any("Hypothetical" in w for w in body["warnings"])
    assert len(v["trades"]) == 17 and "••••" in v["account"]["account_number"]
    # the first trade is sized from the assumed edge alone; later ones only from trades closed before them
    assert v["trades"][0]["own_trades_known"] == 0 and v["trades"][0]["assumed_trades"] == 20
    assert all(t["own_trades_known"] < t["n"] for t in v["trades"])
    # this account loses after costs: the replay stops risking and ends with a smaller loss
    assert any(t["policy_reason"] == "stop: losing edge" for t in v["trades"])
    assert v["policy"]["equity_usd"] > v["actual"]["equity_usd"]
    assert v["difference_usd"] == v["policy"]["equity_usd"] - v["actual"]["equity_usd"]


def test_demo_gate_blocks_on_the_recorded_accounts_losing_edge(api: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    from nexus.risk import copilot

    from ..unit.test_copilot import FakeFeed

    monkeypatch.setattr(copilot, "HyperliquidFeed", lambda *a, **kw: FakeFeed({"BTC": 90_000.0, "ETH": 3_000.0}))
    token = api.post("/api/v1/risk/mfp/connect", json={"api_key": "demo"}).json()["connection"]
    order = {"market_id": "binance|BTCUSDT", "side": "buy", "size": 0.05, "stop_pct": 2}
    r = api.post("/api/v1/risk/gate", json={"api_key": token, "order": order})
    assert r.status_code == 200, r.text
    g = r.json()["gate"]
    assert g["decision"] == "BLOCK"
    assert {c["id"]: c["status"] for c in g["checks"]}["edge"] == "fail"
    limits = api.post("/api/v1/risk/gate", json={"api_key": token, "order": order, "mode": "limits"}).json()["gate"]
    assert limits["decision"] in ("GO", "RESIZE") and not any(c["id"] == "edge" for c in limits["checks"])
