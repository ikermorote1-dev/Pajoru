from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nexus.api.app import create_app
from nexus.control.users import create_api_key, create_user
from nexus.core.security import Role
from nexus.core.timeutil import to_ms
from nexus.data.ingest import ingest
from nexus.data.providers.synthetic import SyntheticProvider
from nexus.services import Services

from ..conftest import make_settings

PASSWORD = "correct horse battery staple"
START, END = to_ms("2022-01-01"), to_ms("2022-06-30T23:00:00Z")


class Ctx:
    def __init__(self, client: TestClient, services: Services, keys: dict[str, str], series: dict[str, int]):
        self.client = client
        self.services = services
        self.keys = keys
        self.series = series

    def h(self, who: str = "researcher") -> dict[str, str]:
        return {"Authorization": f"Bearer {self.keys[who]}"}

    def get(self, url: str, who: str = "researcher", **kw: Any) -> Any:
        return self.client.get(url, headers=self.h(who), **kw)

    def post(self, url: str, who: str = "researcher", **kw: Any) -> Any:
        return self.client.post(url, headers=self.h(who), **kw)

    def drain(self) -> int:
        from nexus.jobs.worker import Worker

        return Worker(self.services).drain()


@pytest.fixture(scope="module")
def api(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Ctx]:
    tmp: Path = tmp_path_factory.mktemp("api")
    settings = make_settings(tmp, allow_registration=True)
    services = Services.create(settings)
    p = SyntheticProvider()
    series: dict[str, int] = {}
    for sym in ("SYN-BTC", "SYN-ETH", "SYN-SOL"):
        series[sym] = int(ingest(services, p, sym, "1h", START, END)["series_id"])
    series["SYN-BTC-funding"] = int(
        ingest(services, p, "SYN-BTC", "1h", START, END, kind="funding")["series_id"]
    )
    keys: dict[str, str] = {}
    with services.db.session() as s:
        for role in (Role.VIEWER, Role.RESEARCHER, Role.ADMIN):
            user = create_user(s, f"{role.value}@test.local", PASSWORD, role=role)
            scopes = {
                "viewer": ["read"],
                "researcher": ["read", "research"],
                "admin": ["read", "research", "admin"],
            }[role.value]
            _, key = create_api_key(s, user.id, f"{role.value} key", scopes)
            keys[role.value] = key
    app = create_app(settings, services)
    with TestClient(app) as client:
        yield Ctx(client, services, keys, series)
    services.close()
