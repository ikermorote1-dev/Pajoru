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
