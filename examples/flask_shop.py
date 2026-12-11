"""A small Flask shop taking card, crypto and hosted multi-coin payments with PayGate.to.

Settings come from environment variables, so nothing secret is written in the file:
  PAYGATE_USDC_WALLET      your USDC (Polygon) wallet for card payouts, 0x...
  PAYGATE_BTC_WALLET       your Bitcoin wallet
  PAYGATE_EVM_WALLET       your EVM wallet: ETH, USDT and USDC on ERC20, BEP20, Polygon...
  PAYGATE_CALLBACK_SECRET  python -c "import secrets; print(secrets.token_hex(32))"
  PAYGATE_SITE_URL         public URL of this server, e.g. https://shop.example
  PAYGATE_API_DOMAIN       required: your dedicated API endpoint (api-….paygate.to) or your own API domain
  PAYGATE_CHECKOUT_DOMAIN  your own checkout domain, required for the hosted payment pages
  PORT                     default 3000

    pip install paygate-to flask && python examples/flask_shop.py
"""

import os
import re
import secrets
import threading
from decimal import Decimal
from html import escape

from flask import Flask, abort, jsonify, redirect, request

from paygate_to import CallbackData, CallbackToken, PayGate, PayGateError, coin_id


def env(name):
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"Set the {name} environment variable.")
    return value


paygate = PayGate(env("PAYGATE_API_DOMAIN"), os.environ.get("PAYGATE_CHECKOUT_DOMAIN") or None)
tokens = CallbackToken(env("PAYGATE_CALLBACK_SECRET"))
SITE_URL = env("PAYGATE_SITE_URL").rstrip("/")

# The registered callback URL. Keep it a constant: signatures are checked against it.
CALLBACK_URL = f"{SITE_URL}/paygate/callback"

# Orders live in memory here. Use your database in production.
orders = {}
lock = threading.Lock()


def new_order(**fields):
    order_id = secrets.token_hex(6)
    orders[order_id] = {"status": "pending", "txids": [], "received": {}, "payments": [], **fields}
    return order_id


# Your payout wallet for a coin: Bitcoin for btc, the EVM wallet for ETH and EVM tokens.
EVM_CHAINS = {"eth", "erc20", "bep20", "polygon", "arbitrum", "base", "optimism", "avax-c", "linea", "monad"}


def payout_wallet_for(coin):
    if coin == "btc":
        return os.environ.get("PAYGATE_BTC_WALLET")
    if coin.split("_")[0] in EVM_CHAINS:
        return os.environ.get("PAYGATE_EVM_WALLET")
    return None  # add your wallets for other networks (ltc, sol, trc20...) here


def record_payment(order, unit, value, expected, tolerance):
    """Payments in the same unit add up, a paid order stays paid, and the order is paid once the
    total reaches tolerance × expected."""
    order["received"][unit] = order["received"].get(unit, Decimal(0)) + Decimal(value)
    if order["status"] != "paid":
        order["status"] = "paid" if order["received"][unit] >= Decimal(expected) * tolerance else "underpaid"


app = Flask(__name__)


@app.errorhandler(PayGateError)
def payment_failed(error):
    app.logger.error(str(error))  # query strings are never included
    return "Payment could not be started: " + str(error), 502


@app.get("/checkout/card")
def card_checkout():
    # In a real shop these come from the order, never from the query string.
    amount = request.args.get("amount", "49.90")
    currency = request.args.get("currency", "USD")
    email = request.args.get("email", "buyer@example.com")

    # What you expect in USDC: the payment link is visible to the customer, so the callback
    # compares what actually arrived with this.
    expected_usd = paygate.card.convert_to_usd(amount, currency).value
    order_id = new_order(method="card", amount=amount, currency=currency, expected_usd=expected_usd)
    wallet = paygate.card.create_wallet(env("PAYGATE_USDC_WALLET"), tokens.callback_url(CALLBACK_URL, {"order": order_id}))
    orders[order_id]["ipn_token"] = wallet.ipn_token

    # Hosted page listing the providers that work for the customer. Add provider="stripe" to skip the list.
    return redirect(paygate.card.payment_url(wallet, amount, email, currency), 303)


@app.get("/checkout/crypto")
def crypto_checkout():
    coin = coin_id(request.args.get("coin", "btc"))
    amount = request.args.get("amount", "25")
    currency = request.args.get("currency", "USD").upper()
    payout = payout_wallet_for(coin)
    if not payout:
        return f"No payout wallet is configured for {escape(coin)}.", 400

    quote = paygate.crypto.convert(coin, amount, currency)
    order_id = new_order(method="crypto", coin=coin, amount=amount, currency=currency, expected_coin=quote.value)
    wallet = paygate.crypto.create_wallet(coin, payout, tokens.callback_url(CALLBACK_URL, {"order": order_id}))
    qr = paygate.crypto.qr_code(coin, wallet.address_in, quote.value)
    orders[order_id]["address_in"] = wallet.address_in

    return f"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Pay order {escape(order_id)}</title>
<main style="font-family:system-ui,sans-serif;max-width:28rem;margin:2rem auto;padding:0 1rem">
  <h1>Order {escape(order_id)}</h1>
  <p>Send exactly <strong>{escape(quote.value)} {escape(coin.upper())}</strong> ({escape(amount)} {escape(currency)}) to:</p>
  <p><code style="word-break:break-all">{escape(wallet.address_in)}</code></p>
  <img src="{escape(qr.data_uri)}" width="240" height="240" alt="QR code of the payment address">
  <p><small>Your order updates automatically once the payment is confirmed.</small></p>
</main>"""


@app.get("/checkout/hosted")
def hosted_checkout():
    amount = request.args.get("amount", "25")
    currency = request.args.get("currency", "USD").upper()
    order_id = new_order(method="hosted", amount=amount, currency=currency)
    hosted = paygate.crypto.create_hosted_wallet(
        {"btc": os.environ.get("PAYGATE_BTC_WALLET"), "evm": os.environ.get("PAYGATE_EVM_WALLET")},
        amount,
        currency,
        tokens.callback_url(CALLBACK_URL, {"order": order_id}),
    )
    # add_fees: the customer also pays the network fee. Colours are hex codes or CSS names.
    return redirect(paygate.crypto.hosted_payment_url(hosted, add_fees=True, branding={"theme": "#7c3aed"}), 303)


@app.get("/paygate/callback")
def paygate_callback():
    # 1. Signature over the registered callback URL + the raw query string (request.query_string).
    result = paygate.callbacks.verify_request(CALLBACK_URL, request)
    if not result.valid:
        app.logger.warning("PayGate callback rejected: %s", result.reason)
        return "invalid signature", 403

    # 2. The order id must carry the token this server issued, so a payment cannot be credited to another order.
    data = CallbackData.from_request(request)
    order_id = data.get("order")
    if not tokens.verify(order_id, data.get(tokens.param)):
        return "invalid order token", 403
    order = orders.get(order_id)
    if order is None:
        return "unknown order", 404

    with lock:
        # Wallets created with pending=True first send an unconfirmed notice.
        if data.pending:
            if order["status"] == "pending":
                order["status"] = "confirming"
            return "ok"

        # 3. Callbacks can repeat: credit each payment once.
        txid = data.txid_in
        if txid in order["txids"]:
            return "ok"

        # 4. Coin and amount.
        coin = coin_id(data.coin or "")
        stablecoin = re.search(r"_(usdc|usdt)$", coin) is not None
        if order["method"] == "card" and not stablecoin:
            # Card payments arrive in USDC or USDT; anything else was sent to the address directly.
            if order["status"] != "paid":
                order["status"] = "wrong_coin"
        elif order["method"] == "card":
            # USDC (or USDT) after the provider's fee. 0.60 tolerates high provider fees while catching a
            # customer who edited the amount in the payment link (the official plugins use the same default).
            record_payment(order, "usd", data.value_coin, order["expected_usd"], Decimal("0.6"))
        elif order["method"] == "crypto" and coin != order["coin"]:
            # A different token was sent to the address: forwarded to you, but not what was asked for.
            if order["status"] != "paid":
                order["status"] = "wrong_coin"
        elif order["method"] == "crypto":
            record_payment(order, coin, data.value_coin, order["expected_coin"], Decimal("0.98"))
        else:
            # Hosted page: the customer chose the coin, so price the order in that coin now.
            try:
                expected = paygate.crypto.convert(coin, order["amount"], order["currency"]).value
            except PayGateError:
                return "price unavailable", 503  # not "ok": PayGate.to will call again
            record_payment(order, coin, data.value_coin, expected, Decimal("0.95"))
        order["txids"].append(txid)
        order["payments"].append({"txid": txid, "coin": coin, "value": data.value_coin})
    return "ok"


@app.get("/orders/<order_id>")
def order_status(order_id):
    """Order status, for this demo only."""
    order = orders.get(order_id) or abort(404)
    visible = {k: (str(v) if isinstance(v, Decimal) else v) for k, v in order.items() if k != "ipn_token"}
    visible["received"] = {k: str(v) for k, v in order["received"].items()}
    return jsonify(visible)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "3000"))
    print(f"Shop on http://localhost:{port} (callbacks to {CALLBACK_URL})")
    app.run(port=port)
