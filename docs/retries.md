# Retries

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
