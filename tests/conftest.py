import json
from urllib.parse import urlsplit

import pytest

API = "api-test8585859-0123456789abcdef01234567.paygate.to"
CHECKOUT = "checkout.example8585859.com"


class FakeTransport:
    """Records requests and replays queued responses, in place of the network."""

    def __init__(self):
        self.requests = []
        self.queue = []

    def respond(self, body, status=200):
        self.queue.append(("ok", status, body if isinstance(body, str) else json.dumps(body)))
        return self

    def fail(self, error=None):
        self.queue.append(("error", error or ConnectionRefusedError("[Errno 111] Connection refused"), None))
        return self

    def timeout(self):
        self.queue.append(("error", TimeoutError("timed out"), None))
        return self

    def __call__(self, method, url, headers, body, timeout):
        self.requests.append({"method": method, "url": url, "headers": headers, "body": body, "timeout": timeout})
        if not self.queue:
            raise AssertionError(f"No response queued for {method} {url}")
        kind, a, b = self.queue.pop(0)
        if kind == "error":
            raise a
        return a, b

    @property
    def last(self):
        return self.requests[-1]

    @property
    def last_path(self):
        return urlsplit(self.last["url"]).path

    @property
    def last_query(self):
        url = self.last["url"]
        return url.split("?", 1)[1] if "?" in url else ""

    @property
    def last_json(self):
        return json.loads(self.last["body"].decode("utf-8"))


@pytest.fixture
def http():
    return FakeTransport()


@pytest.fixture
def paygate(http):
    from paygate_to import PayGate

    return PayGate(API, CHECKOUT, transport=http)
