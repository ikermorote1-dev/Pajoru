"""API tests for Event Intelligence (System 07) and Risk Intelligence (System 06)."""

from __future__ import annotations

import json

import httpx
import numpy as np
import pytest

from nexus.core.timeutil import to_ms
from nexus.data.providers.base import HttpClient
from nexus.events.seed import seed_events

from ..conftest import FIXTURES
from .conftest import Ctx


class TestEvents:
    def test_seed_list_and_filters(self, api: Ctx) -> None:
        seed_events(api.services)
        assert seed_events(api.services) == 0  # idempotent
        items = api.get("/api/v1/events").json()["items"]
        assert len(items) >= 40
        fomc = api.get("/api/v1/events", params={"category": "monetary_policy"}).json()["items"]
        assert all(e["category"] == "monetary_policy" for e in fomc)
        assert all(e["source_name"] for e in items)
        assert {e["status"] for e in items} == {"observed"}

    def test_create_requires_source_and_research_scope(self, api: Ctx) -> None:
        body = {
            "title": "Test exchange outage",
            "category": "market_structure",
            "occurs_at": "2022-03-01T12:00:00Z",
            "source_name": "Exchange status page",
            "precision": "hour",
        }
        assert api.post("/api/v1/events", "viewer", json=body).status_code == 403
        r = api.post("/api/v1/events", json=body)
        assert r.status_code == 200 and r.json()["verification"] == "user_submitted"
        bad = {**body, "title": "No source", "source_name": ""}
        assert api.post("/api/v1/events", json=bad).status_code == 422
        early = {**body, "title": "Known too early", "known_at": "2022-02-01T00:00:00Z"}
        assert api.post("/api/v1/events", json=early).status_code == 422

    def test_detect_and_study(self, api: Ctx) -> None:
        sid = api.series["SYN-BTC"]
        created = api.post("/api/v1/events/detect", json={"series_id": sid, "threshold": 5}).json()["created"]
        assert created and all(e["origin"] == "synthetic" and e["status"] == "simulated" for e in created)
        assert all("unknown" in (e["description"] or "") for e in created)  # no invented causes
        ids = [e["id"] for e in created]
        body = {"series_ids": [sid, api.series["SYN-ETH"]], "event_ids": ids, "placebo_draws": 50}
        r = api.post("/api/v1/events/study", json=body)
        assert r.status_code == 200, r.text
        res = r.json()
        assert res["status"] == "estimated" and len(res["value"]["assets"]) == 2
        a = res["value"]["assets"][0]
        assert len(a["mean_car"]) == 49 and a["n_events"] >= 1
        # the synthetic generator has no market-wide jump inside this 6-month window: explicit 422
        r2 = api.post("/api/v1/events/study", json={"series_ids": [sid], "synthetic_truth": True})
        assert r2.status_code == 422 and r2.json()["error"]["code"] == "insufficient_data"


class TestRisk:
    def test_profiles_include_official_mfp(self, api: Ctx) -> None:
        items = api.get("/api/v1/risk/profiles").json()["items"]
        mfp = [p for p in items if p["firm"] == "MyFundedPerps"]
        assert len(mfp) == 5 and all(p["verified"] for p in mfp)
        assert not any(p["id"].endswith("-reported") for p in items)

    def test_mfp_snapshot_route(self, api: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
        from nexus.risk import mfp_api

        fix = json.loads((FIXTURES / "mfp_sandbox_account.json").read_text())

        def handler(request: httpx.Request) -> httpx.Response:
            if request.method != "GET":
                return httpx.Response(405)
            if request.url.path == "/v1/accounts":
                return httpx.Response(200, json={"data": [{"id": "acc_fixture_0001", "status": "active"}]})
            if request.url.path.endswith("/trading-policy"):
                return httpx.Response(200, json={"data": fix["policy"]})
            if request.url.path == "/v1/positions":
                return httpx.Response(200, json={"data": []})
            return httpx.Response(200, json={"data": fix["account"]})

        monkeypatch.setattr(
            mfp_api, "HttpClient", lambda **kw: HttpClient(transport=httpx.MockTransport(handler), retries=0)
        )
        r = api.post("/api/v1/risk/mfp/snapshot", who="viewer", json={"api_key": "fp_test_abc"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "observed" and body["environment"] == "sandbox"
        assert body["accounts"][0]["rules"]["daily_loss_pct"] == 0.04 and "fp_test_abc" not in r.text
        missing = api.post("/api/v1/risk/mfp/snapshot", who="viewer", json={})
        assert missing.status_code == 422
        bad = api.post("/api/v1/risk/mfp/snapshot", who="viewer", json={"api_key": "not-a-key"})
        assert bad.status_code == 422

    def test_analyze_equity_with_profile(self, api: Ctx) -> None:
        t0 = to_ms("2025-03-03T00:00:00Z")
        rng = np.random.default_rng(1)
        eq = 50_000 + np.cumsum(rng.normal(20, 150, 300))
        body = {
            "equity": [[t0 + i * 3_600_000, float(v)] for i, v in enumerate(eq)],
            "profile_id": "mfp-signature-reported",
        }
        res = api.post("/api/v1/risk/analyze-equity", json=body).json()
        assert res["status"] == "calculated"
        assert res["value"]["compliance"]["status"] in ("active", "passed", "failed")
        assert not any("NOT verified" in w for w in res["warnings"])  # official rules (legacy id resolves)
        assert {"to_max_drawdown_floor", "to_daily_loss_floor"} <= set(res["value"]["compliance"]["distance"])
        assert res["value"]["health"]["score"] >= 0

    def test_prop_challenge_endpoint(self, api: Ctx) -> None:
        body = {
            "profile_id": "mfp-prime-reported",
            "model": {"win_rate": 0.45, "reward_risk": 2.0},
            "risk_grid": [0.005, 0.01],
            "n_paths": 500,
            "max_days": 30,
            "seed": 1,
        }
        res = api.post("/api/v1/risk/prop-challenge", json=body).json()
        assert res["status"] == "simulated" and res["provenance"]["seed"] == 1
        assert len(res["value"]["levels"]) == 2 and "disclaimer" in res["value"]
        again = api.post("/api/v1/risk/prop-challenge", json=body).json()
        assert again["value"]["levels"] == res["value"]["levels"]

    def test_series_tail(self, api: Ctx) -> None:
        res = api.get(f"/api/v1/risk/series/{api.series['SYN-BTC']}/tail").json()
        assert res["value"]["tail"]["historical_es"] >= res["value"]["tail"]["historical_var"] > 0

    def test_csv_account_flow(self, api: Ctx) -> None:
        acc = api.post(
            "/api/v1/risk/accounts",
            json={
                "name": "Eval",
                "kind": "csv",
                "starting_balance": 50_000,
                "rule_profile_id": "mfp-select-reported",
            },
        ).json()
        lines = ["time,symbol,side,qty,price,fee,realized_pnl"]
        for i in range(40):
            pnl = 120 if i % 3 else -150
            lines.append(f"2025-05-{1 + i // 4:02d}T{10 + i % 4:02d}:00:00Z,BTC,sell,0.01,60000,0.03,{pnl}")
        up = api.post(
            f"/api/v1/risk/accounts/{acc['id']}/statement",
            files={"file": ("s.csv", "\n".join(lines), "text/csv")},
        ).json()
        assert up["new_fills"] == 40
        rep = api.get(f"/api/v1/risk/accounts/{acc['id']}/report").json()
        assert rep["value"]["account"]["fills"] == 40
        assert rep["value"]["fees"]["total_fees"] > 0
        # empirical simulator from this account's own R-multiples
        sim = api.post(
            "/api/v1/risk/prop-challenge",
            json={
                "profile_id": "mfp-select-reported",
                "account_id": acc["id"],
                "risk_amount_for_r": 150,
                "risk_grid": [0.003],
                "n_paths": 300,
            },
        ).json()
        assert sim["value"]["model"]["kind"] == "empirical"

    def test_accounts_are_private(self, api: Ctx) -> None:
        acc = api.post(
            "/api/v1/risk/accounts", json={"name": "Mine", "kind": "manual", "starting_balance": 1000}
        ).json()
        assert api.get(f"/api/v1/risk/accounts/{acc['id']}/report", "admin").status_code == 403

    def test_hyperliquid_address_validation(self, api: Ctx) -> None:
        r = api.post(
            "/api/v1/risk/accounts",
            json={"name": "HL", "kind": "hyperliquid", "starting_balance": 1000, "address": "not-an-address"},
        )
        assert r.status_code == 422


def test_mfp_history_route(api: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    from nexus.risk import mfp_api

    fix = json.loads((FIXTURES / "mfp_sandbox_account.json").read_text())
    fills = [
        {
            "id": "a",
            "market_id": "binance|BTCUSDT",
            "symbol": "BTC",
            "status": "filled",
            "side": "buy",
            "size": 1,
            "fill_price": 100,
            "fee": 0.5,
            "realized_pnl": 0,
            "position_side_after": "long",
            "position_size_after": 1,
            "attached_stop_loss_price": 99,
            "settled_at": 1_790_000_000_000,
            "requested_at": 1_790_000_000_000,
        },
        {
            "id": "b",
            "market_id": "binance|BTCUSDT",
            "symbol": "BTC",
            "status": "filled",
            "side": "sell",
            "size": 1,
            "fill_price": 102,
            "fee": 0.5,
            "realized_pnl": 2,
            "position_side_after": "flat",
            "position_size_after": 0,
            "settled_at": 1_790_003_600_000,
            "requested_at": 1_790_003_600_000,
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method != "GET":
            return httpx.Response(405)
        path = request.url.path
        if path == "/v1/accounts":
            return httpx.Response(200, json={"data": [{"id": "acc_fixture_0001", "status": "active"}]})
        if path.endswith("/trading-policy"):
            return httpx.Response(200, json={"data": fix["policy"]})
        if path == "/v1/fills":
            return httpx.Response(200, json={"data": list(reversed(fills)), "has_more": False})
        return httpx.Response(200, json={"data": fix["account"]})

    monkeypatch.setattr(
        mfp_api, "HttpClient", lambda **kw: HttpClient(transport=httpx.MockTransport(handler), retries=0)
    )
    r = api.post("/api/v1/risk/mfp/history", who="viewer", json={"api_key": "fp_test_history"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["environment"] == "sandbox" and body["summary"]["trades"] == 1
    assert body["summary"]["net_pnl"] == 1.0 and body["trades"][0]["r"] == 1.0  # (2 − 1 fee) ÷ (1 × 1)
    assert body["simulation"] is None and "fp_test_history" not in r.text
