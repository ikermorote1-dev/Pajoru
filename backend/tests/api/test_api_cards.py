from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from nexus.data.providers.base import HttpClient

from ..conftest import FIXTURES
from .conftest import Ctx

T0 = 1_790_000_000_000
H = 3_600_000


def _fills(n: int) -> list[dict[str, Any]]:
    out = []
    for k in range(n):
        pnl = 1000.0 if k % 3 == 0 else -500.0
        base = {"market_id": "binance|BTCUSDT", "symbol": "BTC", "status": "filled", "size": 500, "fee": 25.0}
        t = T0 + k * 5 * H
        out += [
            {**base, "id": f"o{k}", "side": "buy", "fill_price": 100, "realized_pnl": 0, "position_side_after": "long",
             "position_size_after": 500, "attached_stop_loss_price": 99, "settled_at": t, "requested_at": t},
            {**base, "id": f"c{k}", "side": "sell", "fill_price": 100 + pnl / 500, "realized_pnl": pnl,
             "position_side_after": "flat", "position_size_after": 0,
             "settled_at": t + 2 * H, "requested_at": t + 2 * H},
        ]  # fmt: skip
    return list(reversed(out))


@pytest.fixture
def mfp(monkeypatch: pytest.MonkeyPatch) -> list[str]:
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
            return httpx.Response(200, json={"data": _fills(30), "has_more": False})
        return httpx.Response(200, json={"data": fix["account"]})

    monkeypatch.setattr(
        mfp_api, "HttpClient", lambda **kw: HttpClient(transport=httpx.MockTransport(handler), retries=0)
    )
    return seen


def test_card_is_built_read_only_and_never_echoes_the_key(api: Ctx, mfp: list[str]) -> None:
    r = api.post("/api/v1/risk/mfp/card", who="viewer", json={"api_key": "fp_test_card_secret"})
    assert r.status_code == 200, r.text
    card = r.json()
    assert set(mfp) == {"GET"} and "fp_test_card_secret" not in r.text
    assert card["kind"] == "pajoru.trader_card" and card["environment"] == "sandbox"
    assert card["trades"]["count"] == 30 and card["odds"]["status"] == "simulated"
    assert "••••" in card["account"]["number"] and len(card["fingerprint"]["sha256"]) == 64


def test_publish_share_and_unpublish(api: Ctx, mfp: list[str]) -> None:
    body = {"api_key": "fp_test_card_secret"}
    assert api.post("/api/v1/risk/mfp/card/publish", who="viewer", json=body).status_code == 403
    r = api.post("/api/v1/risk/mfp/card/publish", json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    cid = out["id"]
    assert cid.startswith("card_") and out["path"] == f"/card/{cid}"
    assert "fp_test_card_secret" not in r.text

    public = api.client.get(f"/api/v1/cards/{cid}")  # no credentials: anyone with the link
    assert public.status_code == 200
    got = public.json()
    assert got["card"]["fingerprint"] == out["card"]["fingerprint"] and "owner_id" not in got
    assert any(c["id"] == cid for c in api.get("/api/v1/cards").json()["items"])

    assert api.client.delete(f"/api/v1/cards/{cid}", headers=api.h("researcher")).status_code == 200
    assert api.client.get(f"/api/v1/cards/{cid}").status_code == 404
    assert api.client.get("/api/v1/cards/card_doesnotexist").status_code == 404


def test_only_the_owner_can_unpublish(api: Ctx, mfp: list[str]) -> None:
    cid = api.post("/api/v1/risk/mfp/card/publish", json={"api_key": "fp_test_x"}).json()["id"]
    from nexus.control.users import create_api_key, create_user
    from nexus.core.security import Role

    with api.services.db.session() as s:
        other = create_user(s, "other-researcher@test.local", "correct horse battery staple", role=Role.RESEARCHER)
        _, key = create_api_key(s, other.id, "other", ["read", "research"])
    r = api.client.delete(f"/api/v1/cards/{cid}", headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 404
    assert api.client.get(f"/api/v1/cards/{cid}").status_code == 200
