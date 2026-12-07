"""Domain exceptions. The transport layer maps these to HTTP status codes."""

from __future__ import annotations


class DomainError(Exception):
    code = "DOMAIN_ERROR"

    def __init__(self, message: str, code: str | None = None, details: dict | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        self.details = details or {}


class InvalidConfig(DomainError):
    """Junction configuration is invalid (HTTP 422)."""

    code = "INVALID_CONFIG"


class InvalidRequest(DomainError):
    """Well-formed request that makes no sense for this junction (HTTP 422)."""

    code = "INVALID_REQUEST"


class CommandRejected(DomainError):
    """Operator command conflicts with current junction state (HTTP 409)."""

    code = "COMMAND_REJECTED"


class SafetyViolation(DomainError):
    """An action would break a hard safety invariant. Must never reach a controller."""

    code = "SAFETY_VIOLATION"


class JunctionNotFound(DomainError):
    code = "JUNCTION_NOT_FOUND"


class JunctionExists(DomainError):
    code = "JUNCTION_EXISTS"
