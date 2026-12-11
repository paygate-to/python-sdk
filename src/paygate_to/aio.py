"""asyncio interface: the same API with awaitable network calls, for bots and async web apps.

    from paygate_to import AsyncPayGate

    paygate = AsyncPayGate(api_domain="api-myshop-….paygate.to", checkout_domain="checkout.myshop.com")
    wallet = await paygate.card.create_wallet("0xYourUsdcWallet", callback_url)
    url = paygate.card.payment_url(wallet, "49.90", "buyer@example.com", "EUR")   # no network: not awaited

Each request runs in a worker thread (asyncio.to_thread), so the event loop is never blocked.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Mapping, Optional, Union

from .callback import CallbackVerifier, VerificationResult
from .card import CardApi, CardPaymentStatus, CardProvider, CardWallet, Conversion
from .client import PayGate
from .crypto import Coin, CoinInfo, CryptoApi, CryptoPaymentStatus, CryptoWallet, HostedWallet, NetworkFee, QrCode
from .support import Amount


class AsyncCardApi:
    """Awaitable version of CardApi."""

    def __init__(self, sync: CardApi) -> None:
        self.sync = sync

    async def create_wallet(self, payout_wallet: str, callback_url: str) -> CardWallet:
        return await asyncio.to_thread(self.sync.create_wallet, payout_wallet, callback_url)

    async def create_affiliate_wallet(
        self, payout_wallet: str, callback_url: str, affiliate_wallet: str, affiliate_fee: Optional[Amount] = None, merchant_fee: Optional[Amount] = None
    ) -> CardWallet:
        return await asyncio.to_thread(self.sync.create_affiliate_wallet, payout_wallet, callback_url, affiliate_wallet, affiliate_fee, merchant_fee)

    async def create_sub_affiliate_wallet(
        self,
        payout_wallet: str,
        callback_url: str,
        affiliate_wallet: str,
        sub_affiliate_wallet: str,
        affiliate_fee: Amount,
        sub_affiliate_fee: Amount,
        merchant_fee: Amount,
    ) -> CardWallet:
        return await asyncio.to_thread(
            self.sync.create_sub_affiliate_wallet,
            payout_wallet,
            callback_url,
            affiliate_wallet,
            sub_affiliate_wallet,
            affiliate_fee,
            sub_affiliate_fee,
            merchant_fee,
        )

    async def create_mass_payout_wallet(self, callback_url: str, shares: Mapping[str, Amount]) -> CardWallet:
        return await asyncio.to_thread(self.sync.create_mass_payout_wallet, callback_url, shares)

    def payment_url(
        self,
        wallet: Union[CardWallet, str],
        amount: Amount,
        email: str,
        currency: str,
        provider: Optional[str] = None,
        branding: Optional[Mapping[str, str]] = None,
    ) -> str:
        """Builds the link locally: not a coroutine."""
        return self.sync.payment_url(wallet, amount, email, currency, provider=provider, branding=branding)

    async def providers(self) -> List[CardProvider]:
        return await asyncio.to_thread(self.sync.providers)

    async def convert_to_usd(self, amount: Amount, from_currency: str) -> Conversion:
        return await asyncio.to_thread(self.sync.convert_to_usd, amount, from_currency)

    async def payment_status(self, ipn_token: str) -> CardPaymentStatus:
        return await asyncio.to_thread(self.sync.payment_status, ipn_token)


class AsyncCryptoApi:
    """Awaitable version of CryptoApi."""

    def __init__(self, sync: CryptoApi) -> None:
        self.sync = sync

    async def coins(self, affiliate: bool = False) -> Dict[str, Coin]:
        return await asyncio.to_thread(self.sync.coins, affiliate)

    async def info(self, coin: str, affiliate: bool = False) -> CoinInfo:
        return await asyncio.to_thread(self.sync.info, coin, affiliate)

    async def price(self, coin: str, fiat_currency: str) -> str:
        return await asyncio.to_thread(self.sync.price, coin, fiat_currency)

    async def fees(self, coin: str, affiliate: bool = False) -> NetworkFee:
        return await asyncio.to_thread(self.sync.fees, coin, affiliate)

    async def convert(self, coin: str, amount: Amount, fiat_currency: str) -> Conversion:
        return await asyncio.to_thread(self.sync.convert, coin, amount, fiat_currency)

    async def create_wallet(
        self, coin: str, payout_wallet: str, callback_url: str, pending: bool = False, confirmations: Optional[int] = None
    ) -> CryptoWallet:
        return await asyncio.to_thread(self.sync.create_wallet, coin, payout_wallet, callback_url, pending, confirmations)

    async def create_affiliate_wallet(
        self,
        coin: str,
        payout_wallet: str,
        callback_url: str,
        affiliate_wallet: str,
        affiliate_fee: Optional[Amount] = None,
        merchant_fee: Optional[Amount] = None,
        pending: bool = False,
        confirmations: Optional[int] = None,
    ) -> CryptoWallet:
        return await asyncio.to_thread(
            self.sync.create_affiliate_wallet, coin, payout_wallet, callback_url, affiliate_wallet, affiliate_fee, merchant_fee, pending, confirmations
        )

    async def create_mass_payout_wallet(
        self, coin: str, callback_url: str, shares: Mapping[str, Amount], pending: bool = False, confirmations: Optional[int] = None
    ) -> CryptoWallet:
        return await asyncio.to_thread(self.sync.create_mass_payout_wallet, coin, callback_url, shares, pending, confirmations)

    async def mass_payout_fees(self, coin: str, wallet_count: int) -> NetworkFee:
        return await asyncio.to_thread(self.sync.mass_payout_fees, coin, wallet_count)

    async def qr_code(self, coin: str, address: str, amount: Optional[Amount] = None) -> QrCode:
        return await asyncio.to_thread(self.sync.qr_code, coin, address, amount)

    async def create_hosted_wallet(self, wallets: Mapping[str, str], fiat_amount: Amount, fiat_currency: str, callback_url: str) -> HostedWallet:
        return await asyncio.to_thread(self.sync.create_hosted_wallet, wallets, fiat_amount, fiat_currency, callback_url)

    def hosted_payment_url(self, wallet: Union[HostedWallet, str], add_fees: bool = False, branding: Optional[Mapping[str, str]] = None) -> str:
        """Builds the link locally: not a coroutine."""
        return self.sync.hosted_payment_url(wallet, add_fees=add_fees, branding=branding)

    async def payment_status(self, ipn_token: str, coin: str) -> CryptoPaymentStatus:
        return await asyncio.to_thread(self.sync.payment_status, ipn_token, coin)

    async def swap_coins(self) -> List[str]:
        return await asyncio.to_thread(self.sync.swap_coins)

    async def create_swap(
        self,
        from_coin: str,
        to_coin: str,
        to_wallet: str,
        amount: Amount,
        callback_url: str,
        affiliate_wallet: Optional[str] = None,
        affiliate_fee: Optional[Amount] = None,
    ) -> Dict[str, Any]:
        return await asyncio.to_thread(self.sync.create_swap, from_coin, to_coin, to_wallet, amount, callback_url, affiliate_wallet, affiliate_fee)

    async def swap_status(self, exchange_id: str) -> Dict[str, Any]:
        return await asyncio.to_thread(self.sync.swap_status, exchange_id)


class AsyncCallbackVerifier:
    """Awaitable version of CallbackVerifier (a key resolver may do network I/O)."""

    def __init__(self, sync: CallbackVerifier) -> None:
        self.sync = sync

    def add_key(self, key_id: str, pem: str) -> "AsyncCallbackVerifier":
        self.sync.add_key(key_id, pem)
        return self

    async def verify(
        self, registered_callback_url: str, raw_query: Optional[Union[str, bytes]], signature: Optional[str], key_id: Optional[str] = None
    ) -> VerificationResult:
        return await asyncio.to_thread(self.sync.verify, registered_callback_url, raw_query, signature, key_id)

    async def verify_request(self, registered_callback_url: str, request: Any) -> VerificationResult:
        return await asyncio.to_thread(self.sync.verify_request, registered_callback_url, request)


class AsyncPayGate:
    """The PayGate client for asyncio code. Takes the same arguments as PayGate."""

    def __init__(self, api_domain: str, checkout_domain: Optional[str] = None, **options: Any) -> None:
        self.sync = PayGate(api_domain, checkout_domain, **options)
        self.api_domain = self.sync.api_domain
        self.checkout_domain = self.sync.checkout_domain
        self.card = AsyncCardApi(self.sync.card)
        self.crypto = AsyncCryptoApi(self.sync.crypto)
        self.callbacks = AsyncCallbackVerifier(self.sync.callbacks)

    def __repr__(self) -> str:
        return f"AsyncPayGate(api_domain={self.api_domain!r}, checkout_domain={self.checkout_domain!r})"
