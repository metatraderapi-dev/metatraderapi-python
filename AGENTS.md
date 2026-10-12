# AGENTS.md: rules for coding agents using the MetaTrader API Python SDK

You are writing code that can move real money on a real broker account. There is no sandbox.
Follow these rules; they come from https://www.metatraderapi.net/docs/errors.md and orders.md.

## Must

1. **Always check `state` after every trade call.** HTTP 200 is not success. Use
   `metatraderapi.is_filled(order)` (`state` is the number 10009) or `raise_on_reject=True`. Any other `state` is the
   broker's refusal; explain it with `describe_retcode(state)`.
2. **Use a `clientOrderId` on every `order_send`.** The SDK generates one when you do not pass one; pass
   your own when you need to find or resend the same order (`^[A-Za-z0-9_.:-]{1,64}$`). Use a **new** id
   for every new or corrected order; a refusal replays for the same id.
3. **Never retry a trade after `Timeout`** (503 `TIMEOUT`, any 503 not in `NOT_SENT` on a trade, CDN
   520-524, `TransportTimeout` = network failure after the request was sent), a `500`, or any error with
   `may_have_executed=True`: the order may have been executed. Read `opened_orders()` (filter by your
   `expert_id`) first, then send again only with a **new** `clientOrderId`. (A resend with the same id
   answers `409 IDEMPOTENCY_UNCERTAIN` after a `TIMEOUT`, and replays the first answer after other errors.)
   The SDK already retries the cases that are provably safe; do not wrap trade calls in your own retry loop.
4. **Resolve symbols with `symbol_list()`** for each account. Brokers add suffixes (`EURUSD.m`, `XAUUSDm`).
   Never hard-code a symbol across brokers. Round volume to `volumeStep` from `symbol_params()`
   (lots x 10000).
5. **Keys stay on the server.** Pass keys exactly (`.strip()` a key read from a file). Never put an API key or a management key into a browser, a mobile app, logs or
   a repository. A front end only ever gets a key created with `read_only=True, account_scoped=True`.
6. Never retry 401/403 in a loop: 40 failed authentications per IP within 5 minutes block that IP for
   10 minutes.

## Should

- Stream prices and account changes with `Stream` instead of polling REST.
- Treat `heartbeat_state == "reconnecting"` as "stream link being restored". A growing `lastQuoteAgeMs` with
  `connected` is a quiet market or a broker link that is down: check with `check_connect()`.
- On MT4 accounts the stream sends no POSITIONS/ORDERS snapshot: read `opened_orders()` after connecting.
- Use the UTC fields (`...Utc`) of QUOTE/TRADE/ORDERS frames; REST times are UTC already. Candle `time` is on
  the broker server's clock (subtract the `server_timezone()` offset for UTC).
- Test with a broker demo account. For a refusal test, send something the broker must refuse and assert on
  `state`.

## Never

- Never send an order to "test" the API on a live account.
- Never parse `message` text to decide what to do; branch on `status` and `code`.
- Never call endpoints that are not in https://www.metatraderapi.net/openapi.json or the docs.
