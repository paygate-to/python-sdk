"""Calls the live API. Opt in:

    PAYGATE_INTEGRATION=1 PAYGATE_API_DOMAIN=api-yourshop-….paygate.to pytest tests/integration

PAYGATE_TEST_EVM_WALLET (a wallet you own) also creates card, crypto and hosted wallets; nothing is
charged. With PAYGATE_CHECKOUT_DOMAIN (your checkout domain) the payment links are opened on it and
must be accepted.
"""

import asyncio
import os
import time
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlsplit

import pytest

from paygate_to import AsyncPayGate, PayGate

ENABLED = os.environ.get("PAYGATE_INTEGRATION") == "1" and bool(os.environ.get("PAYGATE_API_DOMAIN"))
WALLET = os.environ.get("PAYGATE_TEST_EVM_WALLET", "")
CHECKOUT = os.environ.get("PAYGATE_CHECKOUT_DOMAIN", "")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not ENABLED, reason="set PAYGATE_INTEGRATION=1 and PAYGATE_API_DOMAIN (your dedicated endpoint)"),
]
needs_wallet = pytest.mark.skipif(not WALLET, reason="set PAYGATE_TEST_EVM_WALLET")
needs_checkout = pytest.mark.skipif(not (WALLET and CHECKOUT), reason="set PAYGATE_TEST_EVM_WALLET and PAYGATE_CHECKOUT_DOMAIN")


@pytest.fixture(scope="module")
def paygate():
    return PayGate(os.environ["PAYGATE_API_DOMAIN"], CHECKOUT or "checkout.example8585859.com")


def callback():
    return f"https://example8585859.com/paygate-sdk-test?order=py{time.time_ns()}"


class _Stop(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(url):
    """(status, Location, body) without following redirects."""
    opener = urllib.request.build_opener(_Stop())
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 paygate-python-tests"})
    try:
        with opener.open(request, timeout=30) as response:
            return response.status, response.headers.get("Location", ""), response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.headers.get("Location", ""), error.read().decode("utf-8", "replace")


def rejected(location):
    """The checkout sends a link it cannot read to a bare site root (no path, no query)."""
    target = urlsplit(location)
    return target.path in ("", "/") and not target.query


def assert_card_link_accepted(url):
    """The checkout redirects a valid link to the provider (or to its provider page when that provider is
    not available right now); a link whose address it cannot read is sent to the site root."""
    status, location, _ = fetch(url)
    assert status in (301, 302, 303, 307), (status, location)
    target = urlsplit(location)
    assert not rejected(location), f"checkout rejected the link: {location}"
    if target.netloc == urlsplit(url).netloc:
        assert target.path.endswith("/pay.php")
        assert parse_qs(target.query)["address"] == parse_qs(urlsplit(url).query)["address"]


def test_coin_list(paygate):
    coins = paygate.crypto.coins()
    assert "btc" in coins
    assert coins["btc"].minimum.replace(".", "").isdigit()


def test_info_convert_and_fees(paygate):
    info = paygate.crypto.info("btc")
    assert info.coin == "Bitcoin"
    assert "USD" in info.prices
    assert float(paygate.crypto.convert("btc", "100", "USD").value) > 0
    fee = paygate.crypto.fees("btc").coin
    assert fee != "" and "e" not in fee.lower()


def test_card_conversion_and_providers(paygate):
    assert float(paygate.card.convert_to_usd("100", "EUR").value) > 0
    providers = paygate.card.providers()
    assert any(p.id == "stripe" for p in providers)


def test_async_client():
    client = AsyncPayGate(os.environ["PAYGATE_API_DOMAIN"])

    async def run():
        return await asyncio.gather(client.crypto.price("btc", "USD"), client.crypto.price("ltc", "EUR"))

    assert all(float(p) > 0 for p in asyncio.run(run()))


@needs_wallet
def test_wallet_creation(paygate):
    cb = callback()
    card = paygate.card.create_wallet(WALLET, cb)
    assert card.address_in and card.polygon_address_in.startswith("0x")
    assert paygate.card.payment_url(card, "10", "test@example8585859.com", "USD").startswith("https://")
    crypto = paygate.crypto.create_wallet("polygon_usdc", WALLET, cb)
    assert crypto.address_in.startswith("0x")
    qr = paygate.crypto.qr_code("polygon_usdc", crypto.address_in, "10")
    assert qr.png.startswith(b"\x89PNG")


@needs_checkout
def test_card_links_open_on_the_checkout(paygate):
    card = paygate.card.create_wallet(WALLET, callback())
    assert_card_link_accepted(paygate.card.payment_url(card, "25", "test@example8585859.com", "USD", provider="stripe"))
    status, _, page = fetch(paygate.card.payment_url(card, "25", "test@example8585859.com", "USD"))
    assert status == 200 and "process-payment.php" in page


@needs_checkout
def test_hosted_crypto_page_opens_on_the_checkout(paygate):
    hosted = paygate.crypto.create_hosted_wallet(
        {"evm": WALLET, "btc": "bc1qxy2kgdygjrsqtzq2n0yrf2493p83kkfjhx0wlh"}, "25", "USD", callback()
    )
    status, location, page = fetch(paygate.crypto.hosted_payment_url(hosted))
    assert status == 200, (status, location)
    assert "Crypto Payment" in page


@needs_checkout
def test_a_broken_link_is_rejected_by_the_checkout(paygate):
    """Guards the oracle itself: a double-encoded address must not pass."""
    card = paygate.card.create_wallet(WALLET, callback())
    broken = paygate.card.payment_url(card.address_in.replace("%", "%25"), "25", "test@example8585859.com", "USD", provider="stripe")
    status, location, _ = fetch(broken)
    assert status in (301, 302, 303, 307) and rejected(location)
