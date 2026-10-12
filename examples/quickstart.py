"""Account summary, symbols, a quote and the open positions. Read-only.

MTAPI_KEY=mt5api_... MTAPI_ID=<account id> python examples/quickstart.py
"""

import os

from metatraderapi import MetaTraderAPI

api = MetaTraderAPI(os.environ["MTAPI_KEY"], os.environ["MTAPI_ID"])

print("ping:", api.ping())
summary = api.account_summary()
print(f"equity {summary['equity']} {summary['currency']} (synced: {summary['synced']})")

symbols = api.symbol_list()
print(f"{len(symbols)} symbols, first: {symbols[0]}")
print("quote:", api.get_quote(symbols[0]))
print("open positions and orders:", len(api.opened_orders()))
