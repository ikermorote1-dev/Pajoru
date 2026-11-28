from __future__ import annotations

import json

import httpx
import pytest

from nexus.data.providers.base import HttpClient

from ..conftest import FIXTURES
from .conftest import Ctx

SMALL = {"win_rates": [0.3, 0.4, 0.5, 0.6], "payoffs": [1.0, 1.5, 2.0, 2.5], "n_paths": 200}


def test_pass_map_with_a_manual_point(api: Ctx) -> None:
    body = {**SMALL, "profile_id": "mfp-signature", "account_size": 100000, "position": {"win_rate": 0.45, "payoff": 2}}
    r = api.post("/api/v1/risk/pass-map", json=body)
    assert r.status_code == 200, r.text
    res = r.json()
    v = res["value"]
    assert res["status"] == "simulated" and res["provenance"]["method_id"] == "risk.pass_map"
    assert len(v["layers"]["p_pass"]) == 4 and len(v["layers"]["p_pass"][0]) == 4
    assert v["position"]["source"] == "manual" and v["position"]["inside_grid"] is True
    assert v["cost_per_trade_r"] > 0 and len(v["breakeven_win_rate"]) == 4
    assert res["uncertainty"]["kind"] == "mc_se"


def test_pass_map_with_bot_trades(api: Ctx) -> None:
    trades = [2.0, -1.0, -1.0, 2.1, -1.05] * 8
    body = {**SMALL, "position": {"r_multiples": trades, "source": "bot_lab"}, "trades_per_day": 2}
    v = api.post("/api/v1/risk/pass-map", json=body).json()["value"]
    pos = v["position"]
    assert pos["source"] == "bot_lab" and pos["trades"] == 40 and pos["win_rate"] == pytest.approx(0.4)
    assert v["costs_in_trades"] is True and v["cost_per_trade_r"] == 0.0
    assert pos["cloud_summary"]["resamples"] == 400 and "p_pass_own_trades" in pos


def test_pass_map_validates(api: Ctx) -> None:
    url = "/api/v1/risk/pass-map"
    assert api.post(url, json={**SMALL, "win_rates": [0.5, 0.4, 0.6]}).status_code == 422
    assert api.post(url, json={**SMALL, "position": {"win_rate": 0.5}}).status_code == 422
    both = {**SMALL, "position": {"win_rate": 0.5, "payoff": 1}, "mfp": {"api_key": "fp_test_x"}}
    assert api.post(url, json=both).status_code == 422
    huge = {"win_rates": [0.2 + 0.02 * i for i in range(30)], "payoffs": [0.5 + 0.1 * i for i in range(30)]}
    assert api.post(url, json={**huge, "n_paths": 4000}).status_code == 422


def test_pass_map_with_a_myfundedperps_account(api: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    from nexus.risk import mfp_api

    fix = json.loads((FIXTURES / "mfp_sandbox_account.json").read_text())
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.method)
        path = request.url.path
        if path == "/v1/accounts":
            return httpx.Response(200, json={"data": [{"id": "acc_fixture_0001", "status": "active"}]})
        if path.endswith("/trading-policy"):
            return httpx.Response(200, json={"data": fix["policy"]})
        if path == "/v1/fills":
            return httpx.Response(200, json={"data": [], "has_more": False})
        return httpx.Response(200, json={"data": fix["account"]})

    monkeypatch.setattr(
        mfp_api, "HttpClient", lambda **kw: HttpClient(transport=httpx.MockTransport(handler), retries=0)
    )
    r = api.post("/api/v1/risk/pass-map", json={**SMALL, "mfp": {"api_key": "fp_test_passmap"}})
    assert r.status_code == 200, r.text
    v = r.json()["value"]
    assert set(seen) == {"GET"} and "fp_test_passmap" not in r.text
    assert v["account"]["environment"] == "sandbox" and v["account"]["rules_from_account"] is True
    own = mfp_api.rules_to_params(fix["account"], fix["policy"])
    assert v["params"]["profit_target_pct"] == pytest.approx(own.profit_target_pct)
    assert v["params"]["max_drawdown_pct"] == pytest.approx(own.max_drawdown_pct)
    assert v["position"]["trades"] == 0 and "unavailable" in v["position"]
