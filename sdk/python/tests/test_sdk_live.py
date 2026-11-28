"""SDK integration test against a live Pajoru server (acceptance F-1, Python side)."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

nexus = pytest.importorskip("nexus")

import uvicorn  # noqa: E402

from nexus.api.app import create_app  # noqa: E402
from nexus.config import Settings  # noqa: E402
from nexus.control.users import create_api_key, create_user  # noqa: E402
from nexus.core.security import Role  # noqa: E402
from nexus.core.timeutil import to_ms  # noqa: E402
from nexus.data.ingest import ingest  # noqa: E402
from nexus.data.providers.synthetic import SyntheticProvider  # noqa: E402
from nexus.services import Services  # noqa: E402
from nexus_sdk import NexusClient, NexusError  # noqa: E402


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def live(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[str, str]]:
    tmp: Path = tmp_path_factory.mktemp("sdk")
    settings = Settings(
        env="test",
        database_url=f"sqlite:///{tmp}/sdk.db",
        object_store_path=tmp / "objects",
        embedded_worker=True,
        worker_poll_interval_s=0.05,
        log_json=False,
        rate_limit_capacity=10_000,
        rate_limit_refill_per_s=10_000,
    )
    services = Services.create(settings)
    p = SyntheticProvider()
    for sym in ("SYN-BTC", "SYN-ETH"):
        ingest(services, p, sym, "1h", to_ms("2022-01-01"), to_ms("2022-04-30T23:00:00Z"))
    with services.db.session() as s:
        u = create_user(s, "sdk@test.local", "correct horse battery", role=Role.RESEARCHER)
        _, key = create_api_key(s, u.id, "sdk", ["read", "research"])
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings, services), host="127.0.0.1", port=port, log_level="warning", ws="websockets-sansio"
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", key
    server.should_exit = True
    thread.join(timeout=10)
    services.close()


def test_rest_workflow(live: tuple[str, str]) -> None:
    url, key = live
    with NexusClient(url, key) as nx:
        assert nx.health()["database"] is True
        btc = nx.find_series("SYN-BTC")
        eth = nx.find_series("SYN-ETH")
        vol = nx.volatility(btc["id"], window=168)
        assert vol.status == "calculated" and len(vol.snapshots[0]) == 64
        corr = nx.correlation([btc["id"], eth["id"]])
        assert corr.status == "estimated" and corr.value["matrix"][0][1] > 0
        sim = nx.scenario(series_id=btc["id"], model="gbm", horizon=48, n_paths=200, seed=3)
        assert sim.is_simulated
        exp = nx.experiment(
            {
                "name": "sdk",
                "series_id": btc["id"],
                "signal": "tsmom",
                "bootstrap": 0,
                "validation": {"method": "single"},
            }
        )
        assert exp["status"] == "succeeded"
        assert nx.rerun(exp["id"])["status"] == "reproduced"
        with pytest.raises(NexusError) as err:
            nx.volatility(999_999)
        assert err.value.status == 404 and err.value.request_id


def test_websocket_replay(live: tuple[str, str]) -> None:
    pytest.importorskip("websockets")
    url, key = live
    with NexusClient(url, key) as nx:
        btc = nx.find_series("SYN-BTC")
        sess = nx.replay_session([btc["id"]], "2022-02-01", "2022-02-10", lookback=50)
        frames = list(nx.replay_stream(sess["id"], speed=50, steps=5))
        cursors = [f["cursor"] for f in frames]
        assert cursors[0] == sess["start"] and cursors == sorted(cursors) and len(frames) >= 4
        assert all(max(b[0] for b in f["series"][0]["bars"]) <= f["cursor"] for f in frames)
