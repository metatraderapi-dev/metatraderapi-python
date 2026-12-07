# Reading data

```python
from datetime import datetime, timedelta, timezone

now = datetime.now(timezone.utc)
api.opened_orders()  # positions and pending orders
page = api.order_history(now - timedelta(days=7), now)  # closed trades: a HistoryPage
for order in page.orders:  # (iterating the page works too); page.raw is the API object
    print(order["ticket"], order["profit"])
more = api.order_history_pagination(orders_per_page=100, page_number=2).partial_response
api.balance_history()  # {entries, count, totals}
api.price_history("EURUSD", now - timedelta(hours=1), now, "M1")
api.price_history_ex("EURUSD", now - timedelta(days=1), 100, "H1")
api.get_quote_many(["EURUSD", "GBPUSD"])  # sent as symbols=EURUSD,GBPUSD
api.news(country="USD", impact="High")  # {count, stale, updatedAt, events}; no account id needed
api.connect_state()  # ALL your connections: {connections: [...]}
api.connect_state(account_id)  # one connection: {id, status, connected, statusReason, ...}
api.call("/SymbolSessions", {"symbol": "EURUSD"})  # any other endpoint of the spec
```

Times: `datetime` values are converted to UTC and sent as ISO-8601 (`2026-10-01T00:00:00Z`); a naive
`datetime` is taken as UTC; a `date` means midnight UTC; `int`/`float` are unix seconds, except that a
number above `1e11` is taken as unix **milliseconds** and converted to seconds; strings are sent unchanged.
All times in REST answers are UTC.
