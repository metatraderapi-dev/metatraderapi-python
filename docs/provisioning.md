# Provisioning

For platforms that connect accounts for their users. Every seat is a paid seat.

```python
from metatraderapi import ProvisioningClient, SeatError

prov = ProvisioningClient(os.environ["MTAPI_MGMT_KEY"])
created = prov.create_seat("ICMarketsSC-Demo", "12345678", broker_password, platform="MT5", label="user-4711")
seat_id, full_key = created["seat"]["id"], created["apiKey"]  # apiKey is returned only here

try:
    seat = prov.wait_until_active(seat_id, timeout_seconds=180)  # polls every 3 s
except SeatError as e:
    print("connection failed:", e.status_reason)

front_end_key = prov.create_key(seat_id, label="user-4711-web", read_only=True, account_scoped=True)
prov.list_seats()  # a list of seats (the API's {seats} wrapper removed)
prov.get_seat(seat_id)  # the seat object (the API's {seat} wrapper removed)
prov.delete_seat(seat_id)
prov.balance()
prov.seat_capacity()
prov.buy_seat_capacity(2)  # charged now; count 1-100, checked locally
prov.release_seat_capacity(1)  # effective now, no credit
```

Checked locally before any request: `broker_login` digits only (not trimmed), `broker_server` non-blank,
`broker_password` 1-200 characters without line breaks, `label` 1-80 characters, seat ids non-blank,
capacity `count` 1-100, and `wait_until_active(timeout_seconds >= 0, poll > 0)`, both finite.
