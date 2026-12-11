"""A callback endpoint with nothing but the standard library (wsgiref).

    PAYGATE_API_DOMAIN=api-….paygate.to PAYGATE_CALLBACK_SECRET=... PAYGATE_SITE_URL=https://shop.example \
        python examples/wsgi_callback.py
"""

import os
from wsgiref.simple_server import make_server

from paygate_to import CallbackData, CallbackToken, PayGate

paygate = PayGate(os.environ["PAYGATE_API_DOMAIN"])
tokens = CallbackToken(os.environ["PAYGATE_CALLBACK_SECRET"])
CALLBACK_URL = os.environ["PAYGATE_SITE_URL"].rstrip("/") + "/paygate/callback"
credited = set()  # use your database


def app(environ, start_response):
    def reply(status, text):
        start_response(status, [("Content-Type", "text/plain")])
        return [text.encode()]

    if environ.get("PATH_INFO") != "/paygate/callback":
        return reply("404 Not Found", "not found")
    try:
        result = paygate.callbacks.verify_request(CALLBACK_URL, environ)  # raw QUERY_STRING + X-PayGate-* headers
        data = CallbackData.from_request(environ)
        if not result.valid or not tokens.verify(data.get("order"), data.get("token")):
            return reply("403 Forbidden", "forbidden")
        if not data.pending and data.txid_in not in credited:
            credited.add(data.txid_in)
            # Before shipping, compare data.coin and data.value_coin with the order (see flask_shop.py).
            print(f"Order {data.get('order')}: received {data.value_coin} {data.coin}")
        return reply("200 OK", "ok")
    except Exception as error:  # noqa: BLE001
        print(error)
        return reply("500 Internal Server Error", "error")  # not "ok": PayGate.to will call again


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "3001"))
    print(f"Callbacks on http://0.0.0.0:{port}/paygate/callback")
    make_server("", port, app).serve_forever()
