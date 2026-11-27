"""Object storage abstraction for raw provider archives and exported reports."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from nexus.core.errors import NotFound, ValidationFailed

_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-/]{0,500}$")


def validate_key(key: str) -> str:
    if not _KEY_RE.fullmatch(key) or ".." in key.split("/") or key.endswith("/"):
        raise ValidationFailed(f"invalid object key {key!r}")
    return key


@dataclass(frozen=True)
class ObjectRef:
    key: str
    sha256: str
    size: int
    content_type: str


class ObjectStore(Protocol):
    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> ObjectRef: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> None: ...


class LocalObjectStore:
    """Filesystem-backed store with atomic writes and path-traversal protection."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / validate_key(key)).resolve()
        if self.root not in path.parents:
            raise ValidationFailed(f"object key escapes the store root: {key!r}")
        return path

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> ObjectRef:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return ObjectRef(key, hashlib.sha256(data).hexdigest(), len(data), content_type)

    def get(self, key: str) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise NotFound(f"object {key!r} not found")
        return path.read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


class MemoryObjectStore:
    """In-memory store for tests."""

    def __init__(self) -> None:
        self._data: dict[str, tuple[bytes, str]] = {}
        self._lock = threading.Lock()

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> ObjectRef:
        validate_key(key)
        with self._lock:
            self._data[key] = (data, content_type)
        return ObjectRef(key, hashlib.sha256(data).hexdigest(), len(data), content_type)

    def get(self, key: str) -> bytes:
        with self._lock:
            if key not in self._data:
                raise NotFound(f"object {key!r} not found")
            return self._data[key][0]

    def exists(self, key: str) -> bool:
        with self._lock:
            return key in self._data

    def delete(self, key: str) -> None:
        with self._lock:
            self._data.pop(key, None)
