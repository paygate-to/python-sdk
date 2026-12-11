"""Prints every supported coin with its minimum, and the BTC price.

    PAYGATE_API_DOMAIN=api-….paygate.to python examples/list_coins.py [EUR]
"""

import os
import sys

from paygate_to import PayGate

fiat = (sys.argv[1] if len(sys.argv) > 1 else "USD").upper()
paygate = PayGate(os.environ["PAYGATE_API_DOMAIN"])

for coin in paygate.crypto.coins().values():
    print(f"{coin.id:<24} {coin.label:<28} min {coin.minimum}")
print(f"\n1 BTC = {paygate.crypto.price('btc', fiat)} {fiat}")
