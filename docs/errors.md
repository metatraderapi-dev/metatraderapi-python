# Errors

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
