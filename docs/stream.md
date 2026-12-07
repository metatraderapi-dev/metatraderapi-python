# Stream (WebSocket)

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
