"""HTTP transport: sends API requests and decodes the JSON answers."""

from __future__ import annotations

import json
import re
import socket
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Tuple

from .errors import ApiError, InvalidArgumentError, TransportError
from .support import QueryValue, query_string

#: A transport sends one request and returns (status, body). It raises any exception when the
#: request does not complete (that becomes a TransportError) and TimeoutError on a timeout.
Transport = Callable[[str, str, Dict[str, str], Optional[bytes], float], Tuple[int, str]]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Redirects are never followed, so a request can never be sent on to another host."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


class UrllibTransport:
    """The default transport: the standard library, with proxies from the environment and no redirects."""

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(_NoRedirect())

    def __call__(self, method: str, url: str, headers: Dict[str, str], body: Optional[bytes], timeout: float) -> Tuple[int, str]:
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=timeout) as response:
                return response.status, _text(response.read(), response.headers)
        except urllib.error.HTTPError as error:  # non-2xx answers, including redirects
            try:
                data = error.read()
            finally:
                error.close()
            return error.code, _text(data, error.headers)
        except urllib.error.URLError as error:
            if isinstance(error.reason, (socket.timeout, TimeoutError)):
                raise TimeoutError(str(error.reason)) from error
            raise


def _text(data: bytes, headers: Any) -> str:
    charset = None
    if headers is not None:
        try:
            charset = headers.get_content_charset()
        except AttributeError:
            charset = None
    try:
        return data.decode(charset or "utf-8", errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


class Requester:
    """Internal: builds URLs, sends requests, retries safe ones and decodes the answers."""

    def __init__(self, api_host: str, user_agent: str, retries: int, timeout: float, transport: Transport) -> None:
        self.api_host = api_host
        self.user_agent = user_agent
        self.retries = retries
        self.timeout = timeout
        self.transport = transport

    def url(self, path: str, query: Optional[Mapping[str, QueryValue]] = None, raw: Iterable[str] = ()) -> str:
        return f"https://{self.api_host}/{path.lstrip('/')}{query_string(query or {}, raw)}"

    def get(self, path: str, query: Optional[Mapping[str, QueryValue]] = None, raw: Iterable[str] = (), retry: bool = True) -> Dict[str, Any]:
        """GET, retried on network failures unless `retry` is False (requests that are not safe to repeat)."""
        url = self.url(path, query, raw)
        attempt = 0
        while True:
            try:
                return self._send("GET", url)
            except TransportError:
                if not retry or attempt >= self.retries:
                    raise
                time.sleep(0.25 * (attempt + 1))
                attempt += 1

    def post_json(self, path: str, payload: Mapping[str, Any], query: Optional[Mapping[str, QueryValue]] = None) -> Dict[str, Any]:
        """POST a JSON body. Never retried, so a payment is never created twice."""
        try:
            body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        except (TypeError, ValueError):
            raise InvalidArgumentError("The request body could not be encoded as JSON.") from None
        return self._send("POST", self.url(path, query), body)

    def _send(self, method: str, url: str, body: Optional[bytes] = None) -> Dict[str, Any]:
        redacted = _redact(url)
        headers = {"Accept": "application/json", "User-Agent": self.user_agent}
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            status, text = self.transport(method, url, headers, body, self.timeout)
        except (TimeoutError, socket.timeout) as error:
            raise TransportError(f"Request to {redacted} failed: timed out after {self.timeout:g} s", error) from None
        except Exception as error:  # noqa: BLE001 - any failure to complete is a transport error
            raise TransportError(f"Request to {redacted} failed: {_describe(error)}", error) from None
        return _decode(status, text, redacted)


def _decode(status: int, body: str, url: str) -> Dict[str, Any]:
    try:
        data = json.loads(body)
    except (TypeError, ValueError):
        data = None
    is_object = isinstance(data, dict)
    if status < 200 or status >= 300:
        message = _error_message(data) if is_object else ""
        raise ApiError(f"PayGate.to answered HTTP {status} for {url}{': ' + message if message else '.'}", status, body, url)
    if not is_object:
        raise ApiError(f"PayGate.to returned a response that is not a JSON object for {url}.", status, body, url)
    status_field = data.get("status")
    if isinstance(status_field, str) and status_field.lower() == "error":
        message = _error_message(data)
        raise ApiError(f"PayGate.to reported an error for {url}{': ' + message if message else '.'}", status, body, url)
    result: Dict[str, Any] = data
    return result


def _error_message(data: Mapping[str, Any]) -> str:
    for key in ("message", "error", "detail"):
        value = data.get(key)
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            return str(value)
    return ""


def _describe(error: BaseException) -> str:
    text = str(error) or type(error).__name__
    reason = getattr(error, "reason", None)
    if isinstance(reason, BaseException) and str(reason) not in text:
        text = f"{text} ({reason})"
    # Some libraries quote the request URL: drop every query string (wallets, callback tokens).
    return re.sub(r"(https?://[^\s?()\"']*)\?[^\s()\"']*", r"\1", text, flags=re.I)


def _redact(url: str) -> str:
    """Drop the query string from URLs placed in error messages (it holds wallets and callbacks)."""
    pos = url.find("?")
    return url if pos == -1 else url[:pos]
