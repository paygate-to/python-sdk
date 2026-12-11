from decimal import Decimal

import pytest

from paygate_to.errors import InvalidArgumentError
from paygate_to.support import format_amount, multiply_decimal, normalise_host, plain_decimal, plain_number, query_string, round_decimal, safe_decode


def test_format_amount():
    assert format_amount(10) == "10"
    assert format_amount(49.9) == "49.9"
    assert format_amount("49.90") == "49.90"
    assert format_amount(0.00001) == "0.00001"
    assert format_amount(" 12.5 ") == "12.5"
    assert format_amount(0.1 + 0.2) == "0.3"
    assert format_amount(Decimal("19.990")) == "19.990"
    assert format_amount(Decimal("1E+2")) == "100"
    for bad in [0, -1, "1,5", "abc", float("nan"), float("inf"), "", "1e5", None, True, Decimal("-1")]:
        with pytest.raises(InvalidArgumentError):
            format_amount(bad)


def test_plain_number():
    assert plain_number(1e-7) == "0.0000001"
    assert plain_number(2.5e-6) == "0.0000025"
    assert plain_number(1e21) == "1000000000000000000000"
    assert plain_number(" 3 ") == "3"
    assert plain_number("7.10000E-7") == "0.00000071"
    assert plain_number("0.00008000") == "0.00008000"
    assert plain_number(None) == ""
    assert plain_number(True) == ""


def test_normalise_host():
    assert normalise_host("HTTPS://api-shop-1.paygate.to/control/", "x") == "api-shop-1.paygate.to"
    assert normalise_host("pay.myshop.com.", "x") == "pay.myshop.com"
    for bad in ["evil.example@paygate.to", "localhost", "shop.example:8443", ""]:
        with pytest.raises(InvalidArgumentError):
            normalise_host(bad, "x")


def test_query_string_encodes_like_php_rawurlencode():
    assert query_string({"a": "1 2", "b": "", "n": None, "c": "x+y!'()*~"}) == "?a=1%202&c=x%2By%21%27%28%29%2A~"
    assert query_string({"t": "ab%3D"}, ["t"]) == "?t=ab%3D"
    assert query_string({"t": "ab="}, ["t"]) == "?t=ab%3D"
    assert query_string({"t": "a%2F&x=1"}, ["t"]) == "?t=a%252F%26x%3D1"
    assert query_string({"u": "Jörg"}) == "?u=J%C3%B6rg"
    assert query_string({}) == ""


def test_exact_decimals():
    assert plain_decimal("1e-7") == "0.0000001"
    assert plain_decimal("1.5E+3") == "1500"
    assert plain_decimal("007.500") == "7.5"
    assert plain_decimal("-1") is None
    assert multiply_decimal("104.016", "0.9250") == "96.2148"
    assert multiply_decimal("0.1", "0.2") == "0.02"
    assert multiply_decimal("0", "0.5") == "0"
    assert round_decimal("9.995", 2) == "10"
    assert round_decimal("0.004", 2) == "0"
    assert round_decimal("1.25", 1) == "1.3"
    assert round_decimal("99.99", 0) == "100"


def test_safe_decode_keeps_bad_escapes():
    assert safe_decode("J%C3%B6rg+M") == "Jörg M"
    assert safe_decode("%ZZ%41") == "%ZZA"
    assert safe_decode("%FF%41") == "%FF%41"
