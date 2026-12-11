from urllib.parse import parse_qs, quote

import pytest

from paygate_to import ApiError, InvalidArgumentError, TransportError, coin_id, coin_path

CALLBACK = "https://shop.example/cb?order=77"


@pytest.fixture
def crypto(paygate):
    return paygate.crypto


def test_coin_identifiers():
    assert coin_id("erc20/usdc") == "erc20_usdc"
    assert coin_path("erc20_usdc") == "erc20/usdc"
    assert coin_path("ERC20/USDC") == "erc20/usdc"
    assert coin_path("btc") == "btc"
    assert coin_path("arbitrum_usdc.e") == "arbitrum/usdc.e"


def test_coins_flattens_chain_groups(crypto, http):
    http.respond('{"btc":{"coin":"Bitcoin","logo":"https://x/btc.png","ticker":"btc","minimum_transaction_coin":1e-05},'
                 '"erc20":{"usdc":{"coin":"USD Coin","logo":"https://x/usdc.png","ticker":"usdc","minimum_transaction_coin":"10"},'
                 '"usdt":{"coin":"Tether","logo":"https://x/usdt.png","ticker":"usdt","minimum_transaction_coin":10}}}')
    coins = crypto.coins()
    assert list(coins) == ["btc", "erc20_usdc", "erc20_usdt"]
    assert coins["btc"].minimum == "0.00001"
    assert coins["erc20_usdc"].path == "erc20/usdc"
    assert coins["erc20_usdc"].chain == "erc20"
    assert coins["erc20_usdc"].label == "USD Coin (ERC20)"
    assert http.last_path == "/crypto/info.php"
    http.respond({})
    crypto.coins(affiliate=True)
    assert http.last_path == "/crypto/aff-info.php"


def test_info_keeps_numbers_as_plain_strings(crypto, http):
    http.respond('{"coin":"Bitcoin","minimum":0.00010640000000000001,"prices":{"USD":"60000.00","eur":51756.5}}')
    info = crypto.info("btc")
    assert info.coin == "Bitcoin"
    assert info.minimum.startswith("0.0001064")
    assert info.prices == {"USD": "60000.00", "EUR": "51756.5"}


def test_price(crypto, http):
    http.respond({"coin": "Bitcoin", "minimum": "0.0001", "prices": {"USD": "60000.00"}})
    assert crypto.price("btc", "usd") == "60000.00"
    http.respond({"coin": "Bitcoin", "minimum": "0.0001", "prices": {"USD": "60000.00"}})
    with pytest.raises(ApiError):
        crypto.price("btc", "JPY")


def test_fees_and_convert(crypto, http):
    http.respond({"status": "success", "estimated_cost": 2.5e-6, "estimated_cost_currency": {"USD": "0.15"}})
    fees = crypto.fees("btc")
    assert (fees.coin, fees.fiat) == ("0.0000025", {"USD": "0.15"})
    assert http.last_path == "/crypto/btc/fees.php"
    http.respond({"status": "success", "value_coin": "0.00083", "exchange_rate": "0.0000166"})
    result = crypto.convert("btc", "49.80", "USD")
    assert (result.value, result.exchange_rate) == ("0.00083", "0.0000166")
    assert http.last_query == "from=usd&value=49.80"


def test_create_wallet_with_options(crypto, http):
    http.respond({"address_in": "0xIn", "callback_url": CALLBACK, "ipn_token": "aXBu"})
    wallet = crypto.create_wallet("erc20/usdc", "0xMine", CALLBACK, pending=True, confirmations=3)
    assert http.last_path == "/crypto/erc20/usdc/wallet.php"
    assert http.last_query == f"address=0xMine&callback={quote(CALLBACK, safe='')}&pending=1&confirmations=3"
    assert (wallet.coin, wallet.address_in, wallet.ipn_token) == ("erc20_usdc", "0xIn", "aXBu")


def test_wallet_option_and_coin_validation(crypto, http):
    with pytest.raises(TypeError):
        crypto.create_wallet("btc", "bc1q", CALLBACK, confirm=2)
    with pytest.raises(InvalidArgumentError):
        crypto.create_wallet("btc", "bc1q", CALLBACK, confirmations=0)
    for bad in ["../control", "erc20/..", "btc?x=1", "a/b/c", " "]:
        with pytest.raises(InvalidArgumentError):
            crypto.create_wallet(bad, "bc1q", CALLBACK)
    assert http.requests == []


def test_affiliate_wallets(crypto, http):
    http.respond({"address_in": "a"}).respond({"address_in": "b"})
    crypto.create_affiliate_wallet("trc20_usdt", "TMine", CALLBACK, "TAff")
    assert http.last_path == "/crypto/trc20/usdt/affiliate.php"
    crypto.create_affiliate_wallet("trc20_usdt", "TMine", CALLBACK, "TAff", affiliate_fee="0.01", merchant_fee="0.98")
    assert http.last_path == "/crypto/trc20/usdt/custom-affiliate.php"
    assert "&affiliate_fee=0.01&merchant_fee=0.98" in http.last_query


def test_mass_payout(crypto, http):
    http.respond({"address_in": "bc1qin"})
    crypto.create_mass_payout_wallet("btc", CALLBACK, {"bc1qa": 0.33, "bc1qb": 0.33, "bc1qc": 0.33}, pending=True)
    assert http.last["method"] == "POST"
    assert http.last["url"] == "https://api-test8585859-0123456789abcdef01234567.paygate.to/crypto/btc/mass-payout.php?pending=1"
    assert http.last_json["fees"] == {"bc1qa": 0.33, "bc1qb": 0.33, "bc1qc": 0.33}

    http.respond({"estimated_cost": "0.0001", "estimated_cost_currency": {"USD": 6}})
    fees = crypto.mass_payout_fees("btc", 3)
    assert (fees.coin, fees.fiat) == ("0.0001", {"USD": "6"})
    assert http.last_query == "wallet_count=3"
    with pytest.raises(InvalidArgumentError):
        crypto.mass_payout_fees("btc", 20)


def test_qr_code(crypto, http):
    http.respond({"qr_code": "iVBORw0KGgo=", "payment_uri": "bitcoin:bc1qin?amount=0.001"})
    qr = crypto.qr_code("btc", "bc1qin", "0.001")
    assert qr.data_uri == "data:image/png;base64,iVBORw0KGgo="
    assert qr.payment_uri == "bitcoin:bc1qin?amount=0.001"
    assert qr.png == b"\x89PNG\r\n\x1a\n"
    assert http.last_query == "address=bc1qin&amount=0.001"


def test_hosted_wallet_and_page_link(crypto, http):
    http.respond({"payment_token": "tok%2B%3D", "callback_url": CALLBACK, "ipn_token": "aXBu"})
    hosted = crypto.create_hosted_wallet({"BTC": "bc1qmine", "evm": "0xMine", "solana": ""}, "25.50", "eur", CALLBACK)
    assert http.last["url"] == "https://api-test8585859-0123456789abcdef01234567.paygate.to/crypto/multi-hosted-wallet.php"
    assert http.last_json == {"btc": "bc1qmine", "evm": "0xMine", "fiat_amount": 25.5, "fiat_currency": "EUR", "callback": CALLBACK}
    assert hosted.payment_token == "tok%2B%3D"
    assert crypto.hosted_payment_url(hosted, add_fees=True, branding={"theme": "dark", "domain": "pay.myshop.com"}) == (
        "https://checkout.example8585859.com/crypto/hosted.php?payment_token=tok%2B%3D&add_fees=1&theme=dark&domain=pay.myshop.com"
    )
    assert crypto.hosted_payment_url("tok%2B%3D") == (
        "https://checkout.example8585859.com/crypto/hosted.php?payment_token=tok%2B%3D&add_fees=0&domain=checkout.example8585859.com"
    )


def test_hosted_fiat_amount_is_a_json_number(crypto, http):
    http.respond({"payment_token": "tok"})
    crypto.create_hosted_wallet({"btc": "bc1q"}, 10, "USD", CALLBACK)
    assert b'"fiat_amount":10,' in http.last["body"]


def test_xrp_wallets_keep_the_destination_tag(crypto, http):
    http.respond({"address_in": "rHCXoW2kAvMMMZoWtsNzgFQthPVighxiQr", "callback_url": CALLBACK, "ipn_token": "aXBu"})
    wallet = crypto.create_wallet("xrp", "rf1BiGeXwwQoi8Z2ueFYTEXSwuJYfV2Jpn?dt=777", CALLBACK)
    assert http.last_path == "/crypto/xrp/wallet.php"
    assert http.last_query == "address=rf1BiGeXwwQoi8Z2ueFYTEXSwuJYfV2Jpn%3Fdt%3D777&callback=" + quote(CALLBACK, safe="")
    assert wallet.address_in == "rHCXoW2kAvMMMZoWtsNzgFQthPVighxiQr"


def test_hosted_wallet_validation(crypto):
    with pytest.raises(InvalidArgumentError, match='Unknown network "eth"'):
        crypto.create_hosted_wallet({"eth": "0x1"}, 10, "USD", CALLBACK)
    with pytest.raises(InvalidArgumentError, match="at least one network"):
        crypto.create_hosted_wallet({"btc": " "}, 10, "USD", CALLBACK)


def test_payment_status_encodes_the_ticker(crypto, http):
    http.respond({"status": "unpaid"})
    assert crypto.payment_status("aXBu%3D", "bep20_usdt").paid is False
    assert http.last_query == "ipn_token=aXBu%3D&ticker=bep20%2Fusdt"


def test_a_fees_answer_other_than_success_is_an_error(crypto, http):
    http.respond({"status": "failed"})
    with pytest.raises(ApiError):
        crypto.fees("btc")


def test_swap_creation_is_never_retried(crypto, http):
    http.fail()
    with pytest.raises(TransportError):
        crypto.create_swap("btc", "trc20_usdt", "TReceive", "0.01", CALLBACK)
    assert len(http.requests) == 1


def test_swaps(crypto, http):
    http.respond({"status": "success", "data": {"id": "x1"}})
    crypto.create_swap("btc", "trc20_usdt", "TReceive", "0.01", CALLBACK, affiliate_wallet="TAff", affiliate_fee=0.05)
    assert http.last_path == "/crypto/btc/aff-swap.php"
    q = parse_qs(http.last_query)
    assert q["ticker_to"] == ["trc20/usdt"] and q["affiliate_fee"] == ["0.05"]
    http.respond({"tickers": ["btc", "trc20/usdt"]})
    assert crypto.swap_coins() == ["btc", "trc20/usdt"]
    http.respond({"status": "success"})
    crypto.swap_status("ex 1")
    assert http.last_query == "exchange_id=ex%201"
