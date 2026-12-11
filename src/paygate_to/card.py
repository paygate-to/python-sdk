"""Card payments: Visa, Mastercard, Apple Pay, Google Pay and more, paid out in USDC on Polygon."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Union

from .errors import ApiError, InvalidArgumentError
from .http import Requester
from .support import (
    Amount,
    assert_shares,
    format_amount,
    query_string,
    require_checkout_host,
    text_of as _text,
    validate_branding,
    validate_callback,
    validate_share,
    validate_shares,
    validate_wallet,
)


@dataclass(frozen=True)
class CardWallet:
    """The wallet created for one card order."""

    #: Encrypted address for the payment link, already URL-encoded by PayGate.to.
    address_in: str
    #: The order's Polygon deposit address (matches address_in in the callback).
    polygon_address_in: str
    callback_url: str
    #: For payment_status().
    ipn_token: str
    #: The full API response.
    raw: Dict[str, Any] = field(repr=False, compare=False)


@dataclass(frozen=True)
class CardProvider:
    """A card provider from providers()."""

    #: Value for the provider argument of payment_url(), e.g. "stripe".
    id: str
    name: str
    status: str
    active: bool
    minimum_currency: str
    minimum_amount: str
    #: Fees as PayGate.to returns them, e.g. "2% + Provider". Show it as it is; empty when not sent.
    fees: str


@dataclass(frozen=True)
class Conversion:
    """A converted amount: value as a plain decimal string and the rate used."""

    value: str
    exchange_rate: str


@dataclass(frozen=True)
class CardPaymentStatus:
    status: str
    paid: bool
    value_coin: str
    txid_out: str
    coin: str


class CardApi:
    """Card payments, paid out in USDC on Polygon.

        wallet = paygate.card.create_wallet("0xYourUsdcWallet", callback_url)
        url = paygate.card.payment_url(wallet, "49.90", "buyer@example.com", "EUR")
    """

    def __init__(self, api: Requester, checkout_host: str) -> None:
        self._api = api
        self._checkout_host = checkout_host

    def create_wallet(self, payout_wallet: str, callback_url: str) -> CardWallet:
        """Create the wallet for one order (GET /control/wallet.php). The same callback URL always returns the same wallet."""
        return self._request_wallet(
            "control/wallet.php",
            {"address": validate_wallet(payout_wallet, "Payout wallet"), "callback": validate_callback(callback_url)},
        )

    def create_affiliate_wallet(
        self,
        payout_wallet: str,
        callback_url: str,
        affiliate_wallet: str,
        affiliate_fee: Optional[Amount] = None,
        merchant_fee: Optional[Amount] = None,
    ) -> CardWallet:
        """White-label: split each payout with an affiliate wallet.

        Without fees the affiliate earns the default commission (affiliate.php). With fees,
        affiliate_fee + merchant_fee must equal 0.99 (custom-affiliate.php).
        """
        query = {
            "address": validate_wallet(payout_wallet, "Payout wallet"),
            "callback": validate_callback(callback_url),
            "affiliate": validate_wallet(affiliate_wallet, "Affiliate wallet"),
        }
        if affiliate_fee is None and merchant_fee is None:
            return self._request_wallet("control/affiliate.php", query)
        query["affiliate_fee"] = validate_share(affiliate_fee, "affiliate_fee")
        query["merchant_fee"] = validate_share(merchant_fee, "merchant_fee")
        assert_shares([query["affiliate_fee"], query["merchant_fee"]])
        return self._request_wallet("control/custom-affiliate.php", query)

    def create_sub_affiliate_wallet(
        self,
        payout_wallet: str,
        callback_url: str,
        affiliate_wallet: str,
        sub_affiliate_wallet: str,
        affiliate_fee: Amount,
        sub_affiliate_fee: Amount,
        merchant_fee: Amount,
    ) -> CardWallet:
        """White-label with a sub-affiliate (custom-sub-affiliate.php). The three fees must total 0.99."""
        query = {
            "address": validate_wallet(payout_wallet, "Payout wallet"),
            "callback": validate_callback(callback_url),
            "affiliate": validate_wallet(affiliate_wallet, "Affiliate wallet"),
            "affiliate_fee": validate_share(affiliate_fee, "affiliate_fee"),
            "merchant_fee": validate_share(merchant_fee, "merchant_fee"),
            "sub_affiliate_fee": validate_share(sub_affiliate_fee, "sub_affiliate_fee"),
            "sub_affiliate": validate_wallet(sub_affiliate_wallet, "Sub-affiliate wallet"),
        }
        assert_shares([query["affiliate_fee"], query["merchant_fee"], query["sub_affiliate_fee"]])
        return self._request_wallet("control/custom-sub-affiliate.php", query)

    def create_mass_payout_wallet(self, callback_url: str, shares: Mapping[str, Amount]) -> CardWallet:
        """Split each payout across up to 19 wallets (POST /control/mass-payout.php). Shares must total 0.99."""
        fees = validate_shares(shares)
        data = self._api.post_json("control/mass-payout.php", {"callback": validate_callback(callback_url), "fees": fees})
        return _to_wallet(data, "control/mass-payout.php")

    def payment_url(
        self,
        wallet: Union[CardWallet, str],
        amount: Amount,
        email: str,
        currency: str,
        provider: Optional[str] = None,
        branding: Optional[Mapping[str, str]] = None,
    ) -> str:
        """Link that sends the customer to pay.

        The hosted multi-provider page (pay.php), or one provider directly (process-payment.php)
        when provider is set (see providers()).
        """
        address_in = wallet if isinstance(wallet, str) else getattr(wallet, "address_in", "")
        if not address_in or address_in.strip() == "":
            raise InvalidArgumentError("address_in is empty: create the wallet first.")
        customer = "" if email is None else str(email).strip()
        if customer == "" or "@" not in customer:
            raise InvalidArgumentError("A valid customer email address is required.")
        code = "" if currency is None else str(currency).strip().upper()
        if not re.match(r"^[A-Z]{3}$", code):
            raise InvalidArgumentError(f'Currency "{code}" must be a three-letter ISO code such as USD.')
        value = format_amount(amount)

        if provider:
            if branding:
                raise InvalidArgumentError("Branding options only apply to the hosted multi-provider page (no provider).")
            query = {"address": address_in, "amount": value, "provider": provider.strip(), "email": customer, "currency": code}
            return f"https://{require_checkout_host(self._checkout_host)}/process-payment.php{query_string(query, ['address'])}"
        host = require_checkout_host(self._checkout_host)
        # The hosted page builds its links on `domain`; without it a page served through your own
        # server (not the white-label worker) would point at the old shared checkout address.
        query = {"address": address_in, "amount": value, "email": customer, "currency": code, **validate_branding(branding)}
        query.setdefault("domain", host)
        return f"https://{host}/pay.php{query_string(query, ['address'])}"

    def providers(self) -> List[CardProvider]:
        """All card providers with their status, fees and minimum order (GET /control/provider-status/)."""
        # The trailing slash matters: without it the API answers with a redirect, which the SDK never follows.
        data = self._api.get("control/provider-status/")
        rows = data.get("providers")
        out: List[CardProvider] = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or "id" not in row:
                continue
            status = _text(row.get("status"))
            out.append(
                CardProvider(
                    id=_text(row["id"]),
                    name=_text(row.get("provider_name", row["id"])),
                    status=status,
                    active=status.lower() == "active",
                    minimum_currency=_text(row.get("minimum_currency")),
                    minimum_amount=_text(row.get("minimum_amount")),
                    fees=_text(row.get("fees")),
                )
            )
        return out

    def convert_to_usd(self, amount: Amount, from_currency: str) -> Conversion:
        """Convert an amount to USD (GET /control/convert.php). Some providers accept USD only."""
        source = "" if from_currency is None else str(from_currency).strip().upper()
        value = format_amount(amount)
        if source == "USD":
            return Conversion(value=value, exchange_rate="1")
        data = self._api.get("control/convert.php", {"from": source, "value": value})
        coin_value = data.get("value_coin")
        if not isinstance(coin_value, (str, int, float)) or isinstance(coin_value, bool):
            raise ApiError(f"PayGate.to could not convert {source} to USD.", 200, json.dumps(data))
        return Conversion(value=_text(coin_value), exchange_rate=_text(data.get("exchange_rate")))

    def payment_status(self, ipn_token: str) -> CardPaymentStatus:
        """Payment status for occasional checks (GET /control/payment-status.php).

        Rate limited: update orders from the signed callback, not from this.
        """
        token = "" if ipn_token is None else str(ipn_token).strip()
        if token == "":
            raise InvalidArgumentError("ipn_token is empty.")
        data = self._api.get("control/payment-status.php", {"ipn_token": token}, ["ipn_token"])
        status = _text(data.get("status"))
        return CardPaymentStatus(
            status=status,
            paid=status.lower() == "paid",
            value_coin=_text(data.get("value_coin")),
            txid_out=_text(data.get("txid_out")),
            coin=_text(data.get("coin")),
        )

    def _request_wallet(self, path: str, query: Dict[str, str]) -> CardWallet:
        return _to_wallet(self._api.get(path, query), path)


def _to_wallet(data: Dict[str, Any], path: str) -> CardWallet:
    address_in = data.get("address_in")
    if not isinstance(address_in, str) or address_in == "":
        raise ApiError(f"PayGate.to did not return an address_in for {path}. Check the payout wallet.", 200, json.dumps(data))
    return CardWallet(
        address_in=address_in,
        polygon_address_in=_text(data.get("polygon_address_in")),
        callback_url=_text(data.get("callback_url")),
        ipn_token=_text(data.get("ipn_token")),
        raw=data,
    )
