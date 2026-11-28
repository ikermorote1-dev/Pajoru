"""The server's own MyFundedPerps key (NEXUS_MFP_API_KEY) is the operator's account: only admins may use it."""

from __future__ import annotations

import json

import httpx
import pytest
from pydantic import SecretStr

from nexus.data.providers.base import HttpClient

from ..conftest import FIXTURES
from .conftest import Ctx


@pytest.fixture
def server_key(api: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    from nexus.risk import mfp_api

    fix = json.loads((FIXTURES / "mfp_sandbox_account.json").read_text())

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/accounts":
            return httpx.Response(200, json={"data": [{"id": "acc_fixture_0001", "status": "active"}]})
        if path.endswith("/trading-policy"):
            return httpx.Response(200, json={"data": fix["policy"]})
        if path == "/v1/positions":
            return httpx.Response(200, json={"data": []})
        if path == "/v1/fills":
            return httpx.Response(200, json={"data": [], "has_more": False})
        return httpx.Response(200, json={"data": fix["account"]})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(mfp_api, "HttpClient", lambda **kw: HttpClient(transport=transport, retries=0))
    monkeypatch.setattr(api.services.settings, "mfp_api_key", SecretStr("fp_test_operator_key"))


@pytest.mark.parametrize("path", ["/api/v1/risk/mfp/snapshot", "/api/v1/risk/mfp/history", "/api/v1/risk/mfp/card"])
def test_only_admins_fall_back_to_the_server_key(api: Ctx, server_key: None, path: str) -> None:
    for who in ("viewer", "researcher"):
        r = api.post(path, who=who, json={})
        assert r.status_code == 422, (who, r.text)
        assert "provide a MyFundedPerps API key" in r.text
    assert api.client.post(path, json={}).status_code in (401, 403, 422)  # anonymous
    r = api.post(path, who="admin", json={})
    assert r.status_code == 200, r.text
    assert "fp_test_operator_key" not in r.text


def test_publishing_never_uses_the_server_key(api: Ctx, server_key: None) -> None:
    r = api.post("/api/v1/risk/mfp/card/publish", who="admin", json={})
    assert r.status_code == 422 and "your own" in r.text


def test_an_admin_cannot_deactivate_their_own_account(api: Ctx) -> None:
    me = api.get("/api/v1/auth/me", who="admin").json()
    r = api.client.patch(f"/api/v1/control/users/{me['user_id']}", headers=api.h("admin"), json={"is_active": False})
    assert r.status_code == 422 and "own account" in r.text
    assert api.get("/api/v1/auth/me", who="admin").json()["user_id"] == me["user_id"]  # still works
