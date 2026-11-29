"""MyFundedPerps account stream client (read-only WebSocket).

The stream pushes every order, fill, position and balance change of the accounts a key can reach. The Risk
Copilot uses it to know *when* its state is stale: each event bumps a version counter, and the copilot then
re-reads positions and working orders through the REST API (the authoritative source). Prices come from a
public market feed, so the stream does not need to carry marks.

Runs in a daemon thread with the synchronous ``websockets`` client:
* the key goes in the ``Authorization`` header of the upgrade request (never in the URL, never logged);
* a socket silent for 45 s is treated as dead; reconnects resume with ``resume``, ``last_seq`` and ``since``;
* close codes follow the guide: ``1012`` (after a ``reconnect`` frame) reconnects at once, ``4008`` reconnects
  without resuming to get a fresh snapshot, ``1011`` and ``4013`` back off with jitter, and ``4001`` (like an
  upgrade refused with 401/403) stops the client for good: wrong key, wrong environment or sandbox lapsed;
* an upgrade refused with 429 or 503 waits at least ``Retry-After``; other failures back off exponentially
  with jitter, up to 60 s;
* replayed events are de-duplicated by ``id`` (``fire_id`` for price alerts);
* one socket per key: every copilot session that uses the same key shares it (``shared_stream``).
"""

from __future__ import annotations

import hashlib
import json
import random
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
_JITTER = random.Random()  # noqa: S311 - reconnect jitter, not security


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
        self._seen: deque[str] = deque(maxlen=500)  # ids of events already applied (replays repeat them)
        self._fresh = False  # next connection without resume (4008: client was too slow)
        self._now = False  # next connection without waiting (1012: service restarting)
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

    def _closed_for_good(self, code: int | None) -> bool:
        """Apply a close code; True when the key must not be retried."""
        if code == 4001:
            self.state, self.reason = "unavailable", "key revoked, expired or sandbox access lapsed (4001)"
            return True
        if code == 4008:
            self._fresh, self.reason = True, "client read too slowly (4008); reconnecting for a fresh snapshot"
        elif code == 1012:
            self._now, self.reason = True, "service restarting (1012); reconnecting"
        elif code in (1011, 4013):
            self.reason = f"service busy ({code}); reconnecting with backoff"
        return False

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
                self._now = True
                return False
            elif kind == "error":
                self.reason = f"{frame.get('code')}: {frame.get('message')}"
            elif kind == "notice" and frame.get("code") == "accounts_truncated":
                self.reason = "this key reaches more accounts than one stream follows; use a key with an account list"
            payload = frame.get(kind) if isinstance(kind, str) else None
            ident = frame.get("fire_id") or (payload.get("id") if isinstance(payload, dict) else None)
            if ident is not None and kind != "snapshot":
                tag = f"{kind}:{frame.get('event')}:{ident}"
                # fills and alert fires are unique; any other event is a duplicate only when replayed
                if tag in self._seen and (kind in ("fill", "price_alert") or frame.get("replay")):
                    return True
                self._seen.append(tag)
            if kind == "account" and frame.get("event") == "removed":
                self.reason = "an account left this key's reach (archived or removed from the key)"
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
        if self._fresh:
            self._fresh = False
            self.stream_id, self.last_seq = None, None
            return self.url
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
                    if self._closed_for_good(code):
                        return
            except ConnectionClosed as exc:
                code = exc.rcvd.code if exc.rcvd else None
                if self._closed_for_good(code):
                    return
                self.reason = f"connection closed ({code})"
            except InvalidStatus as exc:
                status = exc.response.status_code
                if status in (401, 403):
                    self.state = "unavailable"
                    self.reason = f"upgrade rejected with HTTP {status} (wrong key or environment, or no access)"
                    return
                self.reason = f"upgrade rejected with HTTP {status}"
                try:
                    retry_after = float(exc.response.headers.get("Retry-After") or 0)
                except ValueError:
                    retry_after = 0.0
                backoff = max(backoff, min(300.0, retry_after))
            except Exception as exc:  # network errors, closed sockets, proxies that refuse upgrades
                self.reason = f"{type(exc).__name__}: {str(exc)[:160]}"
            if self._now:
                self._now = False
                continue
            if self._stop.wait(backoff + _JITTER.uniform(0, backoff / 2)):
                break
            backoff = min(60.0, backoff * 2)
        if self.state != "unavailable":
            self.state = "closed"


# ------------------------------------------------------------------ one socket per key
_SHARED: dict[str, tuple[AccountStream, int]] = {}
_SHARED_LOCK = threading.Lock()


def shared_stream(api_key: str, environment: str) -> AccountStream:
    """The stream for this key, started once and shared ("open one socket per key")."""
    kid = hashlib.sha256(api_key.encode()).hexdigest()
    with _SHARED_LOCK:
        found = _SHARED.get(kid)
        if found is not None and found[0].state not in ("closed", "unavailable"):
            _SHARED[kid] = (found[0], found[1] + 1)
            return found[0]
        stream = AccountStream(api_key, environment).start()
        _SHARED[kid] = (stream, 1)
        return stream


def release_stream(stream: AccountStream) -> None:
    """Drop one user of a shared stream; the socket closes when nobody uses it."""
    with _SHARED_LOCK:
        for kid, (s, n) in list(_SHARED.items()):
            if s is stream:
                if n <= 1:
                    del _SHARED[kid]
                    s.close()
                else:
                    _SHARED[kid] = (s, n - 1)
                return
    stream.close()
