"""Crypto payments: Bitcoin, Solana, Monero, Zcash, ETH, USDT, USDC and more, forwarded instantly to your own wallets."""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Union

from .card import Conversion
from .errors import ApiError, InvalidArgumentError
from .http import Requester
from .support import (
    Amount,
    assert_shares,
    format_amount,
    json_number,
    plain_number,
    query_string,
    require_checkout_host,
    string_map,
    text_of,
    validate_branding,
    validate_callback,
    validate_share,
    validate_shares,
    validate_wallet,
)

#: Networks accepted by create_hosted_wallet(). "evm" covers ERC20, BEP20, Polygon, Arbitrum, Base,
#: Optimism, Avalanche-C... "xrp" is the XRP Ledger: "r…", "r…?dt=TAG" with a destination tag, or an X-address.
HOSTED_NETWORKS = ("evm", "btc", "bitcoincash", "ltc", "doge", "solana", "trc20", "xmr", "zec", "ton", "xrp")


@dataclass(frozen=True)
class Coin:
    """A supported coin from coins()."""

    #: "btc", "erc20_usdc"...
    id: str
    #: "btc", "erc20/usdc": the form used in API paths.
    path: str
    ticker: str
    #: Chain group ("erc20"), empty for native coins.
    chain: str
    name: str
    #: "USD Coin (ERC20)".
    label: str
    logo: str
    #: Minimum amount, plain decimal string.
    minimum: str


@dataclass(frozen=True)
class CoinInfo:
    coin: str
    minimum: str
    #: Currency => price of one unit, plain decimal strings.
    prices: Dict[str, str]


@dataclass(frozen=True)
class NetworkFee:
    #: Estimated cost in the network's coin.
    coin: str
    #: Currency => estimated cost.
    fiat: Dict[str, str]


@dataclass(frozen=True)
class CryptoWallet:
    """The receiving address created for one order."""

    coin: str
    address_in: str
    callback_url: str
    ipn_token: str
    raw: Dict[str, Any] = field(repr=False, compare=False)


@dataclass(frozen=True)
class HostedWallet:
    """The hosted multi-coin page prepared for one order."""

    #: Already URL-encoded by PayGate.to.
    payment_token: str
    callback_url: str
    ipn_token: str
    raw: Dict[str, Any] = field(repr=False, compare=False)


@dataclass(frozen=True)
class QrCode:
    #: The PNG image, base64 encoded.
    png_base64: str
    #: "data:image/png;base64,..." for an <img> tag.
    data_uri: str
    #: "bitcoin:bc1q...?amount=0.001" for wallet apps.
    payment_uri: str

    @property
    def png(self) -> bytes:
        """The PNG image as bytes (to send as a photo or file)."""
        return base64.b64decode(self.png_base64)


@dataclass(frozen=True)
class CryptoPaymentStatus:
    status: str
    paid: bool
    value_coin: str
    txid_in: str
    txid_out: str
    coin: str


def coin_id(coin: str) -> str:
    """ "erc20/usdc" or "erc20_usdc" -> "erc20_usdc"."""
    return ("" if coin is None else str(coin)).strip().strip("/").lower().replace("/", "_")


def coin_path(coin: str) -> str:
    """ "erc20_usdc" or "erc20/usdc" -> "erc20/usdc". Only the first underscore separates chain and ticker."""
    value = ("" if coin is None else str(coin)).strip().strip("/").lower()
    if "/" in value:
        return value
    chain, sep, ticker = value.partition("_")
    return f"{chain}/{ticker}" if sep else value


def _checked_path(coin: str) -> str:
    path = coin_path(coin)
    if not re.match(r"^[a-z0-9][a-z0-9.-]*(/[a-z0-9][a-z0-9._-]*)?$", path):
        raise InvalidArgumentError(f'"{coin}" is not a coin identifier such as btc or erc20_usdc.')
    return path


class CryptoApi:
    """Crypto payments, forwarded instantly to your own wallets.

    In your app: create_wallet() for the chosen coin, convert() the order total, show the address
    with qr_code(). Hosted page: create_hosted_wallet(), then send the customer to hosted_payment_url().
    """

    def __init__(self, api: Requester, checkout_host: str) -> None:
        self._api = api
        self._checkout_host = checkout_host

    def coins(self, affiliate: bool = False) -> Dict[str, Coin]:
        """Every supported coin with its logo and minimum (GET /crypto/info.php, or aff-info.php). Keyed by coin id."""
        data = self._api.get("crypto/aff-info.php" if affiliate else "crypto/info.php")
        coins: Dict[str, Coin] = {}
        for key, entry in data.items():
            if not isinstance(entry, dict):
                continue
            if "ticker" in entry:
                coin = _coin_from(str(entry["ticker"]), "", entry)
                coins[coin.id] = coin
                continue
            for child in entry.values():
                if isinstance(child, dict) and "ticker" in child:
                    coin = _coin_from(str(child["ticker"]), key, child)
                    coins[coin.id] = coin
        return coins

    def info(self, coin: str, affiliate: bool = False) -> CoinInfo:
        """Name, minimum and fiat prices of one coin (GET /crypto/{coin}/info.php, or aff-info.php)."""
        data = self._api.get(f"crypto/{_checked_path(coin)}/{'aff-info.php' if affiliate else 'info.php'}")
        return CoinInfo(coin=text_of(data.get("coin")), minimum=plain_number(data.get("minimum")), prices=string_map(data.get("prices")))

    def price(self, coin: str, fiat_currency: str) -> str:
        """Price of one unit of the coin in a fiat currency."""
        prices = self.info(coin).prices
        currency = ("" if fiat_currency is None else str(fiat_currency)).strip().upper()
        if currency not in prices:
            raise ApiError(f"No {currency} price for {coin_id(coin)}.")
        return prices[currency]

    def fees(self, coin: str, affiliate: bool = False) -> NetworkFee:
        """Estimated blockchain fee to forward a payment, in the network's coin and in fiat (fees.php, aff-fees.php)."""
        data = _success(self._api.get(f"crypto/{_checked_path(coin)}/{'aff-fees.php' if affiliate else 'fees.php'}"), "fees")
        return NetworkFee(coin=plain_number(data.get("estimated_cost")), fiat=string_map(data.get("estimated_cost_currency")))

    def convert(self, coin: str, amount: Amount, fiat_currency: str) -> Conversion:
        """Convert a fiat amount to the coin, to show the customer what to send (GET /crypto/{coin}/convert.php)."""
        data = self._api.get(
            f"crypto/{_checked_path(coin)}/convert.php",
            {"from": ("" if fiat_currency is None else str(fiat_currency)).strip().lower(), "value": format_amount(amount)},
        )
        value = data.get("value_coin")
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            raise ApiError(f"PayGate.to could not convert {str(fiat_currency).upper()} to {coin_id(coin)}.", 200, json.dumps(data))
        return Conversion(value=plain_number(value), exchange_rate=plain_number(data.get("exchange_rate")))

    def create_wallet(
        self, coin: str, payout_wallet: str, callback_url: str, pending: bool = False, confirmations: Optional[int] = None
    ) -> CryptoWallet:
        """Create the receiving address for one order (GET /crypto/{coin}/wallet.php).

        pending: also send a callback (pending=1) when the transaction is first seen.
        confirmations: confirmations required before the confirmed callback.
        """
        query = {
            "address": validate_wallet(payout_wallet, "Payout wallet"),
            "callback": validate_callback(callback_url),
            **_wallet_options(pending, confirmations),
        }
        return self._request_wallet(coin, "wallet.php", query)

    def create_affiliate_wallet(
        self,
        coin: str,
        payout_wallet: str,
        callback_url: str,
        affiliate_wallet: str,
        affiliate_fee: Optional[Amount] = None,
        merchant_fee: Optional[Amount] = None,
        pending: bool = False,
        confirmations: Optional[int] = None,
    ) -> CryptoWallet:
        """White-label: split each payment with an affiliate wallet.

        Without fees the affiliate earns the default commission (affiliate.php). With fees,
        affiliate_fee + merchant_fee must equal 0.99 (custom-affiliate.php).
        """
        query = {
            "address": validate_wallet(payout_wallet, "Payout wallet"),
            "callback": validate_callback(callback_url),
            "affiliate": validate_wallet(affiliate_wallet, "Affiliate wallet"),
        }
        if affiliate_fee is None and merchant_fee is None:
            return self._request_wallet(coin, "affiliate.php", {**query, **_wallet_options(pending, confirmations)})
        query["affiliate_fee"] = validate_share(affiliate_fee, "affiliate_fee")
        query["merchant_fee"] = validate_share(merchant_fee, "merchant_fee")
        assert_shares([query["affiliate_fee"], query["merchant_fee"]])
        return self._request_wallet(coin, "custom-affiliate.php", {**query, **_wallet_options(pending, confirmations)})

    def create_mass_payout_wallet(
        self, coin: str, callback_url: str, shares: Mapping[str, Amount], pending: bool = False, confirmations: Optional[int] = None
    ) -> CryptoWallet:
        """Split each payment across up to 19 wallets (POST /crypto/{coin}/mass-payout.php). Shares must total 0.99."""
        path = f"crypto/{_checked_path(coin)}/mass-payout.php"
        payload = {"callback": validate_callback(callback_url), "fees": validate_shares(shares)}
        data = self._api.post_json(path, payload, _wallet_options(pending, confirmations))
        return _to_wallet(coin, data, path)

    def mass_payout_fees(self, coin: str, wallet_count: int) -> NetworkFee:
        """Blockchain fee for a mass payout to wallet_count wallets."""
        if isinstance(wallet_count, bool) or not isinstance(wallet_count, int) or not 1 <= wallet_count <= 19:
            raise InvalidArgumentError("wallet_count must be between 1 and 19.")
        data = _success(self._api.get(f"crypto/{_checked_path(coin)}/mass-payout-fees.php", {"wallet_count": wallet_count}), "mass payout fees")
        return NetworkFee(coin=plain_number(data.get("estimated_cost")), fiat=string_map(data.get("estimated_cost_currency")))

    def qr_code(self, coin: str, address: str, amount: Optional[Amount] = None) -> QrCode:
        """QR code for a receiving address (GET /crypto/{coin}/qrcode.php)."""
        query = {"address": validate_wallet(address, "Address")}
        if amount is not None and amount != "":
            query["amount"] = format_amount(amount)
        data = self._api.get(f"crypto/{_checked_path(coin)}/qrcode.php", query)
        png = data.get("qr_code")
        if not isinstance(png, str) or png == "":
            raise ApiError("PayGate.to did not return a QR code.", 200, json.dumps(data))
        return QrCode(png_base64=png, data_uri="data:image/png;base64," + png, payment_uri=text_of(data.get("payment_uri", address)))

    def create_hosted_wallet(self, wallets: Mapping[str, str], fiat_amount: Amount, fiat_currency: str, callback_url: str) -> HostedWallet:
        """Prepare the hosted multi-coin page for one order (POST /crypto/multi-hosted-wallet.php).

        wallets: network => your wallet (see HOSTED_NETWORKS). Networks left out are not offered.
        """
        payload: Dict[str, Any] = {}
        for raw_network, address in (wallets or {}).items():
            network = str(raw_network).strip().lower()
            if network not in HOSTED_NETWORKS:
                raise InvalidArgumentError(f'Unknown network "{network}". Use: {", ".join(HOSTED_NETWORKS)}.')
            if address is None or str(address).strip() == "":
                continue
            payload[network] = validate_wallet(address, f"{network} wallet")
        if not payload:
            raise InvalidArgumentError("Give at least one network wallet.")
        payload["fiat_amount"] = json_number(format_amount(fiat_amount, "Fiat amount"))
        payload["fiat_currency"] = ("" if fiat_currency is None else str(fiat_currency)).strip().upper()
        payload["callback"] = validate_callback(callback_url)

        data = self._api.post_json("crypto/multi-hosted-wallet.php", payload)
        token = data.get("payment_token")
        if not isinstance(token, str) or token == "":
            raise ApiError("PayGate.to did not return a payment_token. Check the wallets.", 200, json.dumps(data))
        return HostedWallet(payment_token=token, callback_url=text_of(data.get("callback_url")), ipn_token=text_of(data.get("ipn_token")), raw=data)

    def hosted_payment_url(
        self, wallet: Union[HostedWallet, str], add_fees: bool = False, branding: Optional[Mapping[str, str]] = None
    ) -> str:
        """Link to the hosted multi-coin page. add_fees: the customer also pays the estimated network fee."""
        token = wallet if isinstance(wallet, str) else getattr(wallet, "payment_token", "")
        if not token or token.strip() == "":
            raise InvalidArgumentError("payment_token is empty: create the hosted wallet first.")
        host = require_checkout_host(self._checkout_host)
        # The hosted page loads its data through `domain` (see CardApi.payment_url).
        query = {"payment_token": token, "add_fees": "1" if add_fees else "0", **validate_branding(branding)}
        query.setdefault("domain", host)
        return f"https://{host}/crypto/hosted.php{query_string(query, ['payment_token'])}"

    def payment_status(self, ipn_token: str, coin: str) -> CryptoPaymentStatus:
        """Payment status for occasional checks (GET /crypto/payment-status.php).

        Rate limited: update orders from the signed callback, not from this.
        """
        token = "" if ipn_token is None else str(ipn_token).strip()
        if token == "":
            raise InvalidArgumentError("ipn_token is empty.")
        data = self._api.get("crypto/payment-status.php", {"ipn_token": token, "ticker": _checked_path(coin)}, ["ipn_token"])
        status = text_of(data.get("status"))
        return CryptoPaymentStatus(
            status=status,
            paid=status.lower() == "paid",
            value_coin=plain_number(data.get("value_coin")),
            txid_in=text_of(data.get("txid_in")),
            txid_out=text_of(data.get("txid_out")),
            coin=text_of(data.get("coin")),
        )

    def swap_coins(self) -> List[str]:
        """Coins that can be swapped (GET /crypto/swap-info.php), as paths such as "trc20/usdt"."""
        tickers = self._api.get("crypto/swap-info.php").get("tickers")
        return [str(t) for t in tickers] if isinstance(tickers, list) else []

    def create_swap(
        self,
        from_coin: str,
        to_coin: str,
        to_wallet: str,
        amount: Amount,
        callback_url: str,
        affiliate_wallet: Optional[str] = None,
        affiliate_fee: Optional[Amount] = None,
    ) -> Dict[str, Any]:
        """Create a swap: the customer sends `amount` of from_coin and to_wallet receives to_coin.

        GET /crypto/{from}/swap.php, or aff-swap.php with an affiliate. Returns the API response.
        """
        query = {
            "address": validate_wallet(to_wallet, "Receiving wallet"),
            "callback": validate_callback(callback_url),
            "amount": format_amount(amount),
            "ticker_to": _checked_path(to_coin),
        }
        endpoint = "swap.php"
        if affiliate_wallet is not None or affiliate_fee is not None:
            query["affiliate_fee"] = validate_share(affiliate_fee, "affiliate fee")
            query["affiliate"] = validate_wallet(affiliate_wallet, "Affiliate wallet")
            endpoint = "aff-swap.php"
        # Not retried: every call creates a new exchange.
        return self._api.get(f"crypto/{_checked_path(from_coin)}/{endpoint}", query, (), retry=False)

    def swap_status(self, exchange_id: str) -> Dict[str, Any]:
        """Status of a swap (GET /crypto/control/swap-status.php). For occasional checks."""
        value = "" if exchange_id is None else str(exchange_id).strip()
        if value == "":
            raise InvalidArgumentError("exchange_id is empty.")
        return self._api.get("crypto/control/swap-status.php", {"exchange_id": value})

    def _request_wallet(self, coin: str, endpoint: str, query: Dict[str, str]) -> CryptoWallet:
        path = f"crypto/{_checked_path(coin)}/{endpoint}"
        return _to_wallet(coin, self._api.get(path, query), path)


def _to_wallet(coin: str, data: Dict[str, Any], path: str) -> CryptoWallet:
    address_in = data.get("address_in")
    if not isinstance(address_in, str) or address_in == "":
        raise ApiError(
            f"PayGate.to did not return an address_in for {path}. Check the payout wallet matches the coin.", 200, json.dumps(data)
        )
    return CryptoWallet(
        coin=coin_id(coin), address_in=address_in, callback_url=text_of(data.get("callback_url")), ipn_token=text_of(data.get("ipn_token")), raw=data
    )


def _success(data: Dict[str, Any], what: str) -> Dict[str, Any]:
    """Endpoints documented with "status": "success": any other status is a failure."""
    status = data["status"].lower() if isinstance(data.get("status"), str) else "success"
    if status != "success" or "estimated_cost" not in data:
        raise ApiError(f"PayGate.to could not estimate the {what}.", 200, json.dumps(data))
    return data


def _wallet_options(pending: bool, confirmations: Optional[int]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if pending:
        out["pending"] = "1"
    if confirmations is not None:
        try:
            count = int(confirmations)
        except (TypeError, ValueError):
            count = 0
        if isinstance(confirmations, bool) or count < 1:
            raise InvalidArgumentError("confirmations must be at least 1.")
        out["confirmations"] = str(count)
    return out


def _coin_from(ticker: str, chain: str, entry: Mapping[str, Any]) -> Coin:
    t = ticker.lower()
    c = chain.lower()
    ident = t if c == "" else f"{c}_{t}"
    name = text_of(entry.get("coin", t.upper()))
    minimum = entry.get("minimum_transaction_coin", entry.get("minimum"))
    return Coin(
        id=ident,
        path=coin_path(ident),
        ticker=t,
        chain=c,
        name=name,
        label=name if c == "" else f"{name} ({c.upper()})",
        logo=text_of(entry.get("logo")),
        minimum="" if minimum is None or minimum == "" else plain_number(minimum),
    )
