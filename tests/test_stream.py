import asyncio
import json
import socket
from typing import Any, Awaitable, Callable, List

import pytest
import websockets
from websockets.datastructures import Headers
from websockets.http11 import Response

from metatraderapi import Frame, FrameType, Stream, StreamClosed, StreamRejected, StreamState
from metatraderapi.stream import parse_frame, stream_url

from .mock_server import (
    ACCOUNT,
    API_KEY,
    MockStream,
    WsConnection,
    authenticate,
    frame,
    send_snapshots,
    serve_messages,
)


def run(coro_fn: Callable[[], Awaitable[Any]], timeout: float = 15.0) -> Any:
    async def main() -> Any:
        return await asyncio.wait_for(coro_fn(), timeout)

    return asyncio.run(main())


async def next_of(stream: Stream, type_: str, timeout: float = 5.0) -> Frame:
    while True:
        f = await stream.recv(timeout)
        if f.type == type_:
            return f


def fast(stream: Stream) -> List[float]:
    """Record backoff delays and wait only a moment instead."""
    delays: List[float] = []

    async def sleep(seconds: float) -> None:
        delays.append(seconds)
        await asyncio.sleep(0.01)

    stream._sleep = sleep
    return delays


def test_stream_url():
    assert (
        stream_url("https://api.metatraderapi.net", ACCOUNT)
        == f"wss://api.metatraderapi.net/v1/stream?id={ACCOUNT}"
    )
    assert (
        stream_url("http://127.0.0.1:8080/", "a", heartbeat=False)
        == "ws://127.0.0.1:8080/v1/stream?id=a&heartbeat=0"
    )
    assert stream_url("https://h/base", None) == "wss://h/base/v1/stream"
    with pytest.raises(ValueError):
        stream_url("ftp://h", "a")
    assert Stream(API_KEY, ACCOUNT).url == f"wss://api.metatraderapi.net/v1/stream?id={ACCOUNT}"


def test_parse_frame():
    f = parse_frame('{"type":"POSITIONS","data":[],"snapshot":true}')
    assert (f.type, f.data, f.snapshot) == ("POSITIONS", [], True)
    hb = parse_frame('{"type":"HEARTBEAT","data":{"connection":"connected"},"at":"2026-10-12T09:00:00Z"}')
    assert hb.at == "2026-10-12T09:00:00Z" and not hb.snapshot
    unknown = parse_frame('{"type":"POSITION_PROFIT","data":[{"ticket":1}]}')
    assert unknown.type == "POSITION_PROFIT" and unknown.data == [{"ticket": 1}]
    text = parse_frame("not json")
    assert text.type == "" and text.data == "not json"
    assert parse_frame(b'{"type":"QUOTE","data":{}}').type == "QUOTE"
    assert parse_frame("[1,2]").data == [1, 2]


def test_header_auth_id_and_heartbeat_param():
    async def scenario():
        server = await MockStream().start()
        try:
            async with Stream(API_KEY, ACCOUNT, base_url=server.base_url, heartbeat=False) as stream:
                conn = await server.wait_connections(1)
                assert conn.headers["x-api-key"] == API_KEY
                assert conn.query == {"id": [ACCOUNT], "heartbeat": ["0"]}
                assert "apiKey" not in conn.path and API_KEY not in conn.path
                assert conn.headers["user-agent"].startswith("metatraderapi-python/")
                assert stream.state == StreamState.CONNECTED
        finally:
            await server.stop()

    run(scenario)


def test_subscribe_messages_and_frames():
    async def scenario():
        server = await MockStream().start()
        try:
            async with Stream(API_KEY, ACCOUNT, base_url=server.base_url) as stream:
                positions = await stream.recv(5)
                orders = await stream.recv(5)
                assert positions.type == FrameType.POSITIONS and positions.snapshot
                assert orders.type == FrameType.ORDERS and orders.snapshot
                await stream.subscribe("EURUSD")
                await stream.subscribe("GBPUSD", timeframes=["M1", "H1"])
                await stream.subscribe_candles("XAUUSD", ["M5"])
                await stream.subscribe_candles("USDJPY")
                await stream.unsubscribe_candles("GBPUSD", ["H1"])
                await stream.unsubscribe("USDJPY")
                quote = await next_of(stream, FrameType.QUOTE)
                assert quote.data["symbol"] == "EURUSD" and quote.data["bid"] == 1.1
                conn = server.connections[0]
                received = await server.wait_received(conn, 6)
                assert received == [
                    {"action": "subscribe", "symbol": "EURUSD"},
                    {"action": "subscribe", "symbol": "GBPUSD", "timeframes": ["M1", "H1"]},
                    {"action": "subscribe_candles", "symbol": "XAUUSD", "timeframes": ["M5"]},
                    {"action": "subscribe_candles", "symbol": "USDJPY"},
                    {"action": "unsubscribe_candles", "symbol": "GBPUSD", "timeframes": ["H1"]},
                    {"action": "unsubscribe", "symbol": "USDJPY"},
                ]
                assert stream.subscriptions == {"EURUSD": [], "GBPUSD": ["M1"], "XAUUSD": ["M5"]}
        finally:
            await server.stop()

    run(scenario)


def test_resubscribe_after_1011_reconnect():
    states: List[str] = []

    async def scenario():
        server = await MockStream().start()
        try:
            stream = Stream(API_KEY, ACCOUNT, base_url=server.base_url, on_state_change=states.append)
            delays = fast(stream)
            await stream.connect()
            await stream.subscribe("EURUSD")
            await stream.subscribe("GBPUSD", ["M1", "H1"])
            await stream.subscribe_candles("XAUUSD", ["M5"])
            first = server.connections[0]
            await server.wait_received(first, 3)
            assert first.ws is not None
            await first.ws.close(1011, "connection unavailable too long")

            second = await server.wait_connections(2)
            replayed = await server.wait_received(second, 3)
            assert replayed == [
                {"action": "subscribe", "symbol": "EURUSD"},
                {"action": "subscribe", "symbol": "GBPUSD", "timeframes": ["H1", "M1"]},
                {"action": "subscribe", "symbol": "XAUUSD", "timeframes": ["M5"]},
            ]
            assert second.headers["x-api-key"] == API_KEY
            assert delays == [1.0]
            assert stream.last_close == (1011, "connection unavailable too long")
            # snapshot frames follow the reconnect
            snaps = []
            while len(snaps) < 4:
                f = await stream.recv(5)
                if f.snapshot:
                    snaps.append(f.type)
            assert snaps == ["POSITIONS", "ORDERS", "POSITIONS", "ORDERS"]
            assert stream.connections == 2
            await stream.close()
        finally:
            await server.stop()

    run(scenario)
    assert states[:4] == ["connecting", "connected", "reconnecting", "connected"]
    assert states[-1] == "closed"


def test_reconnect_after_network_drop():
    async def scenario():
        server = await MockStream().start()
        try:
            stream = Stream(API_KEY, ACCOUNT, base_url=server.base_url)
            fast(stream)
            await stream.connect()
            await stream.subscribe("EURUSD")
            first = server.connections[0]
            await server.wait_received(first, 1)
            assert first.ws is not None
            first.ws.transport.abort()  # no close frame: abnormal closure (1006)
            second = await server.wait_connections(2)
            assert await server.wait_received(second, 1) == [{"action": "subscribe", "symbol": "EURUSD"}]
            assert stream.last_close is not None and stream.last_close[0] == 1006
            await stream.close()
        finally:
            await server.stop()

    run(scenario)


def test_no_reconnect_on_1008_and_reason_surfaced():
    async def scenario():
        server = await MockStream().start()
        try:
            stream = Stream("mt5api_wrong", ACCOUNT, base_url=server.base_url)
            delays = fast(stream)
            await stream.connect()
            with pytest.raises(StreamRejected) as info:
                async for _ in stream:
                    pass
            assert info.value.code == 1008
            assert info.value.reason == "invalid api key"
            await asyncio.sleep(0.1)
            assert len(server.connections) == 1
            assert delays == []
            assert stream.state == StreamState.CLOSED
            # iteration has ended for good
            with pytest.raises(StopAsyncIteration):
                await stream.__anext__()
        finally:
            await server.stop()

    run(scenario)


def test_stream_limit_1008_not_reconnected():
    async def too_many(mock: MockStream, conn: WsConnection) -> None:
        assert conn.ws is not None
        await conn.ws.close(1008, "too many concurrent stream connections for this account (max 25)")

    async def scenario():
        server = await MockStream(too_many).start()
        try:
            stream = Stream(API_KEY, ACCOUNT, base_url=server.base_url)
            fast(stream)
            await stream.connect()
            with pytest.raises(StreamRejected, match="max 25"):
                await stream.recv(5)
            assert len(server.connections) == 1
        finally:
            await server.stop()

    run(scenario)


def test_heartbeat_state():
    async def heartbeats(mock: MockStream, conn: WsConnection) -> None:
        if not await authenticate(conn):
            return
        assert conn.ws is not None
        await send_snapshots(conn)
        for state in ("connecting", "connected", "reconnecting"):
            await conn.ws.send(
                frame(
                    "HEARTBEAT",
                    {
                        "connection": state,
                        "connectionDownSince": None,
                        "symbols": {
                            "EURUSD": {
                                "lastTickTimeMsc": 1,
                                "lastTickTimeMscUtc": 1,
                                "lastQuoteReceivedAt": 1,
                                "lastQuoteAgeMs": 1200,
                            }
                        },
                    },
                    at="2026-10-12T09:00:00Z",
                )
            )
        await serve_messages(conn)

    async def scenario():
        server = await MockStream(heartbeats).start()
        try:
            async with Stream(API_KEY, ACCOUNT, base_url=server.base_url) as stream:
                seen = []
                for _ in range(3):
                    hb = await next_of(stream, FrameType.HEARTBEAT)
                    seen.append(hb.data["connection"])
                    assert hb.at == "2026-10-12T09:00:00Z"
                assert seen == ["connecting", "connected", "reconnecting"]
                # the state reflects the newest heartbeat received
                assert stream.heartbeat_state == "reconnecting"
                assert stream.last_heartbeat is not None
                assert stream.last_heartbeat.data["symbols"]["EURUSD"]["lastQuoteAgeMs"] == 1200
                assert stream.state == StreamState.CONNECTED  # the socket itself stays open
        finally:
            await server.stop()

    run(scenario)


def test_typed_frames_and_unknown_pass_through():
    async def frames(mock: MockStream, conn: WsConnection) -> None:
        if not await authenticate(conn):
            return
        assert conn.ws is not None
        await conn.ws.send(
            frame(
                "CANDLE",
                {
                    "symbol": "EURUSD",
                    "timeframe": "M1",
                    "time": 1791796500,
                    "open": 1.1,
                    "high": 1.2,
                    "low": 1.0,
                    "close": 1.15,
                    "ticks": 3,
                    "closed": True,
                    "partial": False,
                },
            )
        )
        await conn.ws.send(frame("TRADE", {"deal": 9, "entry": "OUT", "symbol": "EURUSD", "profit": 1.5}))
        await conn.ws.send(frame("ERROR", {"message": "unknown timeframe; use M1,M5,M15,M30,H1,H4,D1"}))
        await conn.ws.send(json.dumps({"type": "SOMETHING_NEW", "data": {"x": 1}}))
        await conn.ws.send("plain text")
        await serve_messages(conn)

    async def scenario():
        server = await MockStream(frames).start()
        try:
            async with Stream(API_KEY, ACCOUNT, base_url=server.base_url) as stream:
                got = [await stream.recv(5) for _ in range(5)]
                assert [f.type for f in got] == ["CANDLE", "TRADE", "ERROR", "SOMETHING_NEW", ""]
                assert got[0].data["closed"] is True
                assert got[1].data["entry"] == "OUT"
                assert got[2].data["message"].startswith("unknown timeframe")
                assert got[3].data == {"x": 1}
                assert got[4].data == "plain text"
        finally:
            await server.stop()

    run(scenario)


def test_subscriptions_before_connect_sent_on_open():
    async def scenario():
        server = await MockStream().start()
        try:
            stream = Stream(API_KEY, ACCOUNT, base_url=server.base_url)
            await stream.subscribe("EURUSD", ["M1"])
            await stream.subscribe("GBPUSD")
            await stream.unsubscribe("GBPUSD")
            await stream.connect()
            conn = await server.wait_connections(1)
            assert await server.wait_received(conn, 1) == [
                {"action": "subscribe", "symbol": "EURUSD", "timeframes": ["M1"]}
            ]
            await stream.close()
        finally:
            await server.stop()

    run(scenario)


def test_backoff_1_2_4_capped_at_30():
    async def scenario():
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()  # nothing listens here
        stream = Stream(API_KEY, ACCOUNT, base_url=f"http://127.0.0.1:{port}", open_timeout=1)
        delays = fast(stream)
        with pytest.raises(StreamClosed):
            await stream.connect(timeout=0.5)
        return delays

    delays = run(scenario)
    assert len(delays) >= 6
    expected = [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0, 30.0]
    assert delays[: len(expected)] == expected[: len(delays)]


def test_backoff_resets_after_successful_connection():
    async def scenario():
        server = await MockStream().start()
        try:
            stream = Stream(API_KEY, ACCOUNT, base_url=server.base_url)
            delays = fast(stream)
            await stream.connect()
            for n in (1, 2, 3):
                conn = await server.wait_connections(n)
                assert conn.ws is not None
                await conn.ws.close(1011, "connection unavailable too long")
            await server.wait_connections(4)
            assert delays == [1.0, 1.0, 1.0]
            await stream.close()
        finally:
            await server.stop()

    run(scenario)


def test_normal_close_ends_iteration_without_reconnect():
    async def bye(mock: MockStream, conn: WsConnection) -> None:
        assert conn.ws is not None
        await conn.ws.send(frame("POSITIONS", [], snapshot=True))
        await conn.ws.close(1000, "bye")

    async def scenario():
        server = await MockStream(bye).start()
        try:
            stream = Stream(API_KEY, ACCOUNT, base_url=server.base_url)
            delays = fast(stream)
            await stream.connect()
            frames = [f async for f in stream]
            assert [f.type for f in frames] == ["POSITIONS"]
            assert delays == [] and len(server.connections) == 1
            with pytest.raises(StreamClosed):
                await stream.recv(1)
        finally:
            await server.stop()

    run(scenario)


def test_reconnect_disabled():
    async def scenario():
        server = await MockStream().start()
        try:
            stream = Stream(API_KEY, ACCOUNT, base_url=server.base_url, reconnect=False)
            await stream.connect()
            conn = server.connections[0]
            assert conn.ws is not None
            await conn.ws.close(1011, "connection unavailable too long")
            with pytest.raises(StreamClosed) as info:
                async for _ in stream:
                    pass
            assert info.value.code == 1011 and not isinstance(info.value, StreamRejected)
        finally:
            await server.stop()

    run(scenario)


@pytest.mark.skipif(
    websockets.__version__ == "13.0",
    reason="websockets 13.0 hangs on a handshake answered with an HTTP error body (fixed in 13.1); "
    "the API itself accepts the upgrade and closes with 1008",
)
def test_http_401_handshake_is_not_retried():
    async def scenario():
        from websockets.asyncio.server import serve

        def reject(connection, request):
            return Response(
                401,
                "Unauthorized",
                Headers([("content-type", "application/json")]),
                b'{"error":"API key required"}',
            )

        attempts = []

        async def handler(ws):  # pragma: no cover - never reached
            attempts.append(1)

        async with serve(handler, "127.0.0.1", 0, process_request=reject) as srv:
            port = srv.sockets[0].getsockname()[1]
            stream = Stream(API_KEY, ACCOUNT, base_url=f"http://127.0.0.1:{port}")
            delays = fast(stream)
            with pytest.raises(StreamRejected) as info:
                await stream.connect(timeout=5)
            assert info.value.http_status == 401
            assert info.value.code == 1006
            assert delays == []

    run(scenario)


def test_send_raw_requires_connection():
    async def scenario():
        stream = Stream(API_KEY, ACCOUNT)
        with pytest.raises(StreamClosed):
            await stream.send_raw({"action": "subscribe", "symbol": "EURUSD"})
        with pytest.raises(ValueError):
            await stream.subscribe(" ")
        with pytest.raises(RuntimeError):
            await stream.__anext__()

    run(scenario)


def test_close_while_waiting_to_reconnect_ends_iteration():
    async def scenario():
        server = await MockStream().start()
        try:
            stream = Stream(API_KEY, ACCOUNT, base_url=server.base_url)

            async def long_sleep(seconds: float) -> None:
                await asyncio.sleep(60)

            stream._sleep = long_sleep
            await stream.connect()
            conn = server.connections[0]
            assert conn.ws is not None
            await conn.ws.close(1011, "connection unavailable too long")
            while stream.state != StreamState.RECONNECTING:
                await asyncio.sleep(0.01)
            await asyncio.wait_for(stream.close(), 2)
            remaining = [f async for f in stream]
            assert all(isinstance(f, Frame) for f in remaining)
            assert stream.state == StreamState.CLOSED
            assert len(server.connections) == 1
        finally:
            await server.stop()

    run(scenario)


# -- round 2 ------------------------------------------------------------------------------------


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def test_websockets_debug_log_never_contains_the_key():
    import io
    import logging

    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    # the client's records only: the local mock server logs the headers it receives
    ws_logger = logging.getLogger("websockets.client")
    old_level = ws_logger.level
    ws_logger.addHandler(handler)
    ws_logger.setLevel(logging.DEBUG)

    async def scenario():
        server = await MockStream().start()
        try:
            async with Stream(API_KEY, ACCOUNT, base_url=server.base_url) as stream:
                await stream.subscribe("EURUSD")
                await next_of(stream, FrameType.QUOTE)
        finally:
            await server.stop()

    try:
        run(scenario)
    finally:
        ws_logger.removeHandler(handler)
        ws_logger.setLevel(old_level)
    text = buf.getvalue()
    assert "x-api-key: <redacted>" in text.lower()  # the header line was logged, redacted
    assert API_KEY not in text
    assert API_KEY not in repr(Stream(API_KEY, ACCOUNT))


def test_max_reconnect_attempts_default_and_validation():
    assert Stream(API_KEY, ACCOUNT).max_reconnect_attempts == 20
    with pytest.raises(ValueError):
        Stream(API_KEY, ACCOUNT, max_reconnect_attempts=-1)


def test_gives_up_after_max_reconnect_attempts_and_surfaces_it():
    async def scenario():
        stream = Stream(
            API_KEY, ACCOUNT, base_url=f"http://127.0.0.1:{_free_port()}", max_reconnect_attempts=3
        )
        delays = fast(stream)
        with pytest.raises(StreamClosed, match="gave up after 3 failed reconnect attempts") as info:
            await stream.connect(timeout=10)
        assert not isinstance(info.value, StreamRejected)
        assert delays == [1.0, 2.0, 4.0]
        assert stream.state == StreamState.CLOSED and stream.heartbeat_state == "closed"

    run(scenario)


def test_gives_up_mid_stream_and_iteration_raises():
    async def scenario():
        server = await MockStream().start()
        port = server.port
        stream = Stream(API_KEY, ACCOUNT, base_url=server.base_url, max_reconnect_attempts=2)
        delays = fast(stream)
        await stream.connect()
        await server.stop()  # nothing listens any more; the open socket is closed by the server
        with pytest.raises(StreamClosed, match="gave up after 2"):
            async for _ in stream:
                pass
        assert delays == [1.0, 2.0]
        assert port

    run(scenario)


def test_first_connect_retries_until_the_server_is_up():
    async def scenario():
        port = _free_port()
        stream = Stream(API_KEY, ACCOUNT, base_url=f"http://127.0.0.1:{port}")
        delays: List[float] = []

        async def sleep(seconds: float) -> None:
            delays.append(seconds)
            await asyncio.sleep(0.05)

        stream._sleep = sleep
        task = asyncio.ensure_future(stream.connect(timeout=10))
        await asyncio.sleep(0.2)
        from websockets.asyncio.server import serve

        mock = MockStream()

        async with serve(mock._handler, "127.0.0.1", port):
            await task
            assert stream.state == StreamState.CONNECTED and stream.connections == 1
            assert delays and delays[0] == 1.0
            await stream.close()

    run(scenario)


def test_connect_timeout_raises_with_last_reason():
    async def scenario():
        stream = Stream(
            API_KEY, ACCOUNT, base_url=f"http://127.0.0.1:{_free_port()}", max_reconnect_attempts=0
        )
        fast(stream)
        with pytest.raises(StreamClosed, match="no connection within 0.3 s; last: ") as info:
            await stream.connect(timeout=0.3)
        assert not isinstance(info.value, StreamRejected)
        assert stream.state == StreamState.CLOSED

    run(scenario)


def test_link_state_follows_the_socket():
    async def scenario():
        server = await MockStream().start()
        try:
            stream = Stream(API_KEY, ACCOUNT, base_url=server.base_url)

            async def long_sleep(seconds: float) -> None:
                await asyncio.sleep(60)

            stream._sleep = long_sleep
            await stream.connect()
            stream.heartbeat_state = "connected"  # as after a HEARTBEAT frame
            conn = server.connections[0]
            assert conn.ws is not None
            await conn.ws.close(1011, "connection unavailable too long")
            while stream.state != StreamState.RECONNECTING:
                await asyncio.sleep(0.01)
            assert stream.heartbeat_state == "reconnecting"
            await stream.close()
            assert stream.state == StreamState.CLOSED and stream.heartbeat_state == "closed"
        finally:
            await server.stop()

    run(scenario)


def test_link_state_closed_after_1008():
    async def scenario():
        server = await MockStream().start()
        try:
            stream = Stream("mt5api_wrong", ACCOUNT, base_url=server.base_url)
            fast(stream)
            await stream.connect()
            with pytest.raises(StreamRejected):
                await stream.recv(5)
            assert stream.state == StreamState.CLOSED and stream.heartbeat_state == "closed"
        finally:
            await server.stop()

    run(scenario)


# -- round 3 (R5, R10) ---------------------------------------------------------------------------


def test_connect_after_close_reopens():
    async def scenario():
        server = await MockStream().start()
        try:
            stream = Stream(API_KEY, ACCOUNT, base_url=server.base_url)
            await stream.subscribe("EURUSD")
            await stream.connect()
            await stream.close()
            assert stream.state == StreamState.CLOSED
            await stream.connect()
            assert stream.state == StreamState.CONNECTED
            second = await server.wait_connections(2)
            assert await server.wait_received(second, 1) == [{"action": "subscribe", "symbol": "EURUSD"}]
            snap = await stream.recv(5)
            assert snap.type == FrameType.POSITIONS and snap.snapshot
            await stream.close()
        finally:
            await server.stop()

    run(scenario)


def test_frames_before_iteration_are_buffered():
    async def scenario():
        server = await MockStream().start()
        try:
            async with Stream(API_KEY, ACCOUNT, base_url=server.base_url) as stream:
                await asyncio.sleep(0.3)  # the snapshot arrives meanwhile
                got = []
                async for f in stream:
                    got.append((f.type, f.snapshot))
                    if len(got) == 2:
                        break
                assert got == [("POSITIONS", True), ("ORDERS", True)]
        finally:
            await server.stop()

    run(scenario)


def test_half_open_socket_is_detected_and_reopened():
    async def half_open(mock: MockStream, conn: WsConnection) -> None:
        if not await authenticate(conn):
            return
        assert conn.ws is not None
        await send_snapshots(conn)
        if len(mock.connections) == 1:
            conn.ws.transport.pause_reading()  # no pongs, no frames: a dead peer
            await asyncio.sleep(1.5)
            conn.ws.transport.abort()
        else:
            await serve_messages(conn)

    async def scenario():
        server = await MockStream(half_open).start()
        try:
            stream = Stream(API_KEY, ACCOUNT, base_url=server.base_url, heartbeat=False)
            stream._ping_interval = 0.2
            stream._dead_after = 0.6
            fast(stream)
            await stream.connect()
            t0 = asyncio.get_running_loop().time()
            await server.wait_connections(2, timeout=5)
            took = asyncio.get_running_loop().time() - t0
            assert stream.dead_socket_drops == 1
            assert 0.5 <= took < 3.0
            await stream.close()
        finally:
            await server.stop()

    run(scenario)


def test_healthy_quiet_socket_is_kept_alive_by_pongs():
    async def quiet(mock: MockStream, conn: WsConnection) -> None:
        if not await authenticate(conn):
            return
        await serve_messages(conn)  # sends nothing unless asked; answers pings

    async def scenario():
        server = await MockStream(quiet).start()
        try:
            stream = Stream(API_KEY, ACCOUNT, base_url=server.base_url, heartbeat=False)
            stream._ping_interval = 0.1
            stream._dead_after = 0.4
            await stream.connect()
            await asyncio.sleep(1.2)
            assert stream.dead_socket_drops == 0 and len(server.connections) == 1
            await stream.close()
        finally:
            await server.stop()

    run(scenario)


def test_default_keepalive_timing():
    from metatraderapi.stream import DEAD_AFTER, PING_INTERVAL

    assert (PING_INTERVAL, DEAD_AFTER) == (10.0, 25.0)


def test_link_state_none_until_heartbeat_then_restored_after_reconnect():
    async def script(mock: MockStream, conn: WsConnection) -> None:
        if not await authenticate(conn):
            return
        assert conn.ws is not None
        if len(mock.connections) == 1:
            await asyncio.sleep(0.2)
            await conn.ws.send(frame("HEARTBEAT", {"connection": "connecting", "symbols": {}}, at="t"))
            await asyncio.sleep(0.2)
            await conn.ws.close(1011, "connection unavailable too long")
        else:
            await serve_messages(conn)

    async def scenario():
        server = await MockStream(script).start()
        try:
            seen = []
            stream = Stream(API_KEY, ACCOUNT, base_url=server.base_url)
            fast(stream)
            await stream.connect()
            seen.append(stream.heartbeat_state)  # None: no HEARTBEAT yet
            hb = await next_of(stream, FrameType.HEARTBEAT)
            assert hb.data["connection"] == "connecting"
            await server.wait_connections(2)
            while stream.connections < 2:
                await asyncio.sleep(0.01)
            seen.append(stream.heartbeat_state)  # restored to the last HEARTBEAT value
            await stream.close()
            seen.append(stream.heartbeat_state)
            assert seen == [None, "connecting", "closed"]
        finally:
            await server.stop()

    run(scenario)


def test_link_state_connected_after_reconnect_without_heartbeats():
    async def script(mock: MockStream, conn: WsConnection) -> None:
        if not await authenticate(conn):
            return
        assert conn.ws is not None
        if len(mock.connections) == 1:
            await asyncio.sleep(0.1)
            await conn.ws.close(1011, "x")
        else:
            await serve_messages(conn)

    async def scenario():
        server = await MockStream(script).start()
        try:
            stream = Stream(API_KEY, ACCOUNT, base_url=server.base_url, heartbeat=False)
            fast(stream)
            await stream.connect()
            assert stream.heartbeat_state is None
            await server.wait_connections(2)
            while stream.connections < 2:
                await asyncio.sleep(0.01)
            assert stream.heartbeat_state == "connected" and stream.state == StreamState.CONNECTED
            await stream.close()
        finally:
            await server.stop()

    run(scenario)


def test_stream_symbols_trimmed_and_blank_refused():
    async def scenario():
        server = await MockStream().start()
        try:
            async with Stream(API_KEY, ACCOUNT, base_url=server.base_url) as stream:
                await stream.subscribe("GER 40")
                await stream.subscribe(" US30# ")
                conn = server.connections[0]
                got = await server.wait_received(conn, 2)
                assert [m["symbol"] for m in got] == ["GER 40", "US30#"]  # trimmed (R12)
                with pytest.raises(ValueError):
                    await stream.subscribe("  ")
        finally:
            await server.stop()

    run(scenario)
