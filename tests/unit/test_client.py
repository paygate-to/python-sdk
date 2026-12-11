import asyncio
import re

import pytest

from paygate_to import ApiError, AsyncPayGate, CallbackVerifier, InvalidArgumentError, PayGate, PayGateError, TransportError

from ..conftest import API, FakeTransport


def test_api_domain_is_required_and_shared_paygate_hosts_are_refused():
    with pytest.raises(InvalidArgumentError, match="api_domain is required"):
        PayGate("")
    with pytest.raises(TypeError):
        PayGate()  # noqa
    for host in ["api.paygate.to", "https://api.paygate.sbs/", "checkout.paygate.to", "api-foo.paygate.to"]:
        with pytest.raises(InvalidArgumentError):
            PayGate(host)
    with pytest.raises(InvalidArgumentError, match="checkout_domain"):
        PayGate("api.example8585859.com", "checkout.paygate.sbs")


def test_own_api_domain_and_hosted_urls_need_a_checkout_domain():
    client = PayGate("api.example8585859.com", transport=FakeTransport())
    assert client.api_domain == "api.example8585859.com"
    assert client.checkout_domain == ""
    assert isinstance(client.callbacks, CallbackVerifier)
    with pytest.raises(InvalidArgumentError, match="checkout_domain is required"):
        client.card.payment_url("addr", 10, "buyer@example8585859.com", "USD")


def test_dedicated_domains_are_normalised():
    client = PayGate("https://API-MyShop-0123456789ABCDEF01234567.paygate.to/", "pay.example8585859.com")
    assert client.api_domain == "api-myshop-0123456789abcdef01234567.paygate.to"
    assert client.checkout_domain == "pay.example8585859.com"


def test_unknown_option_bad_host_and_bad_numbers_are_rejected():
    with pytest.raises(TypeError):
        PayGate(API, apiDomain="x")  # noqa
    for kwargs in [dict(api_domain="not a host"), dict(api_domain="evil.example@paygate.to"), dict(api_domain=API, retries=-1),
                   dict(api_domain=API, timeout=0), dict(api_domain=API, timeout=float("inf")), dict(api_domain=API, retries=True),
                   dict(api_domain=API, transport="nope")]:
        with pytest.raises(InvalidArgumentError):
            PayGate(**kwargs)


def test_requests_use_https_accept_json_and_send_the_user_agent(paygate, http):
    http.respond({"coin": "Bitcoin", "minimum": "0.0001", "prices": {"USD": "60000"}})
    paygate.crypto.info("btc")
    assert http.last["url"] == f"https://{API}/crypto/btc/info.php"
    assert http.last["method"] == "GET"
    assert http.last["headers"]["Accept"] == "application/json"
    assert re.match(r"^paygate-python/\d", http.last["headers"]["User-Agent"])
    assert http.last["timeout"] == 30.0


def test_get_is_retried_once_on_network_failure(paygate, http):
    http.fail().respond({"coin": "Bitcoin", "minimum": "1", "prices": {}})
    assert paygate.crypto.info("btc").coin == "Bitcoin"
    assert len(http.requests) == 2


def test_retries_can_be_disabled(http):
    http.fail(OSError("getaddrinfo ENOTFOUND"))
    with pytest.raises(TransportError, match="ENOTFOUND"):
        PayGate(API, transport=http, retries=0).crypto.info("btc")


def test_post_is_never_retried(paygate, http):
    http.fail()
    with pytest.raises(TransportError):
        paygate.crypto.create_hosted_wallet({"btc": "bc1qexample"}, 10, "USD", "https://shop.example/cb?order=1")
    assert len(http.requests) == 1


def test_timeouts(http):
    http.timeout()
    with pytest.raises(TransportError, match="timed out after 5 s"):
        PayGate(API, transport=http, timeout=5, retries=0).crypto.info("btc")


@pytest.mark.parametrize(
    "body,status",
    [('{"status":"error","message":"down"}', 500), ('{"status":"error","message":"invalid wallet"}', 200),
     ("<html>Bad gateway</html>", 200), ("", 302), ("[1,2]", 200)],
)
def test_error_responses(paygate, http, body, status):
    http.respond(body, status)
    with pytest.raises(ApiError) as caught:
        paygate.crypto.info("btc")
    assert caught.value.status_code == status
    assert caught.value.response_body == body


def test_api_error_messages_are_surfaced_query_strings_are_not(paygate, http):
    http.respond({"status": "error", "message": "Invalid payout wallet"})
    with pytest.raises(ApiError) as caught:
        paygate.card.create_wallet("0xabc", "https://shop.example/cb?order=1&token=secret")
    assert "Invalid payout wallet" in str(caught.value)
    assert "secret" not in str(caught.value) and "0xabc" not in str(caught.value)
    assert caught.value.url == f"https://{API}/control/wallet.php"


def test_network_error_messages_never_carry_the_query_string():
    def leaky(method, url, headers, body, timeout):
        raise OSError(f"request to {url} failed, reason: connect ECONNREFUSED")

    with pytest.raises(TransportError) as caught:
        PayGate(API, transport=leaky, retries=0).card.create_wallet("0xabc", "https://shop.example/cb?order=1&token=SECRETTOKEN")
    assert "SECRETTOKEN" not in str(caught.value) and "0xabc" not in str(caught.value) and "?" not in str(caught.value)


def test_callback_keys_can_be_set_on_the_client():
    client = PayGate(API, callback_keys={})
    assert client.callbacks.verify("https://x.example/cb", "a=1", "c2ln", "v1").reason == "unknown_key_id"


def test_errors_share_a_base_class():
    assert issubclass(ApiError, PayGateError)
    assert issubclass(InvalidArgumentError, PayGateError)
    assert issubclass(InvalidArgumentError, ValueError)
    assert issubclass(TransportError, PayGateError)


def test_async_client_runs_requests_off_the_loop(http):
    http.respond({"coin": "Bitcoin", "minimum": "0.0001", "prices": {"EUR": "51000"}})
    http.respond({"address_in": "abc%3D", "polygon_address_in": "0xIn", "callback_url": "https://s.example/cb?o=1", "ipn_token": "t"})
    client = AsyncPayGate(API, "checkout.example8585859.com", transport=http)

    async def run():
        price = await client.crypto.price("btc", "eur")
        wallet = await client.card.create_wallet("0xMine", "https://s.example/cb?o=1")
        return price, wallet, client.card.payment_url(wallet, 5, "a@b.co", "EUR")

    price, wallet, url = asyncio.run(run())
    assert price == "51000"
    assert wallet.address_in == "abc%3D"
    assert url.startswith("https://checkout.example8585859.com/pay.php?address=abc%3D&amount=5&")
