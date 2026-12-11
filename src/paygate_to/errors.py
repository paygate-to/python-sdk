"""Exceptions raised by the SDK. All of them derive from PayGateError."""

from __future__ import annotations

from typing import Optional


class PayGateError(Exception):
    """Base class of every error raised by the SDK."""


class InvalidArgumentError(PayGateError, ValueError):
    """Your input was rejected before any request was made."""


class TransportError(PayGateError):
    """The request never completed: DNS, TLS, timeout, connection reset."""

    def __init__(self, message: str, cause: Optional[BaseException] = None) -> None:
        super().__init__(message)
        self.cause = cause


class ApiError(PayGateError):
    """PayGate.to answered with an error, a non-2xx status or a body that is not JSON."""

    def __init__(self, message: str, status_code: int = 0, response_body: str = "", url: str = "") -> None:
        super().__init__(message)
        #: HTTP status code (0 if no response).
        self.status_code = status_code
        #: Raw response body.
        self.response_body = response_body
        #: Request URL without its query string.
        self.url = url
