"""Place a market order on a DEMO account and check the broker's answer.

MTAPI_KEY=... MTAPI_ID=... python examples/place_order.py EURUSD 0.01
"""

import os
import sys

from metatraderapi import MetaTraderAPI, Operation, Timeout, describe_retcode, is_filled, new_client_order_id

api = MetaTraderAPI(os.environ["MTAPI_KEY"], os.environ["MTAPI_ID"])
symbol, lots = sys.argv[1], float(sys.argv[2])

if symbol not in api.symbol_list():
    sys.exit(f"{symbol} is not a symbol of this account: use the broker's exact name")

client_order_id = new_client_order_id()  # keep it: a resend with the same id never opens a second order
try:
    order = api.order_send(symbol, Operation.BUY, lots, expert_id=4242, client_order_id=client_order_id)
except Timeout:
    # The order may have been executed. Look before doing anything else.
    mine = [o for o in api.opened_orders() if o.get("expertId") == 4242]
    sys.exit(f"timeout: check these before sending again: {mine}")

if is_filled(order):
    print("filled", order["ticket"], order["openPrice"])
else:
    print("refused:", order.get("state"), describe_retcode(order.get("state")))
