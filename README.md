# PayGate.to Python SDK

Accept card and crypto payments in Python without KYC, with every payment forwarded instantly to your own wallet.

- **Cards**: Visa, Mastercard, Apple Pay, Google Pay and more through the hosted checkout. You receive USDC on Polygon.
- **Crypto**: Bitcoin, Ethereum, USDT, USDC, Solana, Litecoin, XRP and many more in your own app with a QR code, or on the hosted multi-coin page, which also takes Monero, Zcash and TON.
- **Callbacks**: PayGate.to's RSA signature is checked against the bundled public key. Payout amounts are decoded exactly.
- **White label**: you can use your own checkout domain, logo and colours, earn affiliate commissions, and split payouts across up to 19 wallets.

Python 3.9 or newer. No dependencies, fully typed, with a blocking client (`PayGate`) and an asyncio client (`AsyncPayGate`) for bots and async web apps.

Building a Telegram or Discord bot? See [paygate-telegram](https://github.com/paygate-to/telegram-payment-bots) and [paygate-discord](https://github.com/paygate-to/discord-payment-bots), which are built on this SDK.

## Contents

- [Install](#install)
- [Card payments](#card-payments)
- [Crypto payments in your app](#crypto-payments-in-your-app)
- [Hosted multi-coin page](#hosted-multi-coin-page)
- [Handling the callback](#handling-the-callback)
- [asyncio](#asyncio)
- [White label, affiliates and split payouts](#white-label-affiliates-and-split-payouts)
- [Coin data, conversion and status](#coin-data-conversion-and-status)
- [Configuration](#configuration)
- [Errors](#errors)
- [Examples](#examples)
- [Testing](#testing)
- [Security notes](#security-notes)
- [API reference](#api-reference)

## Install

```bash
pip install paygate-to
```

```python
from paygate_to import PayGate

paygate = PayGate(
    api_domain="api-yourshop-1a2b3c4d5e6f7a8b9c0d1e2f.paygate.to",  # required: your dedicated endpoint or own API domain
    checkout_domain="checkout.yourshop.com",                         # your own domain, for hosted payment pages
)
```

The package is `paygate-to` on PyPI and is imported as `paygate_to`.

`api_domain` is required. Get your free DDoS-protected dedicated endpoint from the [custom domain guide](https://paygate.to/white-label-api-custom-domain-guide/#dedicated-endpoint), or use your own API domain. The shared `api.paygate.to` no longer accepts requests, and PayGate addresses such as `checkout.paygate.to` are not accepted as `checkout_domain`.

`checkout_domain` is your own domain for hosted payment pages. No domain name? Use the free `workers.dev` address of a Cloudflare worker, for example `paygate-api.your-subdomain.workers.dev` ([no-domain setup](https://paygate.to/white-label-api-custom-domain-guide/#no-domain)).

## Card payments

There are three steps for each order:
1. Create a wallet tied to the order's callback URL.
2. Send the customer to the payment link.
3. Credit the order when the signed callback arrives.

```python
import os
from paygate_to import CallbackToken

tokens = CallbackToken(os.environ["PAYGATE_CALLBACK_SECRET"])   # 64 random hex chars, kept on your server

# Your callback URL. It carries the order id and a token so the id cannot be swapped.
callback = tokens.callback_url("https://shop.example/paygate/callback", {"order": order.id})

wallet = paygate.card.create_wallet("0xYourPolygonUsdcWallet", callback)

# What you expect to receive, in USD: the callback compares the amount that arrived with this.
order.expected_usd = paygate.card.convert_to_usd(order.total, "EUR").value

return redirect(paygate.card.payment_url(wallet, order.total, order.email, "EUR"))
```

The customer can see the amount in the payment link, so always compare what arrives with what you expect (see [Handling the callback](#handling-the-callback)).

`payment_url()` opens the hosted page, which lists the providers available for the customer's country, amount and currency. You can send the customer straight to one provider instead. `providers()` lists the providers, with their status, fees and minimum order:

```python
for provider in paygate.card.providers():
    if provider.active:
        print(provider.id, provider.name, provider.fees, provider.minimum_amount, provider.minimum_currency)

paygate.card.payment_url(wallet, "49.90", "buyer@example.com", "USD", provider="stripe")
```

The same callback URL always returns the same wallet, so rebuilding the link for an order is safe. Store `wallet.ipn_token` if you want to use `payment_status()` later.

## Crypto payments in your app

```python
wallet = paygate.crypto.create_wallet("btc", "bc1qYourBitcoinWallet", callback)
quote = paygate.crypto.convert("btc", order.total, "USD")          # Conversion(value='0.00041512', exchange_rate=…)
qr = paygate.crypto.qr_code("btc", wallet.address_in, quote.value)

# Show these to the customer (escape them like any other value you put in HTML)
render("pay.html", address=wallet.address_in, amount=quote.value, qr=qr.data_uri)
```

`qr.png` is the image as bytes, ready to send as a photo or file; `qr.payment_uri` is the `bitcoin:…?amount=…` link wallet apps open.

Coins are written as `btc`, `erc20_usdc` or `erc20/usdc`; all three forms work. Use a payout wallet on the coin's network, for example an EVM address for ERC20, BEP20 and Polygon tokens.

Native XRP on the XRP Ledger is `xrp` (`bep20_xrp` is XRP on BNB Smart Chain). Its payout wallet can be a classic address (`r…`), a classic address with a destination tag (`r…?dt=777`) or an X-address. The customer pays `address_in` and never needs a tag.

Wallet options:

```python
paygate.crypto.create_wallet(
    "ltc", my_ltc_wallet, callback,
    pending=True,       # also send a callback (pending=1) when the transaction is first seen
    confirmations=3,    # confirmations required before the confirmed callback
)
```

## Hosted multi-coin page

The customer picks a coin on the hosted page. Pass one wallet for each network you accept (`HOSTED_NETWORKS`: `evm`, `btc`, `bitcoincash`, `ltc`, `doge`, `solana`, `trc20`, `xmr`, `zec`, `ton`, `xrp`).

```python
hosted = paygate.crypto.create_hosted_wallet(
    {
        "btc": "bc1qYourBitcoinWallet",
        "evm": "0xYourEvmWallet",          # ETH, USDT, USDC… on ERC20, BEP20, Polygon, Arbitrum, Base…
        "solana": "YourSolanaWallet",
    },
    order.total, "USD", callback,
)

return redirect(paygate.crypto.hosted_payment_url(
    hosted,
    add_fees=True,                         # the customer pays the network fee
    branding={"theme": "#7c3aed"},         # hex codes or CSS colour names
))
```

## Handling the callback

When a payment arrives, PayGate.to requests your callback URL with your parameters plus the payment data. The request is signed. Check the signature first, and reject the request if the check fails:

```python
from decimal import Decimal
from paygate_to import CallbackData, coin_id

CALLBACK_URL = "https://shop.example/paygate/callback"   # as registered

@app.get("/paygate/callback")
def paygate_callback():
    result = paygate.callbacks.verify_request(CALLBACK_URL, request)
    if not result.valid:
        return "forbidden", 403                     # result.reason says why, e.g. signature_mismatch

    data = CallbackData.from_request(request)
    if not tokens.verify(data.get("order"), data.get("token")):
        return "forbidden", 403

    if data.pending:
        return "ok"                                  # seen, not yet confirmed: do not ship

    order = find_order(data.get("order"))
    if order.has_transaction(data.txid_in):
        return "ok"                                  # callbacks can repeat: credit each payment once

    order.add_payment(data.txid_in, data.coin, Decimal(data.value_coin))

    # Release the goods only when the right coin and enough of it arrived. Card payments arrive in
    # USDC after the provider's fee: the official plugins accept 60% of the USD total or more.
    if order.method == "card":
        paid = order.received_total() >= Decimal("0.6") * Decimal(order.expected_usd)
    else:
        paid = coin_id(data.coin) == coin_id(order.coin) and order.received_total() >= Decimal("0.98") * Decimal(order.expected_coin)
    order.set_status("paid" if paid else "underpaid")
    return "ok"
```

Each check matters:

- **Signature**: proves PayGate.to sent the request and that nothing in it was changed.
- **Token**: the callback URL is chosen when the wallet is created, so anyone can create a wallet whose callback names one of your orders and pay it a few cents. The token proves your server issued that order reference. Without tokens, compare `data.address_in` with the order's deposit address (`wallet.polygon_address_in` for cards, `wallet.address_in` for crypto); the hosted page has no address in advance, so use tokens there.
- **Transaction id**: callbacks are repeated until you answer `ok`.
- **Coin and amount**: the payment link is visible to the customer, and any token can be sent to a crypto address.
- **Payout address**: callback URLs end up in web server logs. With a leaked URL, someone could create a wallet that pays *them* and still call your callback. `data.payout_for("0xYourWallet")` returns what reached your wallet (None if nothing did). Expect it to be at least 90% of the amount forwarded. PayGate.to reports an XRP payout as `r…?dt=TAG` (or `r…` without a tag), also when you gave an X-address; `payout_for()` accepts your wallet in any of these forms.

Pass `verify_request()` the callback URL you registered, as a constant in your code. Only its scheme, host and path are used. The signed string is that URL followed by the query string exactly as it arrived, so the SDK reads the raw query string and never rebuilds it: one changed byte invalidates the signature. `verify_request()` and `CallbackData.from_request()` understand Flask, Django, FastAPI and Starlette, aiohttp, Tornado, Quart, a WSGI environ or ASGI scope, and a dict `{"url": "/cb?…", "headers": {…}}`. Don't rebuild the query from `request.args` or `urlencode()`. With anything else, call `verify()` with the raw query string:

```python
result = paygate.callbacks.verify(CALLBACK_URL, raw_query_string, signature_header, key_id_header)
```

Never use PayGate.to's parameter names (`PAYGATE_PARAMS`: `value_coin`, `coin`, `txid_in`, `txid_out`, `address_in`, `value_forwarded_coin`, `address_out`, `pending`) in your callback URL; the SDK refuses them. If a name appears twice, `CallbackData` uses the last value, which is PayGate.to's.

### Payment data

| Property | Value |
|---|---|
| `value_coin` | Amount received. Card payments arrive in USDC (or USDT) on Polygon, after the provider's fee. Crypto payments are in the coin that was paid. |
| `coin` | `polygon_usdc`, `btc`, `erc20_usdt`… |
| `txid_in` | Transaction that paid the order's address. Use it to credit each payment once. |
| `txid_out` | Transaction that forwarded the funds to you. |
| `address_in` | The order's deposit address. |
| `value_forwarded_coin` | Total forwarded to you and to any affiliates. |
| `address_out` | Share received by each payout address, e.g. `{"0xYou": "0.925"}`. |
| `payouts(scale=None)` | Exact amount sent to each address (share × forwarded), computed without floating point. Pass a scale to round half up. |
| `pending` | True for an unconfirmed crypto notice. |
| `get("order")` | Any of your own parameters. |

Amounts are strings, so they keep their full precision: use `Decimal(data.value_coin)` for arithmetic.

### Key rotation

The published key is bundled under the id `v1`. If PayGate.to introduces a new key, you can supply it without upgrading the SDK:

```python
from pathlib import Path

def key_resolver(key_id):
    path = Path(f"./keys/paygate_callback_public_{key_id}.pem")
    return path.read_text() if path.is_file() else None

paygate = PayGate(os.environ["PAYGATE_API_DOMAIN"], key_resolver=key_resolver)
```

Concurrent lookups for one key id share a call. An id the resolver doesn't know is asked again after 10 minutes, so a forged key id can't block a real key published later.

## asyncio

`AsyncPayGate` takes the same arguments. Calls that reach the network are coroutines; building a link is not:

```python
from paygate_to import AsyncPayGate

paygate = AsyncPayGate(os.environ["PAYGATE_API_DOMAIN"], "checkout.yourshop.com")

wallet = await paygate.card.create_wallet("0xYourPolygonUsdcWallet", callback)
url = paygate.card.payment_url(wallet, "9.99", email, "USD")          # no await

result = await paygate.callbacks.verify_request(CALLBACK_URL, request)  # FastAPI, aiohttp…
```

Each request runs in a worker thread (`asyncio.to_thread`), so the event loop is never blocked. `paygate.sync` is the blocking client behind it.

## White label, affiliates and split payouts

```python
# Use your own checkout domain and branding (hosted pages)
paygate = PayGate("api-yourshop-1a2b3c4d5e6f7a8b9c0d1e2f.paygate.to", "pay.yourshop.com")
paygate.card.payment_url(wallet, "25", email, "USD",
    branding={"logo": "https://yourshop.com/logo.png", "background": "#ffffff", "theme": "#7c3aed", "button": "#111827"})

# Earn a commission on a merchant's sales: shares must add up to 0.99 (PayGate.to keeps 1%)
paygate.card.create_affiliate_wallet(merchant_wallet, callback, your_wallet, affiliate_fee=0.02, merchant_fee=0.97)
paygate.crypto.create_affiliate_wallet("trc20_usdt", merchant_wallet, callback, your_wallet, affiliate_fee=0.02, merchant_fee=0.97)

# Split each payment across up to 19 wallets
paygate.card.create_mass_payout_wallet(callback, {"0xPartnerA": 0.5, "0xPartnerB": 0.49})
```

Without fees, `create_affiliate_wallet()` gives the affiliate the default commission. `create_sub_affiliate_wallet()` adds a third wallet.

## Coin data, conversion and status

```python
paygate.crypto.coins()                      # {"btc": Coin, "erc20_usdc": Coin, …} with name, logo, minimum
paygate.crypto.info("erc20_usdc")           # CoinInfo(coin='USD Coin', minimum='…', prices={'USD': '1.00', …})
paygate.crypto.price("btc", "EUR")          # '51756.00'
paygate.crypto.fees("btc")                  # estimated network fee, in BTC and in fiat
paygate.crypto.convert("sol_sol", "20", "GBP")

paygate.card.convert_to_usd("49.90", "EUR")

# Occasional checks only. These endpoints are rate limited, so update orders from the callback.
paygate.card.payment_status(ipn_token)                  # CardPaymentStatus(status='paid', paid=True, …)
paygate.crypto.payment_status(ipn_token, "bep20_usdt")
```

Amounts are returned as plain decimal strings (`'0.00001'`, never `1e-05`), so they keep their full precision. Amounts you pass can be `str`, `int`, `float` or `Decimal`; floats are rounded to 8 decimals.

## Configuration

```python
PayGate(
    "api-yourshop-1a2b3c4d5e6f7a8b9c0d1e2f.paygate.to",  # required: dedicated endpoint or own API domain
    "checkout.yourshop.com",                              # your own domain; required for hosted payment URLs
    timeout=30,                     # seconds
    retries=1,                      # extra attempts for GET on network errors; POST and create_swap() are never retried
    user_agent="my-shop/2.0",
    transport=my_transport,         # see below; default: the standard library, with proxies from the environment
    callback_keys={"v1": pem},      # see Key rotation; default: the bundled "v1" key
    key_resolver=key_resolver,
)
```

Options are keyword arguments, so a misspelled option fails loudly instead of being ignored. Redirects are never followed.

A transport is any callable `(method, url, headers, body, timeout) -> (status, text)`. It raises `TimeoutError` on a timeout and any other exception when the request doesn't complete. With `requests`:

```python
import requests

session = requests.Session()

def transport(method, url, headers, body, timeout):
    try:
        response = session.request(method, url, headers=headers, data=body, timeout=timeout, allow_redirects=False)
    except requests.Timeout as error:
        raise TimeoutError(str(error)) from error
    return response.status_code, response.text

paygate = PayGate(api_domain, transport=transport)
```

## Errors

Every SDK error extends `PayGateError`:

| Error | When |
|---|---|
| `InvalidArgumentError` | Your input was rejected before any request. Examples: a callback without an order parameter, fee shares that don't add up to 0.99, or a bad currency code. It is also a `ValueError`. |
| `ApiError` | PayGate.to answered with an error, a non-2xx status or a body that isn't a JSON object. See `status_code` and `response_body`. |
| `TransportError` | The request never completed (DNS, TLS, timeout). The original exception is in `cause`. |

```python
from paygate_to import PayGateError

try:
    paygate.card.create_wallet(payout_wallet, callback)
except PayGateError as error:
    log.error(str(error))   # query strings are never included
```

## Examples

| File | What it does |
|---|---|
| `examples/flask_shop.py` | A small Flask shop: card, in-app crypto and hosted checkouts, and a callback handler that checks the signature, token, repeats, pending notices, coin and amount. |
| `examples/wsgi_callback.py` | A callback endpoint with only the standard library. |
| `examples/list_coins.py` | Prints every coin with its minimum. |

```bash
pip install paygate-to flask
export PAYGATE_API_DOMAIN=api-yourshop-….paygate.to PAYGATE_CHECKOUT_DOMAIN=checkout.yourshop.com
export PAYGATE_USDC_WALLET=0x… PAYGATE_BTC_WALLET=bc1q… PAYGATE_EVM_WALLET=0x…
export PAYGATE_CALLBACK_SECRET=$(python -c "import secrets; print(secrets.token_hex(32))")
export PAYGATE_SITE_URL=https://your-public-url
python examples/flask_shop.py
```

Callbacks need a public URL, so the example must be served from a public address. Running it only on localhost is not enough.

## Testing

```bash
pip install -e ".[test]"
pytest tests/unit                                   # no network
PAYGATE_INTEGRATION=1 PAYGATE_API_DOMAIN=api-yourshop-….paygate.to pytest tests/integration   # live API, through your endpoint
```

The integration tests also create wallets when `PAYGATE_TEST_EVM_WALLET` is set (nothing is charged), and open the payment links on your checkout when `PAYGATE_CHECKOUT_DOMAIN` is set too.

In your own tests, pass a fake `transport` to `PayGate`; `tests/conftest.py` shows how. To test your callback handler, create a `CallbackVerifier` with your own test key pair (`CallbackVerifier({"v1": test_public_pem})`) and sign the URL with RSA-SHA256 (PKCS#1 v1.5), for example with the `cryptography` package.

## Security notes

- Always verify the signature, and answer 403 when it fails. A callback that has not been verified proves nothing; the `User-Agent` header can be set by anyone.
- Keep `PAYGATE_CALLBACK_SECRET` on your server only. It stops a valid payment for one order from being replayed against another.
- Credit each `txid_in` once. Callbacks are retried and can arrive more than once.
- Compare the coin and the amount received with the order before releasing goods. Customers can see and edit the card payment link.
- Never use PayGate.to's parameter names in your callback URL.
- Use a self-custodial wallet you control for payouts.

## API reference

**`PayGate`** (and **`AsyncPayGate`**): `card`, `crypto`, `callbacks`, `api_domain`, `checkout_domain`

**`paygate.card`** (`CardApi`)
- Wallets: `create_wallet(payout_wallet, callback_url)`, `create_affiliate_wallet(payout_wallet, callback_url, affiliate_wallet, affiliate_fee=None, merchant_fee=None)`, `create_sub_affiliate_wallet(…)`, `create_mass_payout_wallet(callback_url, shares)`
- Payment link: `payment_url(wallet, amount, email, currency, provider=None, branding=None)`
- Data: `providers()`, `convert_to_usd(amount, from_currency)`, `payment_status(ipn_token)`

**`paygate.crypto`** (`CryptoApi`)
- Coin data: `coins(affiliate=False)`, `info(coin, affiliate=False)`, `price(coin, fiat)`, `fees(coin, affiliate=False)`, `convert(coin, amount, fiat)`
- Wallets: `create_wallet(coin, payout_wallet, callback_url, pending=False, confirmations=None)`, `create_affiliate_wallet(…)`, `create_mass_payout_wallet(…)`, `mass_payout_fees(coin, count)`
- Display: `qr_code(coin, address, amount=None)`
- Hosted page: `create_hosted_wallet(wallets, fiat_amount, fiat_currency, callback_url)`, `hosted_payment_url(wallet, add_fees=False, branding=None)`
- Status and swaps: `payment_status(ipn_token, coin)`, `swap_coins()`, `create_swap(from_coin, to_coin, to_wallet, amount, callback_url, affiliate_wallet=None, affiliate_fee=None)`, `swap_status(exchange_id)`

**Callbacks**
- `CallbackVerifier`: `verify()`, `verify_request()`, `add_key()`
- `CallbackData`: see the payment data table above
- `CallbackToken`: `callback_url()`, `sign()`, `verify()`. Its tokens match the PHP and Node SDKs' for the same secret.
- Helpers: `coin_id()`, `coin_path()`, `raw_query_from()`, `header_from()`, `callback_base()`, `xrp_payout_form()`, `decode_xrp_x_address()`, `PAYGATE_PARAMS`, `HOSTED_NETWORKS`

The API is documented at <https://paygate.to/docs/payment-gateway-api/> (cards) and <https://paygate.to/docs/crypto-payment-api/> (crypto).

## License

MIT. See [LICENSE](LICENSE).
