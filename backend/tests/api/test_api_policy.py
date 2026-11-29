from __future__ import annotations

import json

import httpx
import pytest

from nexus.data.providers.base import HttpClient

from ..conftest import FIXTURES
from .conftest import Ctx

FAST = {"days": 10, "trades_per_day": 2, "n_paths": 2000}


def test_policy_from_a_manual_edge(api: Ctx) -> None:
    body = {**FAST, "profile_id": "mfp-signature", "account_size": 100000, "win_rate": 0.45, "payoff": 1.6}
    r = api.post("/api/v1/risk/policy", json=body)
    assert r.status_code == 200, r.text
    res = r.json()
    v = res["value"]
    assert res["status"] == "simulated" and res["provenance"]["method_id"] == "risk.optimal_sizing"
    assert len(v["start_of_day"]["risk"]) == 10 and len(v["start_of_day"]["risk"][0]) == len(v["grid"]["equity"])
    assert v["optimal"]["p_pass"] >= 0 and v["best_fixed"]["risk"] > 0
    assert v["now"] is None and v["inputs"]["source"] == "manual"
    assert res["uncertainty"]["kind"] == "ci"


def test_policy_from_r_multiples_and_a_current_state(api: Ctx) -> None:
    trades = [1.9, -1.0, -1.0, 2.2, -0.9, 0.4] * 5
    now = {"equity_pct": 0.01, "day_pnl_pct": -0.005, "trades_left_today": 1}
    r = api.post("/api/v1/risk/policy", json={**FAST, "r_multiples": trades, "now": now})
    assert r.status_code == 200, r.text
    v = r.json()["value"]
    assert v["inputs"]["source"] == "r_multiples" and v["inputs"]["costs_in_outcomes"] is True
    assert v["now"]["state"] == "active" and v["now"]["trades_left_today"] == 1
    assert v["now"]["day_start_rel"] == pytest.approx(0.015)


def test_policy_validates(api: Ctx) -> None:
    url = "/api/v1/risk/policy"
    assert api.post(url, json={**FAST, "days": 0}).status_code == 422
    assert api.post(url, json={**FAST, "profile_id": "generic-trailing-eod"}).status_code == 422
    both = {**FAST, "now": {"equity_pct": 0, "day_pnl_pct": 0}, "mfp": {"api_key": "fp_test_x"}}
    assert api.post(url, json=both).status_code == 422


def test_policy_reads_a_myfundedperps_account(api: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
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
    r = api.post("/api/v1/risk/policy", json={**FAST, "mfp": {"api_key": "fp_test_policy"}})
    assert r.status_code == 200, r.text
    v = r.json()["value"]
    assert set(seen) == {"GET"} and "fp_test_policy" not in r.text
    assert v["account"]["environment"] == "sandbox" and v["account"]["uses_own_trades"] is False
    risk = fix["account"]["risk"]
    start = fix["account"]["starting_balance"]
    assert v["now"]["equity_rel"] == pytest.approx((risk["equity"] - start) / start)
    # start-of-day equity is recovered from the daily floor: floor + 4 % of the starting balance
    assert v["now"]["day_start_rel"] == pytest.approx((risk["daily_loss_floor"] + 0.04 * start - start) / start)
    assert v["inputs"]["target"] == pytest.approx(0.08) and v["inputs"]["daily_loss"] == pytest.approx(0.04)
    # no trades today in the fixture: the whole daily budget is left; the account number is masked
    assert v["account"]["trades_today"] == 0 and v["now"]["trades_left_today"] == FAST["trades_per_day"]
    assert "••••" in v["account"]["account_number"]
