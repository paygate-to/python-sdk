"""Validation, encoding and exact decimal helpers shared by the SDK."""

from __future__ import annotations

import math
import re
from decimal import Decimal
from typing import Dict, Iterable, List, Mapping, Optional, Union
from urllib.parse import quote, urlsplit

from .errors import InvalidArgumentError

#: An amount: a number or a decimal string such as "49.90".
Amount = Union[int, float, str, Decimal]

#: Parameters PayGate.to adds to the callback URL; never use these names for your own parameters.
PAYGATE_PARAMS = ("value_coin", "coin", "txid_in", "txid_out", "address_in", "value_forwarded_coin", "address_out", "pending")

#: White-label options of the hosted pages.
BRANDING_KEYS = ("domain", "logo", "background", "theme", "button")

_ESCAPE_RUN = re.compile(r"(?:%[0-9A-Fa-f]{2})+")
_PLAIN_AMOUNT = re.compile(r"^\d+(\.\d+)?$")
_HOST = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_DEDICATED = re.compile(r"^api-(?:[a-z0-9]{1,34}-)?[0-9a-f]{24}\.paygate\.to$")
_ENCODED = re.compile(r"%[0-9A-Fa-f]{2}")
_ONLY_ENCODED = re.compile(r"^(?:[A-Za-z0-9._~-]|%[0-9A-Fa-f]{2})+$")
_DECIMAL = re.compile(r"^(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$")


def _decode_run(run: str) -> str:
    data = bytes(int(run[i + 1 : i + 3], 16) for i in range(0, len(run), 3))
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return run


def safe_decode(part: str) -> str:
    """Percent-decoding with "+" as a space, keeping invalid escapes as they are (like PHP's urldecode)."""
    text = str(part).replace("+", " ")
    return _ESCAPE_RUN.sub(lambda m: _decode_run(m.group(0)), text)


def format_amount(value: Amount, label: str = "Amount") -> str:
    """Plain positive decimal string ("12.5", never "1.25e+1" or "1,234.50")."""
    if isinstance(value, bool):
        raise InvalidArgumentError(f"{label} must be a number.")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise InvalidArgumentError(f"{label} must be a finite number.")
        # Like the PHP and Node SDKs: floats are rounded to 8 decimals, so 0.1 + 0.2 is sent as 0.3.
        text = f"{value:.8f}".rstrip("0").rstrip(".") if abs(value) < 1e15 else plain_number(value)
    elif isinstance(value, int):
        text = str(value)
    elif isinstance(value, Decimal):
        if not value.is_finite():
            raise InvalidArgumentError(f"{label} must be a finite number.")
        text = format(value, "f")
    elif isinstance(value, str):
        text = value.strip()
    else:
        raise InvalidArgumentError(f"{label} must be a number.")
    if not _PLAIN_AMOUNT.match(text):
        raise InvalidArgumentError(f'{label} "{text}" must be a plain positive number such as 49.90.')
    if not Decimal(text) > 0:
        raise InvalidArgumentError(f"{label} must be greater than zero.")
    return text


def plain_number(value: object) -> str:
    """Numbers from the API as plain decimal strings (1e-5 becomes "0.00001")."""
    if isinstance(value, str):
        text = value.strip()
        if "e" in text.lower():
            # "7.10000E-7" as sent by some endpoints becomes "0.00000071".
            plain = plain_decimal(text)
            return text if plain is None else plain
        return text
    if isinstance(value, bool):
        return ""
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return ""
        value = Decimal(repr(value))
    if isinstance(value, Decimal):
        if not value.is_finite():
            return ""
        text = format(value, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return text
    return ""


def text_of(value: object) -> str:
    """A value from the API as text: numbers as plain decimals, None as ""."""
    if value is None:
        return ""
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        return plain_number(value)
    return str(value)


def string_map(data: object) -> Dict[str, str]:
    """Map of currency => plain number string, keys upper-cased."""
    out: Dict[str, str] = {}
    if isinstance(data, Mapping):
        for key, value in data.items():
            if isinstance(value, (str, int, float, Decimal)) and not isinstance(value, bool):
                out[str(key).upper()] = plain_number(value)
    return out


def normalise_host(value: str, label: str) -> str:
    """ "https://api-shop-1a2b.paygate.to/" -> "api-shop-1a2b.paygate.to"."""
    host = str(value).strip().lower()
    host = re.sub(r"^[a-z][a-z0-9+.-]*://", "", host)
    host = host.split("/")[0].rstrip(".")
    if not _HOST.match(host):
        raise InvalidArgumentError(f'{label} "{value}" is not a valid host name.')
    return host


def is_paygate_host(host: str) -> bool:
    """PayGate's own addresses: paygate.to, paygate.sbs and their subdomains."""
    return host in ("paygate.to", "paygate.sbs") or bool(re.search(r"\.paygate\.(to|sbs)$", host))


def api_domain(value: Optional[str]) -> str:
    """The API host: a dedicated PayGate endpoint (api-….paygate.to) or your own API domain.

    The shared api.paygate.to no longer accepts requests, so it (and any other PayGate address) is refused.
    """
    if value is None or str(value).strip() == "":
        raise InvalidArgumentError(
            "api_domain is required: use your free dedicated API endpoint (api-yourshop-….paygate.to) from "
            "https://paygate.to/white-label-api-custom-domain-guide/#dedicated-endpoint, or your own API domain. "
            "The shared api.paygate.to no longer accepts requests."
        )
    host = normalise_host(value, "api_domain")
    if is_paygate_host(host) and not _DEDICATED.match(host):
        raise InvalidArgumentError(
            f'api_domain "{value}" is not a dedicated PayGate endpoint. Use your free dedicated API endpoint '
            "(api-yourshop-….paygate.to) or your own API domain; the shared api.paygate.to no longer accepts requests."
        )
    return host


def checkout_domain(value: str) -> str:
    """Your own checkout domain for the hosted payment pages; PayGate addresses such as checkout.paygate.to are refused."""
    host = normalise_host(value, "checkout_domain")
    if is_paygate_host(host):
        raise InvalidArgumentError(
            f'checkout_domain "{value}" is a PayGate address. Use your own checkout domain (for example '
            "checkout.yourdomain.com) from https://paygate.to/white-label-api-custom-domain-guide/."
        )
    return host


def require_checkout_host(host: str) -> str:
    """Hosted payment pages need your own checkout domain."""
    if host == "":
        raise InvalidArgumentError(
            "checkout_domain is required for hosted payment pages: pass your own checkout domain "
            "(for example checkout.yourdomain.com) to PayGate()."
        )
    return host


def validate_wallet(value: object, label: str) -> str:
    """A wallet address: non-empty, no spaces. Its format is checked by PayGate.to."""
    wallet = "" if value is None else str(value).strip()
    if wallet == "" or re.search(r"\s", wallet):
        raise InvalidArgumentError(f"{label} is empty or contains spaces.")
    return wallet


def validate_callback(url: object) -> str:
    """An absolute http(s) callback URL with at least one query parameter (the order reference)."""
    value = "" if url is None else str(url).strip()
    try:
        parts = urlsplit(value)
    except ValueError:
        raise InvalidArgumentError("The callback URL must be an absolute http(s) URL.") from None
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc or not parts.hostname:
        raise InvalidArgumentError("The callback URL must be an absolute http(s) URL.")
    if parts.query == "":
        raise InvalidArgumentError("The callback URL needs at least one parameter unique to the order, e.g. ?order=1234.")
    for pair in parts.query.split("&"):
        name = safe_decode(pair.split("=")[0])
        if name in PAYGATE_PARAMS:
            raise InvalidArgumentError(f'The callback URL must not contain "{name}": PayGate.to adds that parameter itself.')
    return value


def validate_share(value: Optional[Amount], label: str) -> str:
    """A share of the payout below 1 ("0.01" for 1%)."""
    if value is None:
        raise InvalidArgumentError(f"{label} is required.")
    text = format_amount(value, label)
    if Decimal(text) >= 1:
        raise InvalidArgumentError(f"{label} is a share: use 0.01 for 1%.")
    return text


def assert_shares(shares: Iterable[str]) -> None:
    """PayGate.to keeps 1%, so the shares must add up to exactly 0.99."""
    total = sum(int((Decimal(share) * 10000).to_integral_value(rounding="ROUND_HALF_UP")) for share in shares)
    if total != 9900:
        shown = plain_number(Decimal(total) / 10000)
        raise InvalidArgumentError(f"The shares add up to {shown}; they must add up to exactly 0.99 (PayGate.to keeps 1%).")


def json_number(text: str) -> Union[int, float]:
    """A validated decimal string as a JSON number (10 rather than 10.0)."""
    value = Decimal(text)
    return int(value) if value == value.to_integral_value() else float(text)


def validate_shares(shares: Mapping[str, Amount]) -> Dict[str, Union[int, float]]:
    """wallet => share for mass payouts: 1 to 19 wallets totalling 0.99."""
    entries = list((shares or {}).items())
    if not entries or len(entries) > 19:
        raise InvalidArgumentError("Give between 1 and 19 payout wallets.")
    texts: Dict[str, str] = {}
    for wallet, share in entries:
        texts[validate_wallet(wallet, "Payout wallet")] = validate_share(share, f"Share of {wallet}")
    assert_shares(texts.values())
    return {wallet: json_number(text) for wallet, text in texts.items()}


def validate_branding(branding: Optional[Mapping[str, object]]) -> Dict[str, str]:
    """White-label options: domain, logo, background, theme, button."""
    out: Dict[str, str] = {}
    for name, raw in (branding or {}).items():
        if name not in BRANDING_KEYS:
            raise InvalidArgumentError(f'Unknown branding option "{name}". Use: {", ".join(BRANDING_KEYS)}.')
        if raw is None:
            continue
        value = str(raw).strip()
        if value == "":
            continue
        if name == "domain":
            value = normalise_host(value, "Branding domain")
        out[name] = value
    return out


def encode(value: str) -> str:
    """Percent-encoding like PHP's rawurlencode (only A-Z a-z 0-9 - _ . ~ are left as they are)."""
    return quote(str(value), safe="")


def keep_encoded(value: str) -> str:
    """PayGate.to returns some values already percent-encoded (address_in, payment_token, ipn_token).

    A value made only of unreserved characters and %XX escapes is passed through unchanged;
    anything else is encoded, so "&" or "=" can never add a parameter.
    """
    if _ENCODED.search(value) and _ONLY_ENCODED.match(value):
        return value
    return encode(value)


QueryValue = Union[str, int, None]


def query_string(query: Mapping[str, QueryValue], raw: Iterable[str] = ()) -> str:
    """ "?a=1&b=2", skipping empty values. Names in `raw` are already encoded by PayGate.to."""
    raw = tuple(raw)
    parts: List[str] = []
    for name, value in query.items():
        if value is None or value == "":
            continue
        text = str(value)
        parts.append(encode(name) + "=" + (keep_encoded(text) if name in raw else encode(text)))
    return "?" + "&".join(parts) if parts else ""


def plain_decimal(text: object) -> Optional[str]:
    """A non-negative decimal string: "0.05", "1e-7" and "1.5E+3" become "0.05", "0.0000001", "1500".

    None when the text is not a number.
    """
    match = _DECIMAL.match(str(text).strip())
    if not match:
        return None
    integer = match.group(1)
    frac = match.group(2) or ""
    exp = int(match.group(3)) if match.group(3) else 0
    if exp > 0:
        frac = frac.ljust(exp, "0")
        integer += frac[:exp]
        frac = frac[exp:]
    elif exp < 0:
        integer = integer.rjust(-exp + 1, "0")
        frac = integer[exp:] + frac
        integer = integer[:exp]
    return _build_decimal(integer, frac)


def multiply_decimal(a: str, b: str) -> str:
    """Exact product of two non-negative decimal strings."""
    x = plain_decimal(a)
    y = plain_decimal(b)
    if x is None or y is None:
        raise InvalidArgumentError(f'"{a}" × "{b}" is not a product of decimal numbers.')
    xi, _, xf = x.partition(".")
    yi, _, yf = y.partition(".")
    decimals = len(xf) + len(yf)
    digits = str(int(xi + xf) * int(yi + yf)).rjust(decimals + 1, "0")
    return _build_decimal(digits[: len(digits) - decimals], digits[-decimals:] if decimals > 0 else "")


def round_decimal(value: str, scale: int) -> str:
    """Rounds a non-negative decimal string half up to `scale` decimals."""
    plain = plain_decimal(value)
    if plain is None or isinstance(scale, bool) or not isinstance(scale, int) or scale < 0:
        raise InvalidArgumentError(f'Cannot round "{value}" to {scale} decimals.')
    integer, _, frac = plain.partition(".")
    if len(frac) <= scale:
        return plain
    kept = int(integer + frac[:scale])
    if frac[scale] >= "5":
        kept += 1
    digits = str(kept).rjust(scale + 1, "0")
    return _build_decimal(digits[: len(digits) - scale], digits[-scale:] if scale > 0 else "")


def _build_decimal(integer: str, frac: str) -> str:
    i = integer.lstrip("0")
    f = frac.rstrip("0")
    return (i or "0") + ("." + f if f else "")
