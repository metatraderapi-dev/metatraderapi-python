# Changelog

## 1.0.0 (2026-10-12)

First release.

- `MetaTraderAPI`: REST client for the classic endpoints (`x-api-key` header, `?id=` account id with a
  per-call override), a generic `call(path, params)` and typed helpers for account, symbols, quotes,
  price history, positions, history, margin, economic calendar and trading.
- Retry policy of the API docs: reads on 429/500/503 and CDN 520-524; trades only on errors that prove the
  request was not sent (never on `TIMEOUT`, `CONNECTION_NOT_READY`, 500 or 52x, which may have executed);
  provisioning only on 429 `RATE_LIMITED`; never on the failed-auth block. HTTP timeout 75 s. `Retry-After`
  (seconds, rounded up, or an HTTP date; anything else ignored) honoured up to 30 s (a longer requested wait
  raises the error at once), otherwise 1, 2, 4 s. On trades every 503 not in `NOT_SENT` and every CDN 52x
  raises `Timeout`.
- Redirects are never followed; each attempt sends a request once; a network failure after a trade was
  sent raises `TransportTimeout`. One generated path table decides which `call()` paths are reads; trading
  and seat/state-changing paths can never be retried like reads.
- Keys are validated locally (`InvalidCredentials`, masked) and never appear in reprs, errors or logs;
  clients and streams refuse to be pickled. Numbers: NaN/infinities refused, plain decimals with at most
  10 decimals. Typed methods raise `UnexpectedResponse` for answers without the documented shape.
- `order_send` always carries a `clientOrderId` (generated when not given, validated when given),
  `is_filled()` (the number 10009, or the string "10009"), `describe_retcode()`, optional `raise_on_reject`.
  Operation names ignore case, spaces, `_` and `-`; codes 0-7 accepted.
- Error classes per HTTP status, including non-JSON bodies; `may_have_executed` on every error.
- `order_history` / `order_history_pagination` return a `HistoryPage` (`orders`, `partial_response`, `raw`);
  `connect_state()` without an argument lists all connections. Numbers above 1e11 are treated as
  milliseconds in dates.
- `Stream`: async WebSocket client with typed frames, snapshot flag, heartbeat state, reconnect with
  backoff and re-subscribe, no reconnect on close code 1008 (`StreamRejected`) or an HTTP 4xx handshake,
  at most 20 failed reconnect attempts by default, dead-socket detection (ping every 10 s, 25 s), frames
  buffered from `connect()`, `connect()` after `close()` reopens, API key redacted from websockets logs.
- `ProvisioningClient`: seats, keys, balance, seat capacity, `wait_until_active`; `get_seat` returns the
  seat and `list_seats` the list. Login, server, password, label, seat id, capacity `count` and the wait
  arguments are checked locally.
