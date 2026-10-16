# metatraderapi: the official Python SDK for MetaTrader API

[![PyPI](https://img.shields.io/pypi/v/metatraderapi)](https://pypi.org/project/metatraderapi/) [![Python](https://img.shields.io/pypi/pyversions/metatraderapi)](https://pypi.org/project/metatraderapi/) [![license](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Read and trade MT4 and MT5 accounts through [MetaTrader API](https://www.metatraderapi.net) with plain Python:
a REST client with a safe retry policy, an async WebSocket stream that reconnects by itself,
and a provisioning client for platforms that connect accounts for their own users.

MetaTrader is a trademark of MetaQuotes Ltd. MetaTrader API is not affiliated with MetaQuotes.

- Python 3.9+; dependencies: `requests`, `websockets>=13`.
- API docs: https://www.metatraderapi.net/docs/quickstart.md, all pages for LLMs and coding agents: https://www.metatraderapi.net/llms.txt
- Rules for coding agents using this SDK: [AGENTS.md](AGENTS.md)

```bash
pip install metatraderapi
```

## Quickstart

You need two values from the dashboard (https://app.metatraderapi.net/) or from the provisioning API:
the **API key** (`mt5api_...`) and the **account id** (a UUID). There is no sandbox: test with a broker
demo account.

```python
import os
from metatraderapi import MetaTraderAPI

api = MetaTraderAPI(os.environ["MTAPI_KEY"], os.environ["MTAPI_ID"])

print(api.ping())  # "pong": key, account and connection all work
summary = api.account_summary()
print(summary["equity"], summary["currency"], summary["synced"])

symbols = api.symbol_list()  # broker names, e.g. "EURUSD.m": never guess them
print(api.get_quote(symbols[0]))
```

## Authentication

| What | Where | SDK |
|---|---|---|
| API key `mt5api_...` | header `x-api-key` | `MetaTraderAPI(api_key, ...)`, `Stream(api_key, ...)` |
| Account id (UUID) | query `?id=` | `MetaTraderAPI(api_key, account_id)`; every method also takes `account_id=` |
| Management key `mt5mgmt_...` | `Authorization: Bearer ...` | `ProvisioningClient(management_key)` |

A key without `accountScoped` can address every account of the same customer, so one client can serve
several accounts:

```python
multi = MetaTraderAPI(key)  # no default account
multi.account_summary(account_id=account_a)
multi.account_summary(account_id=account_b)
```

Keys are checked locally: an `mt5api_` key must contain only letters, digits, `_` and `-` (no spaces or
line breaks, e.g. from a file read without `.strip()`). A malformed key raises `InvalidCredentials`; the
message shows the key masked, never in full.

Never put an API key into a browser, a mobile app or a public repository. For a front end, create an
`accountScoped`, `readOnly` key with `ProvisioningClient.create_key(...)`.

## Orders: always check `state`

**HTTP 200 does not mean the order was filled.** A broker refusal is HTTP 200 with the broker's
result code in `state`; `10009` is the only success.

```python
from metatraderapi import MetaTraderAPI, Operation, is_filled, describe_retcode

order = api.order_send("EURUSD", Operation.BUY, 0.01, stoploss=1.0800, takeprofit=1.0950, expert_id=42)
if not is_filled(order):
    print("refused:", order["state"], describe_retcode(order["state"]))
else:
    print("filled", order["ticket"], order["openPrice"])
```

- `volume` is in lots; `price`, `stoploss`, `takeprofit` are absolute prices; `slippage` is in points.
- `operation` is an `Operation`, a name (any case; spaces, `_` and `-` are ignored, so `"BUY_LIMIT"`,
  `" buy "` and `"buy-limit"` work) or the code 0-7; the SDK always sends the canonical name.
- `is_filled(order)` is True only when `state` is the number `10009` (`10009.0` and the string `"10009"` are
  accepted too; `10009.5` is not).
- Tickets, `num_bars`, `orders_per_page` and `page_number` must be integers (tickets >= 0, also as a digit
  string; the others >= 1);
  `get_quote_many` takes a list of names.
- Numbers are sent as plain decimals with at most 10 decimals; NaN and infinities are refused locally.
- Every `order_send` carries a `clientOrderId`. If you pass none, the SDK generates one (`mtapi-` + 24 hex
  characters). A resend with the same id returns the original result instead of opening a second order.
  Your own ids are checked locally against `^[A-Za-z0-9_.:-]{1,64}$`.
- `raise_on_reject=True` (per call, or on the client) raises `OrderRejected(retcode, order)` instead of
  returning a refused order.
- Close, modify and delete are not de-duplicated by the API: check `opened_orders()` before repeating one.

```python
api.order_modify(order["ticket"], stoploss=1.0810)
api.order_close(order["ticket"])  # lots=... for a partial close
api.order_delete(pending_ticket)
api.order_close_by(ticket, opposite_ticket)
```

Before sending: resolve the symbol with `symbol_list()`, round the volume to `volumeStep` from
`symbol_params()` (lots x 10000), check `is_trade_session()` and `required_margin()`.

## Reading data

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

## Retries

The client follows https://www.metatraderapi.net/docs/errors.md exactly:

| Call | Retried on | Never retried |
|---|---|---|
| Reads | `429`, `500`, `503` (including `TIMEOUT`), CDN `520`-`524` | 400, 401, 402, 403, 404, 409, 422; the `429` failed-auth block |
| Trades (`order_send`, `order_modify`, `order_close`, `order_delete`, `order_close_by`) | only errors that prove the request was never sent (`NOT_SENT`): `RATE_LIMITED`, `ACCOUNT_RESUMING`, `CONNECTION_UNREACHABLE`, "this account's API connection isn't connected yet" | `TIMEOUT`, `CONNECTION_NOT_READY`, `500`, `520`-`524` (the order may have been executed) and everything else |
| Provisioning | `429 RATE_LIMITED` | everything else, including other `429`s such as "too many pending purchases" |

- Waits: the `Retry-After` header (or `retryAfterSeconds`) when present, otherwise 1, 2, 4 s. If the server asks
  for more than 30 s, the SDK does not wait: it raises the error at once (with `retry_after_seconds` set).
  `Retry-After` may be whole or decimal seconds (rounded up) or an HTTP date; any other value is ignored.
- `max_retries` (default 3; `0` turns retries off). HTTP timeout default 75 s (a read can take about 65 s: the
  API retries a timed-out read once).
- Redirects (3xx) are never followed: they raise `ApiError` with the status, so the key is never sent to
  another host.
- Each attempt sends the request exactly once; there are no hidden transport-level resends.
- `api.call(path, ...)` uses the path table shared by the Python, Node.js and Java SDKs: the 88 documented
  read endpoints are retried like reads. Trading endpoints and endpoints that create or change seats or
  state (`/Order*`, `/Connect*`, `/Reconnect`, `/Disconnect`, `/DemoAccount/Open`, `/EaUpload`, `/Open*`,
  `/MarketBook*`, `/SymbolSelect`, matched case-insensitively) always use the trade policy, even with
  `idempotent=True`; the read list itself is matched exactly. Any other path
  uses the trade policy unless you pass `idempotent=True`.
- `call()` refuses paths with `?`, `#`, whitespace, `//`, or a `.` / `..` segment before sending anything.
- `call()` adds the default `?id=` except for the paths documented without one (`/news`, `/ConnectState`,
  `/ConnectionStatus`, `/ConnectEx`, `/Connect`, `/ConnectProxy`, `/GetBrokerServersByBrokerName`,
  `/NewEndpoint`, `/EaUpload`); pass `{"id": ...}` in `params` to send one anyway.
- A network failure is never retried. If it happens before the request was sent (DNS, refused, TLS) it is a
  `TransportError`. If it happens after a trade request was written, it is a `TransportTimeout` (a
  `Timeout` and a `TransportError`): the order may have been executed.

On a trade, `TIMEOUT`, `CONNECTION_NOT_READY`, every other 503 that does not prove "not sent" (for example
`BILLING_UNAVAILABLE` or an empty body) and the CDN statuses `520`-`524` raise `Timeout`; a `500` raises
`ServerError` with `may_have_executed=True`. After any of them, look at `opened_orders()` (filter by your
`expert_id`) before sending anything again. What a resend with the **same** `clientOrderId` answers depends on
the first failure: after a `TIMEOUT` it is `409 IDEMPOTENCY_UNCERTAIN` (nothing is sent again); after the
other errors the API replays the stored first answer (`Idempotent-Replay: true`), which after a CDN 52x can
be the fill itself. To place the order again, use a **new** id.

## Stream (WebSocket)

```python
import asyncio, os
from metatraderapi import Stream, FrameType


async def main():
    async with Stream(os.environ["MTAPI_KEY"], os.environ["MTAPI_ID"]) as stream:
        await stream.subscribe("EURUSD")
        await stream.subscribe_candles("EURUSD", ["M1", "H1"])
        async for frame in stream:
            if frame.type == FrameType.QUOTE:
                print(frame.data["symbol"], frame.data["bid"], frame.data["ask"])
            elif frame.type == FrameType.POSITIONS:
                print("positions", len(frame.data), "snapshot" if frame.snapshot else "update")
            elif frame.type == FrameType.TRADE:
                print("deal", frame.data["deal"], frame.data["entry"], frame.data["profit"])
            elif frame.type == FrameType.HEARTBEAT and stream.heartbeat_state != "connected":
                print("stream link:", stream.heartbeat_state)


asyncio.run(main())
```

- URL: `wss://api.metatraderapi.net/v1/stream?id=<account id>`, derived from `base_url` (`https` -> `wss`,
  `http` -> `ws`). The key goes in the `x-api-key` header, never in the URL.
- Frames: `QUOTE`, `CANDLE`, `POSITIONS`, `ORDERS` (MT5), `TRADE`, `HEARTBEAT`, `ERROR`; unknown types are
  passed through. On MT5 accounts, `POSITIONS` and `ORDERS` arrive with `snapshot=True` after every
  (re)connect. MT4 accounts send no snapshot: read `opened_orders()` once after connecting.
- `connect()` returns once the socket is open. Frames are buffered from then on, so nothing is lost if you
  start iterating later. The API checks the key, the account and the stream limit right after the socket
  opened: a refusal arrives as a `1008` close moments later and is raised by the next read.
- `1008` (bad key, account scope, subscription, the account not `ACTIVE` yet, more than 25 streams) is not
  reconnected: the next read raises `StreamRejected` with the server's reason in `.reason`.
- Reconnect: on an abnormal close (including `1011`, the account's API connection unavailable too long), a
  network drop or a dead socket (a ping goes out every 10 s; nothing received for 25 s = dead), the stream
  reconnects with backoff 1, 2, 4 ... 30 s and sends all subscriptions again. The first connection is
  retried the same way until `connect(timeout=60)` runs out. After `max_reconnect_attempts` (default 20;
  `0` = never give up) failed attempts in a row, the next read raises `StreamClosed` with the last reason.
- An HTTP 4xx answer to the handshake is fatal: `StreamRejected` with `.code == 1006` and `.http_status`
  set, no reconnect. Each handshake attempt times out after 20 s (`open_timeout`).
- `connect()` after `close()` opens a new socket and sends the recorded subscriptions again.
- `stream.state` (the socket): `idle`, `connecting`, `connected`, `reconnecting`, `closed`.
- `stream.heartbeat_state` (the stream link between this stream and the account's API connection, from
  `HEARTBEAT` frames): None until the first heartbeat, then `connected`, `reconnecting` or `connecting`;
  `reconnecting` while the socket itself is down; after a successful reconnect the last heartbeat value
  again (`connected` if none was seen); `closed` after `close()` or a fatal close. `connected` with a
  growing `lastQuoteAgeMs` is either a quiet market or a broker link that is down: tell them apart with
  `check_connect()`.
- Stream symbols are trimmed; blank names are refused. (REST methods send symbols exactly as given.)
- The key never appears in log records, reprs or errors: websockets logs through a redacting logger
  (`x-api-key: <redacted>`).
- `Stream(..., heartbeat=False)` adds `heartbeat=0`.
- An unknown symbol produces no error frame, just no quotes: validate names with `symbol_list()`.

## Provisioning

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

## Errors

Every HTTP error raises a subclass of `ApiError` with `status`, `code` (the body's `error`), `message`,
`body`, `retry_after_seconds`, `request_path` and `may_have_executed`. A body that is not JSON is kept as
text in `body`.

| Exception | HTTP |
|---|---|
| `AuthError` (`PermissionDenied` for 403) | 401, 403 |
| `BadRequest` | 400, 422 (`BAD_REQUEST`, `TRADE_REQUEST_ERROR`, `IDEMPOTENCY_KEY_REUSED`) |
| `PaymentRequired` | 402 |
| `NotFound` | 404 |
| `Conflict` | 409 (`IDEMPOTENCY_UNCERTAIN`) |
| `RateLimited` (`.is_auth_flood` for the 10-minute failed-auth block) | 429 |
| `ConnectionNotReady` | reads: 503 other than `TIMEOUT` (after the retries) |
| `Timeout` (the request may have been executed) | 503 `TIMEOUT`, CDN 520-524; on trades every 503 not in `NOT_SENT`; `TransportTimeout` for a network failure after a trade was sent |
| `ServerError` (`may_have_executed` on trades) | 500, 501 |
| `ApiError` | anything else, including redirects (3xx, never followed) |

Branch on `status` and `code`, never on `message`. The connection-related codes are exposed under neutral
names: `CONNECTION_UNREACHABLE`, `CONNECTION_NOT_READY`, `CONNECTION_FAULT`, `ENDPOINT_NOT_AVAILABLE`.

```python
from metatraderapi import ApiError, Timeout, CONNECTION_FAULT

try:
    api.opened_orders()
except Timeout:
    ...
except ApiError as e:
    if e.code == CONNECTION_FAULT:
        ...
```

Other exceptions: `OrderRejected` (with `raise_on_reject`), `TransportError` / `TransportTimeout`,
`UnexpectedResponse` (a 2xx answer without the documented shape, e.g. HTML from a proxy; on a trade it has
`may_have_executed=True`), `InvalidCredentials` (a malformed key), `SeatError`, `WaitTimeout`,
`StreamClosed` / `StreamRejected`. All derive from `MetaTraderAPIError`.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest                    # unit tests against a local mock server
MTAPI_KEY=... MTAPI_ID=... .venv/bin/pytest tests/test_live_smoke.py   # optional, read-only + one volume-0 order
```

The SDK sends no telemetry and contacts no host other than the `base_url` you give it.

## Links

- Website: https://www.metatraderapi.net
- Quickstart: https://www.metatraderapi.net/docs/quickstart.md
- Interactive API reference: https://app.metatraderapi.net/docs
- Full docs in one file (for AI coding assistants): https://www.metatraderapi.net/llms-full.txt
- Status: https://status.metatraderapi.net
- Support: support@metatraderapi.net, Telegram https://t.me/apisupport_en

Other official SDKs: [Node.js / TypeScript](https://github.com/metatraderapi-dev/metatraderapi-node), [Java](https://github.com/metatraderapi-dev/metatraderapi-java)

## License

MIT, Copyright (c) 2026 Apex Vanguard Dynamics LLC.
