"""Signed payment callbacks: signature check, payment data and per-order tokens."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Tuple, Union

from .errors import InvalidArgumentError
from .keys import PAYGATE_CALLBACK_PUBLIC_KEY_V1
from .support import PAYGATE_PARAMS, encode, multiply_decimal, plain_decimal, round_decimal, safe_decode
from .xrp import xrp_payout_form

#: Looks up a public key PEM for a key id the verifier does not have yet.
KeyResolver = Callable[[str], Optional[str]]

_KEY_ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_BASE64 = re.compile(r"^[A-Za-z0-9+/]+={0,2}$")
_MISSING_TTL = 600.0
_MISSING_MAX = 256
# DER prefix of DigestInfo for SHA-256 (RFC 8017, section 9.2).
_SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")
_RSA_OID = bytes.fromhex("2a864886f70d010101")


@dataclass(frozen=True)
class VerificationResult:
    """valid is True only when the signature was checked and matches."""

    valid: bool
    #: Empty when valid: signature_absent, unknown_key_id, bad_public_key, signature_not_base64,
    #: no_registered_callback or signature_mismatch.
    reason: str
    #: The key the signature was checked against ("v1"), empty if no check took place.
    key_id: str

    def __bool__(self) -> bool:
        return self.valid


class _RsaPublicKey:
    """An RSA public key read from a PEM SubjectPublicKeyInfo ("BEGIN PUBLIC KEY")."""

    def __init__(self, pem: str) -> None:
        body = re.search(r"-----BEGIN PUBLIC KEY-----(.*?)-----END PUBLIC KEY-----", pem, re.S)
        if not body:
            raise ValueError("not a PEM public key")
        der = base64.b64decode("".join(body.group(1).split()), validate=True)
        spki, rest = _der(der, 0x30)
        if rest:
            raise ValueError("trailing data")
        algorithm, spki = _der(spki, 0x30)
        oid, _ = _der(algorithm, 0x06)
        if oid != _RSA_OID:
            raise ValueError("not an RSA key")
        bits, spki = _der(spki, 0x03)
        if spki or not bits or bits[0] != 0:
            raise ValueError("bad bit string")
        rsa, rest = _der(bits[1:], 0x30)
        if rest:
            raise ValueError("trailing data")
        n, rsa = _der(rsa, 0x02)
        e, rsa = _der(rsa, 0x02)
        if rsa:
            raise ValueError("trailing data")
        self.n = int.from_bytes(n, "big")
        self.e = int.from_bytes(e, "big")
        if self.n.bit_length() < 1024 or self.e < 3 or self.e % 2 == 0 or self.n % 2 == 0:
            raise ValueError("unusable RSA key")
        self.size = (self.n.bit_length() + 7) // 8

    def verify_sha256(self, signature: bytes, message: bytes) -> bool:
        """RSASSA-PKCS1-v1_5 with SHA-256 (RFC 8017, section 8.2.2)."""
        if len(signature) != self.size:
            return False
        s = int.from_bytes(signature, "big")
        if s >= self.n:
            return False
        em = pow(s, self.e, self.n).to_bytes(self.size, "big")
        t = _SHA256_DIGEST_INFO + hashlib.sha256(message).digest()
        if self.size < len(t) + 11:
            return False
        expected = b"\x00\x01" + b"\xff" * (self.size - len(t) - 3) + b"\x00" + t
        return hmac.compare_digest(em, expected)


def _der(data: bytes, tag: int) -> Tuple[bytes, bytes]:
    """Reads one DER element with the given tag: (contents, rest)."""
    if len(data) < 2 or data[0] != tag:
        raise ValueError("unexpected DER tag")
    length = data[1]
    pos = 2
    if length & 0x80:
        count = length & 0x7F
        if count == 0 or count > 4 or len(data) < 2 + count:
            raise ValueError("bad DER length")
        length = int.from_bytes(data[2 : 2 + count], "big")
        pos += count
    if len(data) < pos + length:
        raise ValueError("truncated DER")
    return data[pos : pos + length], data[pos + length :]


class CallbackVerifier:
    """Checks PayGate.to's RSA signature on a payment callback.

    The signed string is the callback URL you registered, cut before "?", followed by "?" and the
    query string exactly as PayGate.to sent it (headers X-PayGate-Signature and X-PayGate-Key-Id).
    Nothing is rebuilt from parsed parameters. The published key is bundled as "v1".

        result = paygate.callbacks.verify_request("https://shop.example/paygate/callback", request)
        if not result.valid:
            return 403
    """

    def __init__(self, keys: Optional[Mapping[str, str]] = None, key_resolver: Optional[KeyResolver] = None) -> None:
        """keys: key id => PEM (default: the bundled "v1" key).

        key_resolver: asked for key ids not in `keys`, so a future key works without upgrading. An id
        the resolver did not know is asked again after 10 minutes, so a forged key id cannot block a
        real key that is published later.
        """
        self._pems: Dict[str, str] = {}
        self._parsed: Dict[str, Union[_RsaPublicKey, None]] = {}
        self._missing: "OrderedDict[str, float]" = OrderedDict()
        self._lock = threading.Lock()
        self._resolver = key_resolver
        for key_id, pem in (keys if keys is not None else {"v1": PAYGATE_CALLBACK_PUBLIC_KEY_V1}).items():
            self.add_key(key_id, pem)

    def add_key(self, key_id: str, pem: str) -> "CallbackVerifier":
        """Adds or replaces a public key."""
        if not isinstance(key_id, str) or not _KEY_ID.match(key_id):
            raise InvalidArgumentError('Key ids are 1 to 32 letters, digits, "_" or "-".')
        if not isinstance(pem, str) or "-----BEGIN PUBLIC KEY-----" not in pem:
            raise InvalidArgumentError(f'Key "{key_id}" is not a PEM public key.')
        with self._lock:
            self._pems[key_id] = pem
            self._parsed.pop(key_id, None)
            self._missing.pop(key_id, None)
        return self

    def verify(
        self, registered_callback_url: str, raw_query: Optional[Union[str, bytes]], signature: Optional[str], key_id: Optional[str] = None
    ) -> VerificationResult:
        """Verifies a callback.

        registered_callback_url: the callback URL you passed when creating the wallet (scheme, host and path are used).
        raw_query: the query string as received, undecoded (empty when there is none).
        signature: the X-PayGate-Signature header.
        key_id: the X-PayGate-Key-Id header ("v1" when absent).
        """
        sig = ("" if signature is None else str(signature)).strip()
        if sig == "":
            return _fail("signature_absent")
        kid = ("" if key_id is None else str(key_id)).strip() or "v1"
        key = self._key_for(kid)
        if key is None:
            return _fail("unknown_key_id", kid)
        if not isinstance(key, _RsaPublicKey):
            return _fail("bad_public_key", kid)
        compact = re.sub(r"\s+", "", sig)
        if not _BASE64.match(compact) or len(compact.rstrip("=")) % 4 == 1:
            return _fail("signature_not_base64", kid)
        base = callback_base(registered_callback_url)
        if base is None:
            return _fail("no_registered_callback", kid)
        if isinstance(raw_query, bytes):
            raw_query = raw_query.decode("latin-1")
        query = ("" if raw_query is None else str(raw_query))
        if query.startswith("?"):
            query = query[1:]
        signed = base if query == "" else f"{base}?{query}"
        try:
            stripped = compact.rstrip("=")
            raw_signature = base64.b64decode(stripped + "=" * (-len(stripped) % 4))
            ok = key.verify_sha256(raw_signature, signed.encode("utf-8"))
        except (binascii.Error, ValueError):
            ok = False
        return VerificationResult(True, "", kid) if ok else _fail("signature_mismatch", kid)

    def verify_request(self, registered_callback_url: str, request: Any) -> VerificationResult:
        """Verifies a web framework request: Flask, Django, FastAPI/Starlette, aiohttp, Tornado,
        a WSGI environ or ASGI scope, or a dict {"url": "/cb?...", "headers": {...}}."""
        return self.verify(
            registered_callback_url,
            raw_query_from(request),
            header_from(request, "X-PayGate-Signature"),
            header_from(request, "X-PayGate-Key-Id"),
        )

    def _key_for(self, key_id: str) -> Union[_RsaPublicKey, str, None]:
        if not _KEY_ID.match(key_id):
            return None
        with self._lock:
            pem = self._pems.get(key_id)
            if pem is None and self._resolver is not None:
                missed_at = self._missing.get(key_id)
                if missed_at is not None and time.monotonic() - missed_at < _MISSING_TTL:
                    return None
                try:
                    resolved = self._resolver(key_id)
                except Exception:  # noqa: BLE001 - a failing resolver means "unknown key"
                    resolved = None
                if isinstance(resolved, str) and resolved != "":
                    pem = resolved
                    self._pems[key_id] = pem
                    self._missing.pop(key_id, None)
                else:
                    self._missing.pop(key_id, None)
                    while len(self._missing) >= _MISSING_MAX:
                        self._missing.popitem(last=False)
                    self._missing[key_id] = time.monotonic()
            if pem is None:
                return None
            if key_id not in self._parsed:
                try:
                    self._parsed[key_id] = _RsaPublicKey(pem)
                except (ValueError, binascii.Error):
                    self._parsed[key_id] = None
            parsed = self._parsed[key_id]
            return "bad" if parsed is None else parsed


def _fail(reason: str, key_id: str = "") -> VerificationResult:
    return VerificationResult(False, reason, key_id)


def _as_text(value: Any) -> str:
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("latin-1")
    return "" if value is None else str(value)


def _query_of_url(url: str) -> str:
    url = url.split("#", 1)[0]
    mark = url.find("?")
    return "" if mark == -1 else url[mark + 1 :]


def raw_query_from(request: Any) -> str:
    """The undecoded query string of a request.

    Reads, in this order: a dict (WSGI environ "QUERY_STRING", ASGI scope "query_string", or
    {"url": ...}); request.scope (Starlette, FastAPI); request.META (Django); request.raw_path
    (aiohttp); request.query_string (Flask, Werkzeug, Quart); request.uri (Tornado); request.url.
    """
    if isinstance(request, Mapping):
        if "QUERY_STRING" in request:
            return _as_text(request["QUERY_STRING"])
        if "query_string" in request:
            return _as_text(request["query_string"]).lstrip("?")
        for key in ("original_url", "originalUrl", "url", "path"):
            if key in request:
                return _query_of_url(_as_text(request[key]))
        return ""
    scope = getattr(request, "scope", None)
    if isinstance(scope, Mapping) and "query_string" in scope:
        return _as_text(scope["query_string"])
    meta = getattr(request, "META", None)
    if isinstance(meta, Mapping) and "QUERY_STRING" in meta:
        return _as_text(meta["QUERY_STRING"])
    raw_path = getattr(request, "raw_path", None)
    if isinstance(raw_path, (str, bytes)):
        return _query_of_url(_as_text(raw_path))
    query_string = getattr(request, "query_string", None)
    if isinstance(query_string, (bytes, bytearray)):
        return _as_text(query_string)
    environ = getattr(request, "environ", None)
    if isinstance(environ, Mapping) and "QUERY_STRING" in environ:
        return _as_text(environ["QUERY_STRING"])
    uri = getattr(request, "uri", None)
    if isinstance(uri, (str, bytes)):
        return _query_of_url(_as_text(uri))
    url = getattr(request, "url", None)
    if url is not None:
        return _query_of_url(_as_text(url))
    return ""


def header_from(request: Any, name: str) -> Optional[str]:
    """A request header, matched case-insensitively (also from WSGI environ / Django META / ASGI scope)."""
    wanted = name.lower()
    environ_key = "HTTP_" + name.upper().replace("-", "_")
    sources = []
    if isinstance(request, Mapping):
        sources.append(request.get("headers"))
        sources.append(request)
    else:
        sources.append(getattr(request, "headers", None))
        sources.append(getattr(request, "META", None))
        sources.append(getattr(request, "environ", None))
        scope = getattr(request, "scope", None)
        if isinstance(scope, Mapping):
            sources.append(scope.get("headers"))
    for source in sources:
        if source is None:
            continue
        if isinstance(source, Mapping) or hasattr(source, "items"):
            try:
                items = list(source.items())
            except Exception:  # noqa: BLE001
                continue
        elif isinstance(source, (list, tuple)):
            items = list(source)
        else:
            continue
        for key, value in items:
            key_text = _as_text(key)
            if key_text.lower() == wanted or key_text == environ_key:
                if isinstance(value, (list, tuple)):
                    value = value[0] if value else None
                return None if value is None else _as_text(value)
    return None


def callback_base(url: str) -> Optional[str]:
    """Scheme, host, port and path of a URL; None if it is not an absolute http(s) URL."""
    value = ("" if url is None else str(url)).strip()
    base = re.split(r"[?#]", value, maxsplit=1)[0]
    return base if re.match(r"^https?://[^/\s]+", base, re.I) else None


class CallbackData:
    """The payment data PayGate.to adds to your callback URL. Read it only after the signature is verified.

    PayGate.to appends its parameters after the ones in your callback URL. When a name appears more
    than once the last value (PayGate.to's) is used, so a parameter planted in a callback URL cannot
    override the payment data.

        data = CallbackData.from_request(request)
        data.value_coin   # "105.6"
        data.txid_in      # credit each payment once
        data.payouts()    # {"0x0425...": "96.2148"}
        data.get("order")
    """

    #: Parameters PayGate.to adds; never use these names for your own parameters.
    PAYGATE_PARAMS = PAYGATE_PARAMS

    def __init__(self, params: Mapping[str, str]) -> None:
        self._params = dict(params)

    @classmethod
    def from_query_string(cls, raw_query: Union[str, bytes, None]) -> "CallbackData":
        """Parses a raw query string: names keep dots, "+" is a space, a repeated name keeps its last value."""
        text = _as_text(raw_query)
        if text.startswith("?"):
            text = text[1:]
        params: Dict[str, str] = {}
        for pair in text.split("&"):
            if pair == "":
                continue
            name, eq, value = pair.partition("=")
            params[safe_decode(name)] = safe_decode(value) if eq else ""
        return cls(params)

    @classmethod
    def from_request(cls, request: Any) -> "CallbackData":
        """Reads the raw query string of a web framework request (see raw_query_from)."""
        return cls.from_query_string(raw_query_from(request))

    def get(self, name: str, default: Optional[str] = None) -> Optional[str]:
        """Any parameter, including your own."""
        return self._params.get(name, default)

    def has(self, name: str) -> bool:
        return name in self._params

    def __contains__(self, name: object) -> bool:
        return name in self._params

    def all(self) -> Dict[str, str]:
        return dict(self._params)

    @property
    def value_coin(self) -> Optional[str]:
        """Amount paid. Card: USDC/USDT after the provider's fee. Crypto: in the paid coin."""
        return self.get("value_coin")

    @property
    def coin(self) -> Optional[str]:
        """ "polygon_usdc", "btc", "erc20_usdt"..."""
        return self.get("coin")

    @property
    def txid_in(self) -> Optional[str]:
        """Transaction that paid the order's address. Key your processing on it so a payment is credited once."""
        return self.get("txid_in")

    @property
    def txid_out(self) -> Optional[str]:
        """Transaction that forwarded the funds to your wallet."""
        return self.get("txid_out")

    @property
    def address_in(self) -> Optional[str]:
        """The order's deposit address."""
        return self.get("address_in")

    @property
    def value_forwarded_coin(self) -> Optional[str]:
        """Total forwarded to you (and any affiliates), after fees."""
        return self.get("value_forwarded_coin")

    @property
    def pending(self) -> bool:
        """True for a crypto payment seen but not yet confirmed. Do not ship goods on it."""
        value = self.get("pending")
        return value is not None and value not in ("", "0") and value.lower() != "false"

    @property
    def address_out(self) -> Dict[str, str]:
        """Share of value_forwarded_coin each payout address received (decoded address_out), as plain decimals."""
        raw = self.get("address_out")
        if raw is None or raw == "":
            return {}
        try:
            # Numbers are kept as their text, so a share is never turned into a float.
            decoded = json.loads(raw, parse_float=str, parse_int=str, parse_constant=_reject_constant)
        except ValueError:
            raise InvalidArgumentError("address_out is not a JSON object.") from None
        if not isinstance(decoded, dict):
            raise InvalidArgumentError("address_out is not a JSON object.")
        shares: Dict[str, str] = {}
        for address, share in decoded.items():
            plain = plain_decimal(share) if isinstance(share, str) else None
            if plain is None:
                raise InvalidArgumentError(f"address_out has a non-numeric share for {address}.")
            shares[address] = plain
        return shares

    def payouts(self, scale: Optional[int] = None) -> Dict[str, str]:
        """Exact amount each payout address received: share × value_forwarded_coin, computed without floats.

        Pass `scale` to round half up to that many decimals.
        """
        forwarded = self.value_forwarded_coin
        if forwarded is None or plain_decimal(forwarded) is None:
            return {}
        out: Dict[str, str] = {}
        for address, share in self.address_out.items():
            amount = multiply_decimal(forwarded, share)
            out[address] = amount if scale is None else round_decimal(amount, scale)
        return out

    def payout_for(self, address: str, scale: Optional[int] = None) -> Optional[str]:
        """Amount received by one payout address (case-insensitive), None if it was not paid.

        An XRP X-address is matched in the form PayGate.to reports it: "r…?dt=TAG".
        """
        wanted = xrp_payout_form(address).lower()
        for payee, amount in self.payouts(scale).items():
            if payee.lower() == wanted:
                return amount
        return None

    def __repr__(self) -> str:
        return f"CallbackData({self._params!r})"


def _reject_constant(name: str) -> None:
    raise ValueError(f"{name} is not allowed")


class CallbackToken:
    """A secret token in your callback URL, tying each callback to one order.

    A payment made to one order's address cannot be replayed against another. Compatible with the
    PHP and Node SDKs' CallbackToken.

        tokens = CallbackToken(os.environ["PAYGATE_CALLBACK_SECRET"])
        callback = tokens.callback_url("https://shop.example/paygate/callback", {"order": "1234"})
        tokens.verify(data.get("order"), data.get("token"))
    """

    def __init__(self, secret: Optional[str], param: str = "token") -> None:
        """secret: at least 32 characters, e.g. secrets.token_hex(32), kept in your config.
        param: name of the token parameter (default "token")."""
        if not isinstance(secret, str) or len(secret) < 32:
            raise InvalidArgumentError("The callback secret must be at least 32 characters. Generate one with secrets.token_hex(32).")
        if not isinstance(param, str) or not re.match(r"^[A-Za-z0-9_]{1,32}$", param) or param in PAYGATE_PARAMS:
            raise InvalidArgumentError('The token parameter name may use letters, digits and "_" only.')
        self._secret = secret.encode("utf-8")
        self.param = param

    def sign(self, order_ref: str) -> str:
        """HMAC-SHA256 of the order reference, hex encoded."""
        if order_ref == "" or order_ref is None:
            raise InvalidArgumentError("The order reference is empty.")
        return hmac.new(self._secret, ("paygate-order:" + str(order_ref)).encode("utf-8"), hashlib.sha256).hexdigest()

    def verify(self, order_ref: Optional[str], token: Optional[str]) -> bool:
        """Constant-time check of a token received in a callback."""
        if not order_ref or not token:
            return False
        return hmac.compare_digest(self.sign(order_ref).encode("utf-8"), str(token).encode("utf-8"))

    def callback_url(self, base_url: str, params: Union[Mapping[str, Any], Iterable[Tuple[str, Any]]]) -> str:
        """Your callback URL with the order parameters and the token appended.

        The first parameter is the signed order reference.
        """
        entries = [(str(k), str(v)) for k, v in (params.items() if isinstance(params, Mapping) else params)]
        if not entries:
            raise InvalidArgumentError('Pass the order reference, e.g. {"order": "1234"}.')
        if any(name == self.param for name, _ in entries):
            raise InvalidArgumentError(f'"{self.param}" is reserved for the token.')
        for name, _ in entries:
            if name in PAYGATE_PARAMS:
                raise InvalidArgumentError(f'"{name}" is a parameter PayGate.to adds to the callback; use another name.')
        entries.append((self.param, self.sign(entries[0][1])))
        query = "&".join(f"{encode(name)}={encode(value)}" for name, value in entries)
        return base_url + ("&" if "?" in base_url else "?") + query
