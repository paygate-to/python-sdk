# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-11

### Added
- First release of the Python SDK, with the same features as the PHP and Node.js SDKs.
- Card payments: wallets, affiliate, sub-affiliate and mass payout wallets, payment links for the
  hosted multi-provider page or one provider, provider list, USD conversion and payment status.
- Crypto payments: coin list, prices, fees, conversion, wallets with pending notices and
  confirmations, QR codes (`QrCode.png` as bytes for bots), the hosted multi-coin page, payment
  status and swaps. Native XRP with destination tags and X-addresses.
- Signed callbacks: RSA-SHA256 verification against the bundled `v1` key, with a key resolver for
  future keys; `verify_request()` reads the raw query string from Flask, Django, FastAPI/Starlette,
  aiohttp, Tornado, a WSGI environ, an ASGI scope or a dict. `CallbackData` decodes the payment data
  and computes payouts exactly. `CallbackToken` matches the PHP and Node SDKs' tokens.
- `AsyncPayGate` for asyncio code (bots, async web apps).
- No dependencies: requests go through the standard library (proxies from the environment,
  redirects never followed), or through your own `transport`.
