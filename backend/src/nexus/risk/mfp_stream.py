"""MyFundedPerps account stream client (read-only WebSocket).

The stream pushes every order, fill, position and balance change of the accounts a key can reach. The Risk
Copilot uses it to know *when* its state is stale: each event bumps a version counter, and the copilot then
re-reads positions and working orders through the REST API (the authoritative source). Prices come from a
public market feed, so the stream does not need to carry marks.

Runs in a daemon thread with the synchronous ``websockets`` client:
* the key goes in the ``Authorization`` header of the upgrade request (never in the URL, never logged);
* a socket silent for 45 s is treated as dead; reconnects resume with ``resume``, ``last_seq`` and ``since``;
* backoff doubles up to 60 s on 429/503/network errors; 401/403 or close code 4001 stop the client for good
  (wrong key, wrong environment, or sandbox access lapsed) and the reason is reported.
"""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode

STREAM_URLS = {
    "live": "wss://account-stream.myfundedperpetuals.com/v1/stream",
    "sandbox": "wss://account-stream.myfundedperpetuals.com/v1/sandbox/stream",
}
SILENCE_S = 45.0
STATE_EVENTS = ("order", "fill", "position", "account", "snapshot")


class AccountStream:
    def __init__(
        self,
        api_key: str,
        environment: str,
        *,
        url: str | None = None,
        connect: Callable[..., Any] | None = None,
        silence_s: float = SILENCE_S,
    ) -> None:
        self._key = api_key
        self.url = url or STREAM_URLS[environment]
        self._connect = connect
        self.silence_s = silence_s
        self.state = "idle"  # idle | connecting | live | reconnecting | unavailable | closed
        self.reason: str | None = None
        self.version = 0
        self.stream_id: str | None = None
        self.last_seq: int | None = None
        self.last_time: int | None = None
        self.last_frame_at: float | None = None
        self.upstream_connected = True
        self.events: deque[dict[str, Any]] = deque(maxlen=50)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> AccountStream:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="mfp-account-stream", daemon=True)
            self._thread.start()
        return self

    def close(self) -> None:
        self._stop.set()
        if self.state != "unavailable":
            self.state = "closed"

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "state": self.state,
                "reason": self.reason,
                "version": self.version,
                "stream_id": self.stream_id,
                "last_seq": self.last_seq,
                "last_event_time": self.last_time,
                "seconds_since_frame": None
                if self.last_frame_at is None
                else round(time.monotonic() - self.last_frame_at, 1),
                "upstream_connected": self.upstream_connected,
                "events": list(self.events)[-12:],
            }

    # ------------------------------------------------------------------ frames
    def handle(self, frame: dict[str, Any]) -> bool:
        """Apply one frame; returns False when the server asks to reconnect."""
        kind = frame.get("type")
        with self._lock:
            self.last_frame_at = time.monotonic()
            if "seq" in frame:
                self.last_seq = int(frame["seq"])
            if "time" in frame:
                self.last_time = int(frame["time"])
            if kind == "hello":
                self.stream_id = frame.get("stream_id") or self.stream_id
                self.state, self.reason = "live", None
            elif kind == "heartbeat":
                self.upstream_connected = bool(frame.get("upstream_connected", True))
            elif kind == "reconnect":
                return False
            elif kind == "error":
                self.reason = f"{frame.get('code')}: {frame.get('message')}"
            if kind in STATE_EVENTS:
                self.version += 1
                if kind != "snapshot":
                    obj = frame.get(kind) or {}
                    self.events.append(
                        {
                            "type": kind,
                            "event": frame.get("event"),
                            "time": frame.get("time"),
                            "symbol": obj.get("symbol"),
                            "side": obj.get("side"),
                            "size": obj.get("size"),
                            "price": obj.get("price") or obj.get("fill_price"),
                            "reason": obj.get("close_reason") or obj.get("cancel_reason") or obj.get("reject_reason"),
                            "replay": bool(frame.get("replay")),
                        }
                    )
        return True

    # ------------------------------------------------------------------ loop
    def _url(self) -> str:
        if self.stream_id and self.last_seq is not None:
            q = {"resume": self.stream_id, "last_seq": self.last_seq}
            if self.last_time is not None:
                q["since"] = self.last_time
            return f"{self.url}?{urlencode(q)}"
        return self.url

    def _run(self) -> None:
        from websockets.exceptions import ConnectionClosed, InvalidStatus

        connect = self._connect
        if connect is None:
            from websockets.sync.client import connect as ws_connect

            connect = ws_connect
        backoff = 1.0
        while not self._stop.is_set():
            self.state = "connecting" if self.stream_id is None else "reconnecting"
            try:
                with connect(
                    self._url(),
                    additional_headers={"Authorization": f"Bearer {self._key}"},
                    open_timeout=15,
                    close_timeout=2,
                ) as ws:
                    backoff = 1.0
                    while not self._stop.is_set():
                        try:
                            raw = ws.recv(timeout=self.silence_s)
                        except TimeoutError:
                            self.reason = f"no frame for {self.silence_s:.0f} s; reconnecting"
                            break
                        if not self.handle(json.loads(raw)):
                            break
                    code = getattr(ws, "close_code", None)
                    if code == 4001:
                        self.state, self.reason = "unavailable", "key revoked, expired or sandbox access lapsed (4001)"
                        return
            except ConnectionClosed as exc:
                code = exc.rcvd.code if exc.rcvd else None
                if code == 4001:
                    self.state, self.reason = "unavailable", "key revoked, expired or sandbox access lapsed (4001)"
                    return
                self.reason = f"connection closed ({code})"
            except InvalidStatus as exc:
                status = exc.response.status_code
                if status in (401, 403):
                    self.state = "unavailable"
                    self.reason = f"upgrade rejected with HTTP {status} (wrong key or environment, or no access)"
                    return
                self.reason = f"upgrade rejected with HTTP {status}"
            except Exception as exc:  # network errors, closed sockets, proxies that refuse upgrades
                self.reason = f"{type(exc).__name__}: {str(exc)[:160]}"
            if self._stop.wait(backoff):
                break
            backoff = min(60.0, backoff * 2)
        if self.state != "unavailable":
            self.state = "closed"
