import base64
import hashlib
import threading
from types import SimpleNamespace
from urllib.parse import quote, urlencode, urlsplit

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa

from paygate_to import (
    PAYGATE_CALLBACK_PUBLIC_KEY_V1,
    CallbackData,
    CallbackToken,
    CallbackVerifier,
    InvalidArgumentError,
    callback_base,
    decode_xrp_x_address,
    raw_query_from,
    xrp_payout_form,
)

REGISTERED = "https://www.example8585859.com/orders.php?number=827746841326"
QUERY = (
    "number=827746841326&value_coin=105.6&coin=polygon_usdc"
    "&txid_in=0xa22a82b4aefbc55f6382e1b5c0b4f0e3c034a654df3bcac431f7fed1942e22bc"
    "&txid_out=0x94c2c3e84c2021e6bf377aebf8abf03b49570611bb0c336e357d7f4516f56244"
    "&address_in=0x32e854bD1270670C832634CA87858fFd9F3e2c78&value_forwarded_coin=104.016"
    "&address_out=%7B%220x34653D12778FccF10eE978EfFb16450258d2aFc9%22%3A%220.0500%22%2C%220x042beb6Ab05814c3A54C4124e368a30c4f7c93FB%22%3A%220.9250%22%7D"
)

PRIVATE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = PRIVATE.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def sign_with(data, key=PRIVATE):
    return base64.b64encode(key.sign(data.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())).decode()


SIG = sign_with("https://www.example8585859.com/orders.php?" + QUERY)


def verifier():
    return CallbackVerifier({"v1": PEM})


def test_valid_signature():
    result = verifier().verify(REGISTERED, QUERY, SIG, "v1")
    assert (result.valid, result.reason, result.key_id) == (True, "", "v1")
    assert bool(result) is True
    assert verifier().verify(REGISTERED, QUERY, SIG).valid, "no key id means v1"
    assert verifier().verify(REGISTERED, "?" + QUERY, SIG).valid, "leading ? is ignored"
    assert verifier().verify(REGISTERED, QUERY.encode(), SIG).valid, "bytes are accepted"


@pytest.mark.parametrize("bits,exponent", [(1024, 65537), (3072, 65537), (4096, 3)])
def test_other_key_sizes_and_exponents(bits, exponent):
    key = rsa.generate_private_key(public_exponent=exponent, key_size=bits)
    pem = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    v = CallbackVerifier({"k": pem})
    assert v.verify("https://s.example/cb", "a=1", sign_with("https://s.example/cb?a=1", key), "k").valid
    assert not v.verify("https://s.example/cb", "a=2", sign_with("https://s.example/cb?a=1", key), "k").valid


def test_altered_amount_host_or_path_is_rejected():
    forged = QUERY.replace("value_coin=105.6", "value_coin=1056")
    assert verifier().verify(REGISTERED, forged, SIG).reason == "signature_mismatch"
    assert verifier().verify("https://evil.example/orders.php", QUERY, SIG).reason == "signature_mismatch"
    assert verifier().verify("https://www.example8585859.com/other.php", QUERY, SIG).reason == "signature_mismatch"


def test_the_raw_query_is_used_never_a_rebuilt_one():
    query = "order=A%20B&note=%7bx%7d&value_coin=1"
    sig = sign_with("https://shop.example/cb?" + query)
    assert verifier().verify("https://shop.example/cb?order=A%20B", query, sig).valid
    rebuilt = urlencode({"order": "A B", "note": "{x}", "value_coin": "1"})
    assert not verifier().verify("https://shop.example/cb", rebuilt, sig).valid


def test_signature_from_another_key_is_rejected():
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    sig = sign_with("https://www.example8585859.com/orders.php?" + QUERY, other)
    assert verifier().verify(REGISTERED, QUERY, sig).reason == "signature_mismatch"


def test_tampered_signature_bytes_are_rejected():
    raw = bytearray(base64.b64decode(SIG))
    for index in (0, len(raw) // 2, len(raw) - 1):
        bad = bytearray(raw)
        bad[index] ^= 1
        assert verifier().verify(REGISTERED, QUERY, base64.b64encode(bytes(bad)).decode()).reason == "signature_mismatch"
    assert verifier().verify(REGISTERED, QUERY, base64.b64encode(bytes(raw[1:])).decode()).reason == "signature_mismatch"
    assert verifier().verify(REGISTERED, QUERY, base64.b64encode(b"\x00" + bytes(raw)).decode()).reason == "signature_mismatch"
    n = PRIVATE.public_key().public_numbers().n
    assert verifier().verify(REGISTERED, QUERY, base64.b64encode(n.to_bytes(256, "big")).decode()).reason == "signature_mismatch"


@pytest.mark.parametrize(
    "sig,key_id,registered,reason",
    [
        (None, "v1", REGISTERED, "signature_absent"),
        ("  ", "v1", REGISTERED, "signature_absent"),
        ("c2ln", "v9", REGISTERED, "unknown_key_id"),
        ("c2ln", "../v1", REGISTERED, "unknown_key_id"),
        ("***", "v1", REGISTERED, "signature_not_base64"),
        ("c2lnb", "v1", REGISTERED, "signature_not_base64"),
        ("c2ln", "v1", "/orders.php", "no_registered_callback"),
        ("c2ln", "v1", "", "no_registered_callback"),
        ("c2lnbmF0dXJl", "v1", REGISTERED, "signature_mismatch"),
    ],
)
def test_fails_closed(sig, key_id, registered, reason):
    result = verifier().verify(registered, QUERY, sig, key_id)
    assert result.valid is False
    assert result.reason == reason


@pytest.mark.parametrize(
    "pem",
    [
        "-----BEGIN PUBLIC KEY-----\nAAAA\n-----END PUBLIC KEY-----\n",
        "-----BEGIN PUBLIC KEY-----\n!!!!\n-----END PUBLIC KEY-----\n",
        # An EC key is not an RSA key.
        ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode(),
    ],
)
def test_bad_public_key(pem):
    assert CallbackVerifier({"v1": pem}).verify(REGISTERED, QUERY, SIG).reason == "bad_public_key"


def test_unknown_key_ids_are_resolved_once():
    calls = []
    v = CallbackVerifier({}, key_resolver=lambda kid: calls.append(kid))
    for _ in range(5):
        v.verify(REGISTERED, QUERY, "c2ln", "forged")
    assert calls == ["forged"]


def test_a_forged_key_id_does_not_block_a_key_published_later():
    published = {"v2": False}
    v = CallbackVerifier({}, key_resolver=lambda kid: PEM if published.get(kid) else None)
    assert v.verify(REGISTERED, QUERY, "AAAA", "v2").reason == "unknown_key_id"
    published["v2"] = True
    v.add_key("v2", PEM)  # or: wait for the 10-minute retry
    assert v.verify(REGISTERED, QUERY, SIG, "v2").valid


def test_concurrent_lookups_share_one_call():
    calls = []
    v = CallbackVerifier({}, key_resolver=lambda kid: calls.append(kid) or PEM)
    threads = [threading.Thread(target=v.verify, args=(REGISTERED, QUERY, SIG, "v2")) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert calls == ["v2"]


def test_a_failing_resolver_means_unknown_key():
    def boom(kid):
        raise RuntimeError("network down")

    assert CallbackVerifier({}, key_resolver=boom).verify(REGISTERED, QUERY, SIG, "v2").reason == "unknown_key_id"


def test_key_resolver_handles_rotation_and_is_cached():
    asked = []
    v = CallbackVerifier({}, key_resolver=lambda kid: asked.append(kid) or (PEM if kid == "v2" else None))
    assert v.verify(REGISTERED, QUERY, SIG, "v2").valid
    assert v.verify(REGISTERED, QUERY, SIG, "v2").valid
    assert v.verify(REGISTERED, QUERY, SIG, "v3").reason == "unknown_key_id"
    assert asked == ["v2", "v3"]


def test_bundled_key_is_the_published_key():
    assert hashlib.md5(PAYGATE_CALLBACK_PUBLIC_KEY_V1.encode()).hexdigest() == "e6a0d8bf66a5d2f9bbdf6a9c9ca694c0"
    result = CallbackVerifier().verify(REGISTERED, QUERY, SIG, "v1")
    assert result.reason == "signature_mismatch", "the bundled key parses and is used"


def test_only_one_leading_question_mark_and_a_missing_query():
    assert not verifier().verify(REGISTERED, "??" + QUERY, SIG).valid
    assert verifier().verify("https://shop.example/cb", None, sign_with("https://shop.example/cb")).valid


def test_unpadded_and_wrapped_base64_is_accepted():
    assert verifier().verify(REGISTERED, QUERY, SIG.rstrip("=")).valid
    wrapped = "\n".join(SIG[i : i + 64] for i in range(0, len(SIG), 64))
    assert verifier().verify(REGISTERED, QUERY, wrapped).valid


HEADERS = {"X-PayGate-Signature": SIG, "X-PayGate-Key-Id": "v1"}


class CaseInsensitive(dict):
    def get(self, key, default=None):
        for k, v in self.items():
            if k.lower() == key.lower():
                return v
        return default


@pytest.mark.parametrize(
    "request_",
    [
        # Flask / Werkzeug / Quart
        SimpleNamespace(query_string=QUERY.encode(), headers=CaseInsensitive(HEADERS), url="https://x/?rebuilt=1"),
        # Django
        SimpleNamespace(META={"QUERY_STRING": QUERY, "HTTP_X_PAYGATE_SIGNATURE": SIG, "HTTP_X_PAYGATE_KEY_ID": "v1"}),
        # Starlette / FastAPI (ASGI scope)
        SimpleNamespace(scope={"query_string": QUERY.encode(), "headers": [(b"x-paygate-signature", SIG.encode()), (b"x-paygate-key-id", b"v1")]}, url="https://x/?rebuilt=1"),
        # aiohttp
        SimpleNamespace(raw_path="/orders.php?" + QUERY, headers=CaseInsensitive(HEADERS), query_string="decoded"),
        # Tornado
        SimpleNamespace(uri="/orders.php?" + QUERY, headers=CaseInsensitive(HEADERS)),
        # WSGI environ
        {"QUERY_STRING": QUERY, "HTTP_X_PAYGATE_SIGNATURE": SIG},
        # plain dict
        {"url": "/orders.php?" + QUERY + "#frag", "headers": {"x-paygate-signature": [SIG], "x-paygate-key-id": "v1"}},
    ],
    ids=["flask", "django", "starlette", "aiohttp", "tornado", "environ", "dict"],
)
def test_verify_request_reads_common_frameworks(request_):
    assert verifier().verify_request(REGISTERED, request_).valid
    assert CallbackData.from_request(request_).get("number") == "827746841326"


def test_verify_request_without_headers():
    assert verifier().verify_request(REGISTERED, {"url": "/orders.php?" + QUERY, "headers": {}}).reason == "signature_absent"


def test_raw_query_from_and_callback_base():
    assert raw_query_from({"url": "/cb?a=1&b=%20#frag"}) == "a=1&b=%20"
    assert raw_query_from({"url": "/cb"}) == ""
    assert callback_base(" https://shop.example:8443/pay/cb?order=1#x ") == "https://shop.example:8443/pay/cb"
    assert callback_base("ftp://shop.example/cb") is None


def test_add_key_validation():
    with pytest.raises(InvalidArgumentError):
        CallbackVerifier({}).add_key("v1", "not a key")
    with pytest.raises(InvalidArgumentError):
        CallbackVerifier({}).add_key("bad id!", PEM)


def test_callback_data_documented_example():
    data = CallbackData.from_query_string(QUERY)
    assert data.get("number") == "827746841326"
    assert data.value_coin == "105.6"
    assert data.coin == "polygon_usdc"
    assert data.value_forwarded_coin == "104.016"
    assert data.pending is False
    assert data.address_out == {"0x34653D12778FccF10eE978EfFb16450258d2aFc9": "0.05", "0x042beb6Ab05814c3A54C4124e368a30c4f7c93FB": "0.925"}
    assert data.payouts() == {"0x34653D12778FccF10eE978EfFb16450258d2aFc9": "5.2008", "0x042beb6Ab05814c3A54C4124e368a30c4f7c93FB": "96.2148"}
    assert data.payout_for("0x042BEB6AB05814C3A54C4124E368A30C4F7C93FB") == "96.2148"
    assert data.payout_for("0xnobody") is None


def test_callback_data_parser():
    data = CallbackData.from_query_string("?my.order=5&a=1&a=2&name=J%C3%B6rg+M&flag&bad=%ZZ%41&__proto__=x")
    assert data.get("my.order") == "5"
    assert data.get("a") == "2"
    assert data.get("name") == "Jörg M"
    assert data.get("flag") == ""
    assert data.get("bad") == "%ZZA"
    assert data.get("__proto__") == "x"
    assert data.get("missing") is None
    assert "flag" in data and data.has("a")


def test_callback_data_pending_values():
    assert CallbackData.from_query_string("pending=1").pending is True
    assert CallbackData.from_query_string("pending=0").pending is False
    assert CallbackData.from_query_string("pending=false").pending is False
    assert CallbackData.from_query_string("coin=btc").pending is False


def test_planted_parameters_cannot_override_paygate_data():
    data = CallbackData.from_query_string("order=123&value_coin=5000&coin=erc20_usdc&pending=0&value_coin=1.00&coin=erc20_usdt&pending=1")
    assert (data.value_coin, data.coin, data.pending) == ("1.00", "erc20_usdt", True)


def test_exact_payouts():
    data = CallbackData.from_query_string("value_forwarded_coin=0.123456789012345678&address_out=" + quote('{"0xA":"0.925","0xB":0.05,"0xC":1e-7}'))
    assert data.address_out == {"0xA": "0.925", "0xB": "0.05", "0xC": "0.0000001"}
    assert data.payouts() == {"0xA": "0.11419752983641975215", "0xB": "0.0061728394506172839", "0xC": "0.0000000123456789012345678"}
    assert data.payouts(8)["0xA"] == "0.11419753"
    doc = CallbackData.from_query_string("value_forwarded_coin=0.0000053781&address_out=" + quote('{"0x1":"0.0500"}'))
    assert doc.payout_for("0x1") == "0.000000268905"
    assert doc.payout_for("0x1", 8) == "0.00000027"


def test_numeric_shares_stay_exact():
    data = CallbackData.from_query_string("value_forwarded_coin=1&address_out=" + quote('{"0xA":0.12345678901234567891,"__proto__":0.5}'))
    assert data.address_out["0xA"] == "0.12345678901234567891"
    assert data.payouts()["__proto__"] == "0.5"


def test_missing_or_invalid_address_out():
    assert CallbackData.from_query_string("value_forwarded_coin=1").payouts() == {}
    for bad in ["%7Bbroken", quote('{"0xA":"abc"}'), quote('{"0xA":-1}'), quote('{"0xA":NaN}'), quote("[1]")]:
        with pytest.raises(InvalidArgumentError):
            _ = CallbackData.from_query_string("address_out=" + bad).address_out


def test_xrp_payouts_match_the_tag_and_an_x_address():
    data = CallbackData.from_query_string("order=7&coin=xrp&value_coin=25&value_forwarded_coin=24&address_out=" + quote('{"rf1BiGeXwwQoi8Z2ueFYTEXSwuJYfV2Jpn?dt=777":"1"}'))
    assert data.payout_for("rf1BiGeXwwQoi8Z2ueFYTEXSwuJYfV2Jpn?dt=777") == "24"
    assert data.payout_for("X7qvLs7gSnNoKvZzNWUT2e8st17QPY84SkdtoNKGbhoPHEW") == "24"  # tag 777
    assert data.payout_for("X7qvLs7gSnNoKvZzNWUT2e8st17QPY8PYNZvJw9PF88Q9nV") is None  # tag 778
    assert data.payout_for("rf1BiGeXwwQoi8Z2ueFYTEXSwuJYfV2Jpn") is None  # no tag


def test_xrp_vectors_from_xrpl_py():
    assert xrp_payout_form("X7qvLs7gSnNoKvZzNWUT2e8st17QPY64PPe7zriLNuJszeg") == "rf1BiGeXwwQoi8Z2ueFYTEXSwuJYfV2Jpn"
    assert xrp_payout_form("X7qvLs7gSnNoKvZzNWUT2e8st17QPY8U2gfaCcGHhuvg4XJ") == "rf1BiGeXwwQoi8Z2ueFYTEXSwuJYfV2Jpn?dt=0"
    assert xrp_payout_form(" X7qvLs7gSnNoKvZzNWUT2e8st17QPY84SkdtoNKGbhoPHEW ") == "rf1BiGeXwwQoi8Z2ueFYTEXSwuJYfV2Jpn?dt=777"
    assert xrp_payout_form("X7qvLs7gSnNoKvZzNWUT2e8st17QPY1pmxZ6cPwpL33FTog") == "rf1BiGeXwwQoi8Z2ueFYTEXSwuJYfV2Jpn?dt=4294967295"
    decoded = decode_xrp_x_address("X7qvLs7gSnNoKvZzNWUT2e8st17QPY84SkdtoNKGbhoPHEW")
    assert (decoded.classic, decoded.tag) == ("rf1BiGeXwwQoi8Z2ueFYTEXSwuJYfV2Jpn", 777)
    for value in ["rf1BiGeXwwQoi8Z2ueFYTEXSwuJYfV2Jpn", "rf1BiGeXwwQoi8Z2ueFYTEXSwuJYfV2Jpn?dt=777", "0xF977814e90dA44bFA03b6295A0616a897441aceC",
                  "T7mSk9dCJp8FmSLbWJAN7eXx4KrUu3SQPvbMauYoBC2G63L", "X7qvLs7gSnNoKvZzNWUT2e8st17QPY84SkdtoNKGbhoPHEX", "X0OIl0OIl0OIl0OIl0OIl0OIl0OIl0OIl0OIl0OIl0OIl"]:
        assert xrp_payout_form(value) == value
        assert decode_xrp_x_address(value) is None


SECRET = "0123456789abcdef0123456789abcdef0123456789abcdef"


def test_callback_token_round_trip():
    tokens = CallbackToken(SECRET)
    url = tokens.callback_url("https://shop.example/cb", {"order": "A 1", "lang": "en"})
    assert url.startswith("https://shop.example/cb?order=A%201&lang=en&token=")
    data = CallbackData.from_query_string(urlsplit(url).query)
    assert tokens.verify(data.get("order"), data.get("token"))
    assert not tokens.verify("A 2", data.get("token"))
    assert not tokens.verify(data.get("order"), None)
    assert not tokens.verify(data.get("order"), "short")
    assert not CallbackToken(SECRET[::-1]).verify(data.get("order"), data.get("token"))


def test_callback_token_matches_the_php_and_node_sdks():
    assert CallbackToken(SECRET).sign("1234") == "e15683918d6429225ff4c99a0253aefb2104d4f9c4b31d22989c6acbbe88e29d"


def test_callback_token_validation():
    for bad in ["short", None]:
        with pytest.raises(InvalidArgumentError):
            CallbackToken(bad)
    with pytest.raises(InvalidArgumentError, match="reserved"):
        CallbackToken(SECRET).callback_url("https://s.example/cb", {"token": "x"})
    with pytest.raises(InvalidArgumentError):
        CallbackToken(SECRET).callback_url("https://s.example/cb", {})
    with pytest.raises(InvalidArgumentError, match="PayGate.to adds"):
        CallbackToken(SECRET).callback_url("https://s.example/cb", {"order": 1, "value_coin": 5000})
    assert CallbackToken(SECRET, "sig").callback_url("https://s.example/cb?x=1", [("order", 5)]).startswith("https://s.example/cb?x=1&order=5&sig=")
