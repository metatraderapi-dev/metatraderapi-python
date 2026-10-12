"""Async WebSocket stream: quotes, candles, positions, pending orders, trades and heartbeats."""

import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, Iterable, List, NoReturn, Optional, Set, Union
from urllib.parse import urlencode, urlsplit, urlunsplit

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus, InvalidURI

from ._http import DEFAULT_BASE_URL, USER_AGENT
from ._secret import API_KEY_PREFIX, Secret, check_key
from .errors import MetaTraderAPIError, StreamClosed, StreamRejected

#: Close code for authentication, scope, subscription or stream-limit problems. Never reconnected.
CLOSE_POLICY_VIOLATION = 1008
#: Close code when the account's API connection was unavailable for too long. Reconnected.
CLOSE_UNAVAILABLE = 1011
CLOSE_NORMAL = 1000
#: Code reported when no close frame was exchanged (network drop, or a handshake refused with HTTP 4xx).
CLOSE_ABNORMAL = 1006
#: A ping every 10 s; a socket that answers nothing for 25 s is dropped and re-opened.
PING_INTERVAL = 10.0
DEAD_AFTER = 25.0


class FrameType:
    QUOTE = "QUOTE"
    CANDLE = "CANDLE"
    POSITIONS = "POSITIONS"
    ORDERS = "ORDERS"
    TRADE = "TRADE"
    HEARTBEAT = "HEARTBEAT"
    ERROR = "ERROR"


class StreamState:
    """Client-side socket state (see :attr:`Stream.state`)."""

    IDLE = "idle"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    CLOSED = "closed"


@dataclass(frozen=True)
class Frame:
    """One server frame ``{"type": ..., "data": ...}``.

    ``snapshot`` is True on the ``POSITIONS``/``ORDERS`` frames sent right after every (re)connect.
    ``at`` is the top-level timestamp of ``HEARTBEAT`` frames. Unknown types are passed through
    unchanged; a frame that is not a JSON object has ``type == ""`` and the raw text in ``data``.
    """

    type: str
    data: Any = None
    snapshot: bool = False
    at: Any = None
    raw: Any = field(default=None, repr=False, compare=False)


def parse_frame(raw: Union[str, bytes]) -> Frame:
    text = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else raw
    try:
        msg = json.loads(text)
    except ValueError:
        return Frame(type="", data=text, raw=text)
    if not isinstance(msg, dict):
        return Frame(type="", data=msg, raw=msg)
    frame_type = msg.get("type")
    return Frame(
        type=frame_type if isinstance(frame_type, str) else "",
        data=msg.get("data"),
        snapshot=msg.get("snapshot") is True,
        at=msg.get("at"),
        raw=msg,
    )


def stream_url(base_url: str, account_id: Optional[str], heartbeat: bool = True) -> str:
    """``https://host`` -> ``wss://host/v1/stream?id=...`` (``http`` -> ``ws``)."""
    parts = urlsplit(base_url.rstrip("/"))
    if parts.scheme == "https":
        scheme = "wss"
    elif parts.scheme == "http":
        scheme = "ws"
    elif parts.scheme in ("wss", "ws"):
        scheme = parts.scheme
    else:
        raise ValueError("base_url must start with https:// or http://")
    query: Dict[str, str] = {}
    if account_id:
        query["id"] = account_id
    if not heartbeat:
        query["heartbeat"] = "0"
    return urlunsplit((scheme, parts.netloc, parts.path + "/v1/stream", urlencode(query), ""))


REDACTED = "<redacted>"


class _RedactingLogger(logging.LoggerAdapter):
    """Logger handed to websockets: removes the API key from every record (headers are logged at DEBUG)."""

    def __init__(self, logger: logging.Logger, secret: Secret) -> None:
        super().__init__(logger, {})
        self._secret = secret

    def log(self, level: int, msg: Any, *args: Any, **kwargs: Any) -> None:
        if not self.isEnabledFor(level):
            return
        try:
            text = str(msg) % args if args else str(msg)
        except Exception:
            text = " ".join([str(msg), *map(str, args)])
        key = self._secret.reveal()
        text = text.replace(key, REDACTED)
        exc_info = kwargs.pop("exc_info", None)
        if exc_info:
            # tracebacks could carry the key in local reprs: log the exception type and redacted text only
            if exc_info is True:
                import sys

                exc_info = sys.exc_info()
            if isinstance(exc_info, BaseException):
                exc_info = (type(exc_info), exc_info, exc_info.__traceback__)
            if isinstance(exc_info, tuple) and exc_info[1] is not None:
                detail = f"{exc_info[0].__name__}: {exc_info[1]}".replace(key, REDACTED)
                text = f"{text} ({detail})"
        kwargs.pop("stack_info", None)
        kwargs.setdefault("stacklevel", 2)
        self.logger.log(level, "%s", text, **kwargs)


class _End:
    def __init__(self, error: Optional[BaseException]) -> None:
        self.error = error


class Stream:
    """One WebSocket per account, with automatic reconnect and re-subscribe.

    Usage::

        async with Stream("mt5api_...", "7f12...") as stream:
            await stream.subscribe("EURUSD", timeframes=["M1"])
            async for frame in stream:
                if frame.type == FrameType.QUOTE:
                    print(frame.data["symbol"], frame.data["bid"], frame.data["ask"])

    * The key is sent as the ``x-api-key`` header.
    * On an abnormal close (including ``1011``), a dropped network or a dead socket (nothing received
      for 25 s; a ping goes out every 10 s), it reconnects with backoff 1, 2, 4 ... 30 s and sends every
      subscription again. On MT5 accounts, snapshot ``POSITIONS``/``ORDERS`` frames follow; MT4 accounts
      send none (read ``opened_orders()`` once after connecting).
    * On ``1008`` (authentication, account scope, subscription, the account not ``ACTIVE`` yet, more than
      25 streams) it does not reconnect: the next read raises :class:`StreamRejected` with the server's
      reason. The API sends it right *after* the socket opened, so :meth:`connect` itself succeeds.
    * The first connection is retried with the same backoff until ``connect(timeout=60)`` runs out.
      After ``max_reconnect_attempts`` (default 20) failed attempts in a row it gives up; the next read
      then raises :class:`StreamClosed` with the last close code and reason. ``0`` = never give up.
    * An HTTP 4xx answer to the handshake is fatal: :class:`StreamRejected` with ``code`` 1006 and
      ``http_status`` set, no reconnect. Each handshake attempt times out after 20 s.
    * :attr:`state` is the socket state: ``idle``, ``connecting``, ``connected``, ``reconnecting``,
      ``closed``.
    * :attr:`heartbeat_state` is the stream link (between this stream and the account's API connection)
      as reported by ``HEARTBEAT`` frames: None until the first one, then ``"connected"``,
      ``"reconnecting"`` or ``"connecting"``. While the socket itself is down it is ``"reconnecting"``;
      after a successful reconnect it returns to the last HEARTBEAT value (``"connected"`` if none was
      seen); after :meth:`close` or a fatal close it is ``"closed"``.
    * The key never appears in log records, reprs or errors: websockets logs through a redacting logger.
    """

    def __init__(
        self,
        api_key: str,
        account_id: Optional[str] = None,
        *,
        base_url: str = DEFAULT_BASE_URL,
        heartbeat: bool = True,
        reconnect: bool = True,
        reconnect_delay: float = 1.0,
        max_reconnect_delay: float = 30.0,
        open_timeout: float = 20.0,
        max_reconnect_attempts: int = 20,
        queue_size: int = 10000,
        on_state_change: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._secret = check_key(api_key, API_KEY_PREFIX, "api_key")
        self.url = stream_url(base_url, account_id, heartbeat)
        self.reconnect = reconnect
        self.reconnect_delay = reconnect_delay
        self.max_reconnect_delay = max_reconnect_delay
        if max_reconnect_attempts < 0:
            raise ValueError("max_reconnect_attempts must be >= 0 (0 = unlimited)")
        self.max_reconnect_attempts = max_reconnect_attempts
        self._logger = _RedactingLogger(logging.getLogger("websockets.client"), self._secret)
        self.open_timeout = open_timeout
        self._queue_size = queue_size
        self._on_state_change = on_state_change
        self._subs: Dict[str, Set[str]] = {}
        self._ws: Optional[ClientConnection] = None
        self._task: Optional[asyncio.Task[None]] = None
        self._queue: Optional[asyncio.Queue[Union[Frame, _End]]] = None
        self._opened: Optional[asyncio.Event] = None
        self._closing = False
        self._ended = False
        self._send_lock: Optional[asyncio.Lock] = None
        self._sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep
        #: Socket state: idle, connecting, connected, reconnecting, closed.
        self.state: str = StreamState.IDLE
        #: The stream link: ``data.connection`` of the last HEARTBEAT (None before the first one);
        #: "reconnecting" while the socket is down, "closed" after the stream ended.
        self.heartbeat_state: Optional[str] = None
        #: The last HEARTBEAT frame.
        self.last_heartbeat: Optional[Frame] = None
        #: Number of successful (re)connections.
        self.connections = 0
        #: Close code and reason of the last closed socket (or of the last failed attempt).
        self.last_close: Optional[tuple] = None

    def __repr__(self) -> str:
        return f"Stream(url={self.url!r}, state={self.state!r}, api_key=<redacted>)"

    def __reduce__(self) -> "NoReturn":
        raise TypeError("a Stream holds an API key and cannot be pickled")

    # -- lifecycle ----------------------------------------------------------------------

    async def connect(self, timeout: Optional[float] = 60.0) -> "Stream":
        """Open the stream; returns once the WebSocket is open.

        Failed attempts are retried with backoff until ``timeout`` (default 60 s), then
        :class:`StreamClosed` is raised. Note: the API checks the key, the account and the stream limit
        right *after* the socket opened; a refusal arrives as a ``1008`` close moments later and is raised
        by the next read (iteration / :meth:`recv`) as :class:`StreamRejected`.

        Frames received from here on are buffered until you read them, so the MT5 snapshot frames are
        never lost. Calling ``connect()`` again after :meth:`close` (or after the stream ended) opens a new
        socket and sends the recorded subscriptions again; while it is open, ``connect()`` just returns.
        """
        if self._task is not None and self._task.done():
            self._task = None  # ended or closed: start again
            self.heartbeat_state = None
            self._last_link = None
            self.last_heartbeat = None
            self.connections = 0
            self.state = StreamState.IDLE
        if self._task is None:
            self._queue = asyncio.Queue(self._queue_size)
            self._opened = asyncio.Event()
            self._send_lock = asyncio.Lock()
            self._closing = False
            self._ended = False
            self._finished = False
            self._task = asyncio.ensure_future(self._run())
        assert self._opened is not None
        opened = asyncio.ensure_future(self._opened.wait())
        try:
            done, _ = await asyncio.wait(
                {opened, self._task}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            if not opened.done():
                opened.cancel()
        if self._opened.is_set():
            return self
        if self._task.done():
            error = self._final_error
            await self.close()
            raise error or StreamClosed(None, "stream ended before it connected")
        last = self.last_close
        await self.close()
        detail = f"; last: {last[1] or last[0]}" if last else ""
        raise StreamClosed(last[0] if last else None, f"no connection within {timeout:g} s{detail}")

    async def close(self) -> None:
        """Close the socket and stop reconnecting."""
        self._closing = True
        ws = self._ws
        if ws is not None:
            try:
                await ws.close()
            except Exception:  # pragma: no cover - best effort
                pass
        task = self._task
        if task is not None and not task.done():
            if ws is None:
                task.cancel()  # waiting for a reconnect or in a handshake
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=5)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                task.cancel()
        self.heartbeat_state = "closed" if self._task is not None else self.heartbeat_state
        if not self._finished and self._queue is not None:
            self._finished = True
            try:
                self._queue.put_nowait(_End(None))
            except asyncio.QueueFull:  # pragma: no cover
                pass
        self._set_state(StreamState.CLOSED)

    async def __aenter__(self) -> "Stream":
        return await self.connect()

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()

    def __aiter__(self) -> "Stream":
        return self

    async def __anext__(self) -> Frame:
        if self._queue is None:
            raise RuntimeError("call connect() (or use 'async with') before reading")
        if self._ended and self._queue.empty():
            raise StopAsyncIteration
        item = await self._queue.get()
        if isinstance(item, _End):
            self._ended = True
            if item.error is not None:
                raise item.error
            raise StopAsyncIteration
        return item

    async def recv(self, timeout: Optional[float] = None) -> Frame:
        """The next frame (raises :class:`StreamClosed` when the stream has ended)."""
        try:
            return await asyncio.wait_for(self.__anext__(), timeout)
        except StopAsyncIteration:
            raise StreamClosed(*(self.last_close or (None, ""))) from None

    # -- subscriptions --------------------------------------------------------------------

    @property
    def subscriptions(self) -> Dict[str, List[str]]:
        """Symbol -> candle timeframes. Every entry is sent again after a reconnect."""
        return {sym: sorted(tfs) for sym, tfs in self._subs.items()}

    async def subscribe(self, symbol: str, timeframes: Optional[Iterable[str]] = None) -> None:
        """Quotes for ``symbol``; with ``timeframes`` (e.g. ``["M1", "H1"]``) also candles.

        An unknown symbol produces no error frame, just no quotes: resolve names with ``symbol_list()``.
        """
        sym = _symbol(symbol)
        tfs = _timeframes(timeframes)
        self._subs.setdefault(sym, set()).update(tfs)
        msg: Dict[str, Any] = {"action": "subscribe", "symbol": sym}
        if tfs:
            msg["timeframes"] = tfs
        await self._send_if_open(msg)

    async def unsubscribe(self, symbol: str) -> None:
        """Stop quotes and candles of ``symbol``."""
        sym = _symbol(symbol)
        self._subs.pop(sym, None)
        await self._send_if_open({"action": "unsubscribe", "symbol": sym})

    async def subscribe_candles(self, symbol: str, timeframes: Optional[Iterable[str]] = None) -> None:
        """Candles (and quotes) of ``symbol``; the server's default timeframe is ``M1``."""
        sym = _symbol(symbol)
        tfs = _timeframes(timeframes)
        self._subs.setdefault(sym, set()).update(tfs or ["M1"])
        msg: Dict[str, Any] = {"action": "subscribe_candles", "symbol": sym}
        if tfs:
            msg["timeframes"] = tfs
        await self._send_if_open(msg)

    async def unsubscribe_candles(self, symbol: str, timeframes: Optional[Iterable[str]] = None) -> None:
        """Stop candles of ``symbol`` (all, or the given timeframes); quotes continue."""
        sym = _symbol(symbol)
        tfs = _timeframes(timeframes)
        if sym in self._subs:
            if tfs:
                self._subs[sym].difference_update(tfs)
            else:
                self._subs[sym].clear()
        msg: Dict[str, Any] = {"action": "unsubscribe_candles", "symbol": sym}
        if tfs:
            msg["timeframes"] = tfs
        await self._send_if_open(msg)

    async def send_raw(self, message: Dict[str, Any]) -> None:
        """Send any JSON message now. Not recorded, so not repeated after a reconnect."""
        if self._ws is None:
            raise StreamClosed(None, "not connected")
        await self._send(self._ws, message)

    # -- internals ---------------------------------------------------------------------------

    _final_error: Optional[BaseException] = None
    _finished = False
    _last_link: Optional[str] = None
    _last_activity = 0.0
    _ping_interval = PING_INTERVAL
    _dead_after = DEAD_AFTER
    #: Number of sockets dropped because nothing arrived for 25 s (half-open connection).
    dead_socket_drops = 0

    def _set_state(self, state: str) -> None:
        if state != self.state:
            self.state = state
            if self._on_state_change is not None:
                try:
                    self._on_state_change(state)
                except Exception:  # pragma: no cover - user callback
                    pass

    async def _send(self, ws: ClientConnection, message: Dict[str, Any]) -> None:
        assert self._send_lock is not None
        async with self._send_lock:
            await ws.send(json.dumps(message, separators=(",", ":")))

    async def _send_if_open(self, message: Dict[str, Any]) -> None:
        ws = self._ws
        if ws is None:
            return  # recorded; sent when the socket opens
        try:
            await self._send(ws, message)
        except ConnectionClosed:
            pass  # the reconnect replays the recorded subscriptions

    async def _replay(self, ws: ClientConnection) -> None:
        for sym, tfs in list(self._subs.items()):
            msg: Dict[str, Any] = {"action": "subscribe", "symbol": sym}
            if tfs:
                msg["timeframes"] = sorted(tfs)
            await self._send(ws, msg)

    async def _emit(self, item: Union[Frame, _End]) -> None:
        assert self._queue is not None
        await self._queue.put(item)

    async def _finish(self, error: Optional[BaseException]) -> None:
        if self._finished:
            return
        self._finished = True
        self._final_error = error
        self.heartbeat_state = "closed"
        self._set_state(StreamState.CLOSED)
        await self._emit(_End(error))

    async def _receive(self, ws: ClientConnection) -> None:
        loop = asyncio.get_running_loop()
        while True:
            raw = await ws.recv()
            self._last_activity = loop.time()
            frame = parse_frame(raw)
            if frame.type == FrameType.HEARTBEAT:
                self.last_heartbeat = frame
                if isinstance(frame.data, dict) and isinstance(frame.data.get("connection"), str):
                    self.heartbeat_state = frame.data["connection"]
                    self._last_link = self.heartbeat_state
            await self._emit(frame)

    async def _keepalive(self, ws: ClientConnection) -> None:
        """Ping every 10 s; drop the socket when nothing (no frame, no pong) arrived for 25 s."""
        loop = asyncio.get_running_loop()
        next_ping = loop.time() + self._ping_interval
        tick = min(1.0, self._ping_interval / 4)

        def pong(_latency: Any = None) -> None:
            self._last_activity = loop.time()

        try:
            while True:
                await asyncio.sleep(tick)
                now = loop.time()
                if now - self._last_activity > self._dead_after:
                    self.dead_socket_drops += 1
                    transport = getattr(ws, "transport", None)
                    if transport is not None:
                        transport.abort()
                    return
                if now >= next_ping:
                    next_ping = now + self._ping_interval
                    try:
                        waiter = await ws.ping()
                    except ConnectionClosed:
                        return
                    waiter.add_done_callback(
                        lambda f: pong() if not f.cancelled() and f.exception() is None else None
                    )
        except asyncio.CancelledError:
            pass

    async def _run(self) -> None:
        assert self._opened is not None
        failures = 0
        while True:
            self._set_state(StreamState.CONNECTING if self.connections == 0 else StreamState.RECONNECTING)
            code: Optional[int] = None
            reason = ""
            try:
                async with connect(
                    self.url,
                    additional_headers={"x-api-key": self._secret.reveal()},
                    user_agent_header=USER_AGENT,
                    open_timeout=self.open_timeout,
                    max_size=16 * 1024 * 1024,
                    logger=self._logger,
                    ping_interval=None,
                ) as ws:
                    self._ws = ws
                    if self._closing:
                        await ws.close()
                    failures = 0
                    if self.connections:
                        # back from a reconnect: the last HEARTBEAT value, or "connected"
                        self.heartbeat_state = self._last_link or "connected"
                    self.connections += 1
                    self._set_state(StreamState.CONNECTED)
                    self._opened.set()
                    self._last_activity = asyncio.get_running_loop().time()
                    keepalive = asyncio.ensure_future(self._keepalive(ws))
                    try:
                        await self._replay(ws)
                        await self._receive(ws)
                    finally:
                        keepalive.cancel()
            except ConnectionClosed as exc:
                if exc.rcvd is not None:
                    code, reason = exc.rcvd.code, exc.rcvd.reason
                else:
                    code, reason = 1006, ""
            except InvalidStatus as exc:
                status = exc.response.status_code
                if 400 <= status < 500:
                    self._ws = None
                    self.last_close = (CLOSE_ABNORMAL, f"HTTP {status}")
                    await self._finish(StreamRejected(CLOSE_ABNORMAL, f"HTTP {status}", http_status=status))
                    return
                code, reason = None, f"HTTP {status}"
            except InvalidURI as exc:
                self._ws = None
                await self._finish(StreamClosed(None, str(exc)))
                return
            except (OSError, asyncio.TimeoutError, InvalidHandshake) as exc:
                code, reason = None, str(exc)
            except asyncio.CancelledError:
                self._ws = None
                raise
            except Exception as exc:  # pragma: no cover - unexpected
                self._ws = None
                await self._finish(MetaTraderAPIError(f"stream failed: {exc!r}"))
                return
            self._ws = None
            self.last_close = (code, reason)

            if self._closing:
                await self._finish(None)
                return
            if code == CLOSE_POLICY_VIOLATION:
                await self._finish(StreamRejected(code, reason))
                return
            if code == CLOSE_NORMAL or not self.reconnect:
                await self._finish(None if code == CLOSE_NORMAL else StreamClosed(code, reason))
                return
            if self.max_reconnect_attempts and failures >= self.max_reconnect_attempts:
                await self._finish(
                    StreamClosed(
                        code, f"gave up after {failures} failed reconnect attempts; last: {reason}".strip()
                    )
                )
                return
            if self.connections:
                self._set_state(StreamState.RECONNECTING)
                self.heartbeat_state = "reconnecting"
            delay = min(self.reconnect_delay * (2**failures), self.max_reconnect_delay)
            failures += 1
            await self._sleep(delay)
            if self._closing:
                await self._finish(None)
                return


def _symbol(symbol: str) -> str:
    """Stream symbols are trimmed; blank names are refused."""
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError(f"symbol must be a non-blank broker symbol name (got {symbol!r})")
    return symbol.strip()


def _timeframes(timeframes: Optional[Iterable[str]]) -> List[str]:
    if timeframes is None:
        return []
    if isinstance(timeframes, str):
        timeframes = [timeframes]
    result: List[str] = []
    for tf in timeframes:
        if not isinstance(tf, str) or not tf.strip():
            raise ValueError("timeframes must be names such as 'M1' or 'H1'")
        if tf.strip() not in result:
            result.append(tf.strip())
    return result
