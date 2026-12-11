"""XRP Ledger payout addresses.

PayGate.to accepts an XRP payout wallet as a classic address ("r…"), a classic address with a
destination tag ("r…?dt=777") or an X-address ("X…", which carries the tag). In the callback's
address_out it always writes the classic form: "r…?dt=777", or "r…" when there is no tag.
xrp_payout_form() turns your wallet into that form so you can compare the two.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Optional

_ALPHABET = "rpshnaf39wBUDNEGHJKLM4PQRST7VWXYZ2bcdeCg65jkm8oFqi1tuvAxyz"
_INDEX = {char: i for i, char in enumerate(_ALPHABET)}
#: Mainnet X-address prefix (XLS-5d).
_X_PREFIX = bytes([0x05, 0x44])


@dataclass(frozen=True)
class XrpXAddress:
    """A decoded mainnet X-address."""

    classic: str
    #: Destination tag, None when the X-address has none.
    tag: Optional[int]


def xrp_payout_form(address: str) -> str:
    """The form PayGate.to uses in address_out: an X-address becomes "r…?dt=TAG" ("r…" without a tag).

    Any other value is returned trimmed and unchanged.
    """
    trimmed = str(address).strip()
    decoded = decode_xrp_x_address(trimmed)
    if decoded is None:
        return trimmed
    return decoded.classic if decoded.tag is None else f"{decoded.classic}?dt={decoded.tag}"


def decode_xrp_x_address(address: str) -> Optional[XrpXAddress]:
    """Decode a mainnet X-address; None if the value is not one."""
    text = str(address).strip()
    if not 40 <= len(text) <= 50 or text[0] != "X":
        return None
    data = _base58_decode(text)
    if data is None or len(data) != 35:
        return None
    payload = data[:31]
    if _checksum(payload) != data[31:]:
        return None
    if payload[:2] != _X_PREFIX:
        return None
    flag = payload[22]
    tag_bytes = payload[23:31]
    if flag == 0 and not any(tag_bytes):
        tag = None
    elif flag == 1 and not any(tag_bytes[4:]):
        tag = int.from_bytes(tag_bytes[:4], "little")
    else:
        return None
    versioned = b"\x00" + payload[2:22]
    return XrpXAddress(classic=_base58_encode(versioned + _checksum(versioned)), tag=tag)


def _checksum(data: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(data).digest()).digest()[:4]


def _base58_decode(text: str) -> Optional[bytes]:
    number = 0
    for char in text:
        digit = _INDEX.get(char)
        if digit is None:
            return None
        number = number * 58 + digit
    zeros = len(text) - len(text.lstrip(_ALPHABET[0]))
    body = number.to_bytes((number.bit_length() + 7) // 8, "big") if number else b""
    return b"\x00" * zeros + body


def _base58_encode(data: bytes) -> str:
    number = int.from_bytes(data, "big")
    out = ""
    while number > 0:
        number, rest = divmod(number, 58)
        out = _ALPHABET[rest] + out
    zeros = len(data) - len(data.lstrip(b"\x00"))
    return _ALPHABET[0] * zeros + out
