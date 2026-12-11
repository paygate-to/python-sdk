from urllib.parse import parse_qs, quote, urlsplit

import pytest

from paygate_to import ApiError, CardProvider, InvalidArgumentError

WALLET = "0x34653D12778FccF10eE978EfFb16450258d2aFc9"
CALLBACK = "https://shop.example/paygate/callback?order=1001&token=ab cd"
ADDRESS_IN = "iZUo%2B5jQ%2FhpVvBEc%3D%3D"
WALLET_RESPONSE = {
    "address_in": ADDRESS_IN,
    "polygon_address_in": "0x32e854bD1270670C832634CA87858fFd9F3e2c78",
    "callback_url": CALLBACK,
    "ipn_token": "ZEE2cW8z%3D",
}


def rawurlencode(value):
    return quote(value, safe="")


@pytest.fixture
def card(paygate):
    return paygate.card


def test_create_wallet_encodes_the_callback_once(card, http):
    http.respond(WALLET_RESPONSE)
    wallet = card.create_wallet(WALLET, CALLBACK)
    assert http.last_path == "/control/wallet.php"
    assert http.last_query == f"address={WALLET}&callback={rawurlencode(CALLBACK)}"
    assert wallet.address_in == ADDRESS_IN
    assert wallet.polygon_address_in == "0x32e854bD1270670C832634CA87858fFd9F3e2c78"
    assert wallet.ipn_token == "ZEE2cW8z%3D"
    assert wallet.raw["callback_url"] == CALLBACK


def test_callback_validation(card, http):
    with pytest.raises(InvalidArgumentError, match=r"\?order=1234"):
        card.create_wallet(WALLET, "https://shop.example/callback")
    for bad in ["/callback?order=1", "ftp://shop.example/cb?order=1", "https:///cb?order=1"]:
        with pytest.raises(InvalidArgumentError):
            card.create_wallet(WALLET, bad)
    with pytest.raises(InvalidArgumentError):
        card.create_wallet("0x12 34", CALLBACK)
    with pytest.raises(InvalidArgumentError, match="value_coin"):
        card.create_wallet(WALLET, "https://shop.example/cb?order=1&value_coin=5000")
    assert http.requests == []


def test_an_injected_address_is_encoded_not_passed_through(card):
    url = card.payment_url("abc%2Fdef&domain=evil.example", "10", "a@b.co", "USD")
    assert url.startswith("https://checkout.example8585859.com/pay.php?address=abc%252Fdef%26domain%3Devil.example&amount=10")


def test_missing_address_in_is_an_api_error(card, http):
    http.respond({"status": "success"})
    with pytest.raises(ApiError):
        card.create_wallet(WALLET, CALLBACK)


def test_affiliate_endpoints(card, http):
    http.respond(WALLET_RESPONSE).respond(WALLET_RESPONSE).respond(WALLET_RESPONSE)
    card.create_affiliate_wallet(WALLET, CALLBACK, "0xAffiliate")
    assert http.last_path == "/control/affiliate.php"
    assert http.last_query.endswith("&affiliate=0xAffiliate")

    card.create_affiliate_wallet(WALLET, CALLBACK, "0xAffiliate", affiliate_fee=0.04, merchant_fee="0.95")
    assert http.last_path == "/control/custom-affiliate.php"
    assert http.last_query.endswith("&affiliate=0xAffiliate&affiliate_fee=0.04&merchant_fee=0.95")

    card.create_sub_affiliate_wallet(WALLET, CALLBACK, "0xAff", "0xSub", affiliate_fee=0.02, sub_affiliate_fee=0.01, merchant_fee=0.96)
    assert http.last_path == "/control/custom-sub-affiliate.php"
    q = parse_qs(http.last_query)
    assert [q["affiliate_fee"][0], q["merchant_fee"][0], q["sub_affiliate_fee"][0], q["sub_affiliate"][0]] == ["0.02", "0.96", "0.01", "0xSub"]


def test_fee_shares_must_total_0_99_and_be_below_1(card):
    with pytest.raises(InvalidArgumentError, match=r"0\.99"):
        card.create_affiliate_wallet(WALLET, CALLBACK, "0xA", affiliate_fee=0.05, merchant_fee=0.95)
    with pytest.raises(InvalidArgumentError, match="0.01 for 1%"):
        card.create_affiliate_wallet(WALLET, CALLBACK, "0xA", affiliate_fee=5, merchant_fee=94)
    with pytest.raises(InvalidArgumentError, match="merchant_fee is required"):
        card.create_affiliate_wallet(WALLET, CALLBACK, "0xA", affiliate_fee=0.05)


def test_mass_payout_posts_json(card, http):
    http.respond(WALLET_RESPONSE)
    card.create_mass_payout_wallet(CALLBACK, {"0xA": 0.5, "0xB": "0.49"})
    assert http.last["method"] == "POST"
    assert http.last["url"] == "https://api-test8585859-0123456789abcdef01234567.paygate.to/control/mass-payout.php"
    assert http.last["headers"]["Content-Type"] == "application/json"
    assert http.last_json == {"callback": CALLBACK, "fees": {"0xA": 0.5, "0xB": 0.49}}


def test_mass_payout_is_limited_to_19_wallets(card):
    with pytest.raises(InvalidArgumentError):
        card.create_mass_payout_wallet(CALLBACK, {f"0x{i}": 0.0495 for i in range(20)})


def test_payment_url_keeps_address_in_encoded_once(card):
    assert card.payment_url(ADDRESS_IN, 49.9, "buyer+1@example8585859.com", "eur") == (
        f"https://checkout.example8585859.com/pay.php?address={ADDRESS_IN}&amount=49.9"
        "&email=buyer%2B1%40example8585859.com&currency=EUR&domain=checkout.example8585859.com"
    )

    class Wallet:
        address_in = "abc+/="

    assert "address=abc%2B%2F%3D&" in card.payment_url(Wallet(), "10", "a@b.co", "USD")


def test_payment_url_with_a_provider(card):
    assert card.payment_url(ADDRESS_IN, "100", "a@b.co", "USD", provider="stripe") == (
        f"https://checkout.example8585859.com/process-payment.php?address={ADDRESS_IN}&amount=100&provider=stripe&email=a%40b.co&currency=USD"
    )
    with pytest.raises(InvalidArgumentError):
        card.payment_url(ADDRESS_IN, "100", "a@b.co", "USD", provider="stripe", branding={"theme": "red"})


def test_payment_url_branding(card):
    url = card.payment_url(
        ADDRESS_IN, "100", "a@b.co", "USD",
        branding={"domain": "https://pay.myshop.com/", "logo": "https://myshop.com/logo.png", "background": "#ffffff", "theme": "red", "button": "#000"},
    )
    q = parse_qs(urlsplit(url).query)
    assert q["domain"] == ["pay.myshop.com"]
    assert q["logo"] == ["https://myshop.com/logo.png"]
    assert q["background"] == ["#ffffff"]
    with pytest.raises(InvalidArgumentError, match="Unknown branding option"):
        card.payment_url(ADDRESS_IN, "100", "a@b.co", "USD", branding={"colour": "red"})


@pytest.mark.parametrize(
    "amount,email,currency",
    [(0, "a@b.co", "USD"), ("-5", "a@b.co", "USD"), ("ten", "a@b.co", "USD"), (float("nan"), "a@b.co", "USD"), ("10", "", "USD"), ("10", "a@b.co", "dollars")],
)
def test_payment_url_rejects_bad_input(card, amount, email, currency):
    with pytest.raises(InvalidArgumentError):
        card.payment_url(ADDRESS_IN, amount, email, currency)


def test_providers(card, http):
    http.respond({"providers": [
        {"id": "stripe", "provider_name": "Stripe (US/EU)", "status": "active", "fees": "2% + Provider", "minimum_currency": "USD", "minimum_amount": 2},
        {"id": "banxa", "provider_name": "Banxa", "status": "unstable", "minimum_currency": "USD", "minimum_amount": 11},
        "junk",
    ]})
    providers = card.providers()
    assert http.last_path == "/control/provider-status/"
    assert providers[0] == CardProvider(id="stripe", name="Stripe (US/EU)", status="active", active=True, minimum_currency="USD", minimum_amount="2", fees="2% + Provider")
    assert len(providers) == 2 and providers[1].active is False and providers[1].fees == ""


def test_convert_to_usd(card, http):
    http.respond({"status": "success", "value_coin": "54.20", "exchange_rate": "0.92"})
    result = card.convert_to_usd("49.90", "eur")
    assert (result.value, result.exchange_rate) == ("54.20", "0.92")
    assert http.last_query == "from=EUR&value=49.90"
    assert card.convert_to_usd(10, "USD").value == "10"
    assert len(http.requests) == 1


def test_payment_status(card, http):
    http.respond({"status": "paid", "value_coin": "117.59", "txid_out": "0xe85e", "coin": "polygon_usdc"})
    status = card.payment_status("ZEE2cW8z%3D")
    assert status.paid is True and status.value_coin == "117.59"
    assert http.last_query == "ipn_token=ZEE2cW8z%3D"
    with pytest.raises(InvalidArgumentError):
        card.payment_status(" ")
