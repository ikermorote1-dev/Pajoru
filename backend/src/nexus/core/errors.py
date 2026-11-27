"""Domain errors. Each maps to one HTTP status and a stable machine-readable code."""

from __future__ import annotations

from typing import Any


class NexusError(Exception):
    code = "internal_error"
    http_status = 500

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class ValidationFailed(NexusError):
    code = "validation_failed"
    http_status = 422


class InsufficientData(NexusError):
    """Not enough observations for a method to produce a meaningful result."""

    code = "insufficient_data"
    http_status = 422


class LookAheadError(NexusError):
    """A point-in-time view was asked for data after its cursor."""

    code = "look_ahead_violation"
    http_status = 400


class NotFound(NexusError):
    code = "not_found"
    http_status = 404


class Conflict(NexusError):
    code = "conflict"
    http_status = 409


class AuthenticationRequired(NexusError):
    code = "authentication_required"
    http_status = 401


class PermissionDenied(NexusError):
    code = "permission_denied"
    http_status = 403


class RateLimited(NexusError):
    code = "rate_limited"
    http_status = 429

    def __init__(self, message: str, *, retry_after_s: float, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, details=details)
        self.retry_after_s = retry_after_s


class ProviderError(NexusError):
    """A data provider failed or returned something unexpected."""

    code = "provider_error"
    http_status = 502


class ChecksumMismatch(ProviderError):
    code = "checksum_mismatch"


class ToolPermissionError(NexusError):
    """An agent tried to call a tool it is not allowed to use."""

    code = "tool_permission_denied"
    http_status = 403
