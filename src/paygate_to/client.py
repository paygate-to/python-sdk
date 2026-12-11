"""Entry point of the PayGate.to Python SDK."""

from __future__ import annotations

import math
from typing import Mapping, Optional

from .callback import CallbackVerifier, KeyResolver
from .card import CardApi
from .crypto import CryptoApi
from .errors import InvalidArgumentError
from .http import Requester, Transport, UrllibTransport
from .support import api_domain as _api_domain
from .support import checkout_domain as _checkout_domain

VERSION = "1.0.0"


class PayGate:
    """Card and crypto payments without KYC, paid out instantly to your own wallets.

        from paygate_to import PayGate

        paygate = PayGate(
            api_domain="api-myshop-1a2b3c4d5e6f7a8b9c0d1e2f.paygate.to",  # required: your dedicated endpoint or own API domain
            checkout_domain="checkout.myshop.com",                         # your own domain, for hosted payment pages
        )

        paygate.card        # card payments, payouts in USDC
        paygate.crypto      # crypto payments with a QR code in your app, or the hosted multi-coin page
        paygate.callbacks   # verify PayGate.to's signature on payment confirmations
    """

    def __init__(
        self,
        api_domain: str,
        checkout_domain: Optional[str] = None,
        *,
        timeout: float = 30.0,
        retries: int = 1,
        transport: Optional[Transport] = None,
        user_agent: Optional[str] = None,
        callback_keys: Optional[Mapping[str, str]] = None,
        key_resolver: Optional[KeyResolver] = None,
    ) -> None:
        """
        api_domain: required. Host for API calls: your free dedicated endpoint (api-….paygate.to) or your
            own API domain. The shared api.paygate.to no longer accepts requests.
        checkout_domain: your own domain for the hosted payment pages (required to build hosted payment
            URLs). PayGate addresses are not accepted.
        timeout: seconds before a request is abandoned (default 30).
        retries: extra attempts for GET requests that fail at the network level (default 1). POST is never retried.
        transport: your own transport (see paygate_to.http.Transport); default: the standard library.
        user_agent: overrides the User-Agent header.
        callback_keys / key_resolver: keys for paygate.callbacks (default: the bundled "v1" key).
        """
        self.api_domain = _api_domain(api_domain)
        self.checkout_domain = _checkout_domain(checkout_domain) if checkout_domain else ""
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= 86400:
            raise InvalidArgumentError("timeout must be a number of seconds between 0 and 86400.")
        if isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
            raise InvalidArgumentError("retries must be a whole number, 0 or more.")
        if transport is not None and not callable(transport):
            raise InvalidArgumentError("transport must be callable.")
        requester = Requester(
            api_host=self.api_domain,
            user_agent=user_agent or f"paygate-python/{VERSION}",
            retries=retries,
            timeout=float(timeout),
            transport=transport or UrllibTransport(),
        )
        self.card = CardApi(requester, self.checkout_domain)
        self.crypto = CryptoApi(requester, self.checkout_domain)
        self.callbacks = CallbackVerifier(callback_keys, key_resolver)

    def __repr__(self) -> str:
        return f"PayGate(api_domain={self.api_domain!r}, checkout_domain={self.checkout_domain!r})"
