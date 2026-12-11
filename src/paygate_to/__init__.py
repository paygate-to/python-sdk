"""PayGate.to Python SDK: card and crypto payments without KYC, instant payouts to your own wallet,
and signed callback verification."""

from .aio import AsyncCallbackVerifier, AsyncCardApi, AsyncCryptoApi, AsyncPayGate
from .callback import CallbackData, CallbackToken, CallbackVerifier, KeyResolver, VerificationResult, callback_base, header_from, raw_query_from
from .card import CardApi, CardPaymentStatus, CardProvider, CardWallet, Conversion
from .client import VERSION, PayGate
from .crypto import (
    HOSTED_NETWORKS,
    Coin,
    CoinInfo,
    CryptoApi,
    CryptoPaymentStatus,
    CryptoWallet,
    HostedWallet,
    NetworkFee,
    QrCode,
    coin_id,
    coin_path,
)
from .errors import ApiError, InvalidArgumentError, PayGateError, TransportError
from .http import Transport, UrllibTransport
from .keys import PAYGATE_CALLBACK_PUBLIC_KEY_V1
from .support import PAYGATE_PARAMS, Amount
from .xrp import XrpXAddress, decode_xrp_x_address, xrp_payout_form

__version__ = VERSION

__all__ = [
    "VERSION",
    "PayGate",
    "AsyncPayGate",
    "CardApi",
    "AsyncCardApi",
    "CryptoApi",
    "AsyncCryptoApi",
    "CallbackVerifier",
    "AsyncCallbackVerifier",
    "CallbackData",
    "CallbackToken",
    "VerificationResult",
    "KeyResolver",
    "callback_base",
    "raw_query_from",
    "header_from",
    "CardWallet",
    "CardProvider",
    "CardPaymentStatus",
    "Conversion",
    "HOSTED_NETWORKS",
    "Coin",
    "CoinInfo",
    "CryptoWallet",
    "HostedWallet",
    "NetworkFee",
    "QrCode",
    "CryptoPaymentStatus",
    "coin_id",
    "coin_path",
    "PayGateError",
    "InvalidArgumentError",
    "ApiError",
    "TransportError",
    "Transport",
    "UrllibTransport",
    "PAYGATE_CALLBACK_PUBLIC_KEY_V1",
    "PAYGATE_PARAMS",
    "Amount",
    "XrpXAddress",
    "decode_xrp_x_address",
    "xrp_payout_form",
]
