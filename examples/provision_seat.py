"""Connect an account for one of your users and give them a read-only, account-scoped key.

Creates a PAID seat.

    MTAPI_MGMT_KEY=mt5mgmt_... python examples/provision_seat.py ICMarketsSC-Demo 12345678
"""

import getpass
import os
import sys

from metatraderapi import ProvisioningClient, SeatError

prov = ProvisioningClient(os.environ["MTAPI_MGMT_KEY"])
server, login = sys.argv[1], sys.argv[2]

created = prov.create_seat(server, login, getpass.getpass("main password: "), label=f"user-{login}")
seat_id = created["seat"]["id"]
print("account id:", seat_id)
print("full-access key (shown once, store it):", created["apiKey"])

try:
    prov.wait_until_active(seat_id)
except SeatError as e:
    sys.exit(f"connection failed: {e.status_reason}")

key = prov.create_key(seat_id, label=f"user-{login}-web", read_only=True, account_scoped=True)
print("read-only key for the front end:", key["apiKey"])
