import socket

import pytest

from metatraderapi import (
    CONNECTION_FAULT,
    CONNECTION_NOT_READY,
    CONNECTION_UNREACHABLE,
    ApiError,
    Conflict,
    ConnectionNotReady,
    MetaTraderAPI,
    RateLimited,
    ServerError,
    Timeout,
    TransportError,
)

from .mock_server import ACCOUNT, API_KEY

NOT_SENT_BODIES = [
    (
        429,
        {"error": "RATE_LIMITED", "message": "too many requests -- slow down", "retryAfterSeconds": 1},
        {"retry-after": "1"},
    ),
    (503, {"error": CONNECTION_UNREACHABLE, "retryable": True}, {}),
    (503, {"error": "ACCOUNT_RESUMING", "retryAfterSeconds": 20}, {"retry-after": "20"}),
    (503, {"error": "this account's API connection isn't connected yet"}, {}),
]


# -- reads ---------------------------------------------------------------------------


def test_read_retried_on_503_then_succeeds(api, mock, sleeps):
    mock.add("GET", "/AccountSummary", status=503, body={"error": "TIMEOUT"}, headers={"Retry-After": "5"})
    mock.add("GET", "/AccountSummary", status=503, body={"error": CONNECTION_NOT_READY})
    assert api.account_summary()["balance"] == 10000.0
    assert len(mock.calls("/AccountSummary")) == 3
    assert sleeps.calls == [5.0, 2.0]  # Retry-After honoured; then backoff for attempt 2


def test_read_backoff_1_2_4_then_raise(api, mock, sleeps):
    mock.add("GET", "/OpenedOrders", status=503, body={"error": CONNECTION_UNREACHABLE}, times=4)
    with pytest.raises(ConnectionNotReady):
        api.opened_orders()
    assert len(mock.calls("/OpenedOrders")) == 4  # 1 + max_retries (3)
    assert sleeps.calls == [1.0, 2.0, 4.0]


def test_read_429_honours_retry_after(api, mock, sleeps):
    mock.add(
        "GET",
        "/SymbolList",
        status=429,
        body={"error": "RATE_LIMITED", "message": "too many requests -- slow down", "retryAfterSeconds": 2},
        headers={"retry-after": "2"},
    )
    assert api.symbol_list()
    assert sleeps.calls == [2.0]


def test_retry_after_from_body_when_no_header(api, mock, sleeps):
    mock.add("GET", "/Ping", status=503, body={"error": "ACCOUNT_RESUMING", "retryAfterSeconds": 20})
    assert api.ping() == "pong"
    assert sleeps.calls == [20.0]


def test_wait_of_30_seconds_is_still_retried(api, mock, sleeps):
    mock.add("GET", "/Ping", status=503, body={"error": "X"}, headers={"retry-after": "30"})
    assert api.ping() == "pong"
    assert sleeps.calls == [30.0]


@pytest.mark.parametrize(
    "status,body,headers",
    [
        (503, {"error": "X"}, {"retry-after": "120"}),
        (503, {"error": "ACCOUNT_RESUMING", "retryAfterSeconds": 31}, {}),
        (429, {"error": "RATE_LIMITED", "retryAfterSeconds": 45}, {"retry-after": "45"}),
    ],
)
def test_wait_longer_than_30_seconds_raises_immediately(api, mock, sleeps, status, body, headers):
    mock.add("GET", "/Ping", status=status, body=body, headers=headers)
    with pytest.raises(ApiError) as info:
        api.ping()
    assert info.value.status == status and info.value.retry_after_seconds > 30
    assert len(mock.calls("/Ping")) == 1 and sleeps.calls == []


def test_long_wait_on_trade_not_sent_raises_immediately(api, mock, sleeps):
    mock.add("GET", "/OrderSend", status=429, body={"error": "RATE_LIMITED", "retryAfterSeconds": 60})
    with pytest.raises(RateLimited):
        api.order_send("EURUSD", "Buy", 0.01)
    assert len(mock.calls("/OrderSend")) == 1 and sleeps.calls == []


def test_auth_flood_429_not_retried(api, mock, sleeps):
    mock.add(
        "GET",
        "/Ping",
        status=429,
        body={"error": "too many failed auth attempts -- slow down"},
        headers={"retry-after": "600"},
    )
    with pytest.raises(RateLimited) as info:
        api.ping()
    assert info.value.is_auth_flood and info.value.retry_after_seconds == 600.0
    assert len(mock.calls("/Ping")) == 1 and sleeps.calls == []


@pytest.mark.parametrize(
    "status,error",
    [
        (400, "BAD_REQUEST"),
        (401, "invalid api key"),
        (403, "read-only key: trading is not permitted"),
        (404, "account not found"),
        (409, "IDEMPOTENCY_UNCERTAIN"),
        (422, "IDEMPOTENCY_KEY_REUSED"),
        (501, "X"),
        (402, "NO_SUBSCRIPTION"),
    ],
)
def test_read_not_retried_on_other_statuses(api, mock, sleeps, status, error):
    mock.add("GET", "/Ping", status=status, body={"error": error})
    with pytest.raises(ApiError):
        api.ping()
    assert len(mock.calls("/Ping")) == 1 and sleeps.calls == []


def test_max_retries_zero_disables(mock, sleeps):
    client = MetaTraderAPI(API_KEY, ACCOUNT, base_url=mock.url, max_retries=0, sleep=sleeps)
    mock.add("GET", "/Ping", status=503, body={"error": CONNECTION_UNREACHABLE})
    with pytest.raises(ConnectionNotReady):
        client.ping()
    assert len(mock.calls("/Ping")) == 1 and sleeps.calls == []


def test_max_retries_must_be_non_negative():
    with pytest.raises(ValueError):
        MetaTraderAPI(API_KEY, ACCOUNT, max_retries=-1)


# -- trades --------------------------------------------------------------------------


def test_trade_timeout_never_retried(api, mock, sleeps):
    mock.add(
        "GET",
        "/OrderSend",
        status=503,
        body={"error": "TIMEOUT", "message": "may have been executed"},
        headers={"Retry-After": "5"},
    )
    with pytest.raises(Timeout) as info:
        api.order_send("EURUSD", "Buy", 0.01)
    assert info.value.may_have_executed
    assert len(mock.calls("/OrderSend")) == 1 and sleeps.calls == []


@pytest.mark.parametrize("status,body,headers", NOT_SENT_BODIES)
def test_trade_retried_only_when_not_sent(api, mock, sleeps, status, body, headers):
    mock.add("GET", "/OrderSend", status=status, body=body, headers=headers)
    order = api.order_send("EURUSD", "Buy", 0.01)
    assert order["state"] == 10009
    calls = mock.calls("/OrderSend")
    assert len(calls) == 2
    # the resend carries the same clientOrderId, so the API can never open a second order
    assert calls[0].q("clientOrderId") == calls[1].q("clientOrderId")
    assert len(sleeps.calls) == 1


@pytest.mark.parametrize(
    "path,call",
    [
        ("/OrderModify", lambda api: api.order_modify(1, stoploss=1.0)),
        ("/OrderClose", lambda api: api.order_close(1)),
        ("/OrderDelete", lambda api: api.order_delete(1)),
        ("/OrderCloseBy", lambda api: api.order_close_by(1, 2)),
    ],
)
def test_other_trades_follow_the_same_rule(api, mock, sleeps, path, call):
    mock.add("GET", path, status=503, body={"error": CONNECTION_UNREACHABLE, "retryable": True})
    assert call(api)["state"] == 10009
    assert len(mock.calls(path)) == 2
    mock.add("GET", path, status=503, body={"error": "TIMEOUT"})
    with pytest.raises(Timeout):
        call(api)
    assert len(mock.calls(path)) == 3


@pytest.mark.parametrize(
    "status,error,cls",
    [
        (500, CONNECTION_FAULT, ServerError),
        (503, "BILLING_UNAVAILABLE", Timeout),  # R4: a 503 not in NOT_SENT may have executed
        (409, "IDEMPOTENCY_UNCERTAIN", Conflict),
        (429, "too many failed auth attempts -- slow down", RateLimited),
    ],
)
def test_trade_not_retried_on_other_errors(api, mock, sleeps, status, error, cls):
    mock.add("GET", "/OrderSend", status=status, body={"error": error})
    with pytest.raises(cls):
        api.order_send("EURUSD", "Buy", 0.01)
    assert len(mock.calls("/OrderSend")) == 1 and sleeps.calls == []


def test_trade_gives_up_after_max_retries(api, mock, sleeps):
    mock.add("GET", "/OrderSend", status=503, body={"error": CONNECTION_UNREACHABLE}, times=4)
    with pytest.raises(ConnectionNotReady):
        api.order_send("EURUSD", "Buy", 0.01)
    assert len(mock.calls("/OrderSend")) == 4
    assert sleeps.calls == [1.0, 2.0, 4.0]


def test_generic_call_unknown_path_is_treated_like_a_trade(api, mock, sleeps):
    mock.add("GET", "/SomethingNew", status=503, body={"error": "TIMEOUT"})
    with pytest.raises(Timeout):
        api.call("/SomethingNew")
    assert len(mock.calls("/SomethingNew")) == 1
    mock.add("GET", "/SomethingNew", status=503, body={"error": "TIMEOUT"})
    mock.add("GET", "/SomethingNew", body={"ok": True})
    assert api.call("/SomethingNew", idempotent=True) == {"ok": True}


def test_trade_path_never_retried_as_read(api, mock, sleeps):
    mock.add("GET", "/OrderSend", status=503, body={"error": "TIMEOUT"})
    with pytest.raises(Timeout):
        api.call("/OrderSend", {"symbol": "EURUSD", "operation": "Buy", "volume": 0.01}, idempotent=True)
    assert len(mock.calls("/OrderSend")) == 1


def _closed_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_transport_error_not_retried(sleeps):
    client = MetaTraderAPI(
        API_KEY, ACCOUNT, base_url=f"http://127.0.0.1:{_closed_port()}", sleep=sleeps, timeout=2
    )
    with pytest.raises(TransportError) as read:
        client.ping()
    assert not read.value.may_have_executed
    with pytest.raises(TransportError) as trade:
        client.order_send("EURUSD", "Buy", 0.01)
    # connection refused: provably never sent
    assert not trade.value.may_have_executed and not isinstance(trade.value, Timeout)
    assert sleeps.calls == []


# -- round 2: 500, CDN statuses, CONNECTION_NOT_READY on trades, default timeout ---------------


def test_default_http_timeout_is_75_seconds(api):
    assert api._http.timeout == 75.0


@pytest.mark.parametrize("status", [500, 520, 521, 522, 523, 524])
def test_reads_retry_on_500_and_cdn_statuses(api, mock, sleeps, status):
    if status == 500:
        mock.add("GET", "/AccountSummary", status=500, body={"error": CONNECTION_FAULT, "command_id": 1})
    else:
        mock.add(
            "GET",
            "/AccountSummary",
            status=status,
            text=f"<html>error code {status}</html>",
            content_type="text/html",
        )
    assert api.account_summary()["balance"] == 10000.0
    assert len(mock.calls("/AccountSummary")) == 2 and sleeps.calls == [1.0]


@pytest.mark.parametrize("status", [520, 521, 522, 523, 524])
def test_trades_never_retry_cdn_statuses(api, mock, sleeps, status):
    mock.add("GET", "/OrderSend", status=status, text="<html>cdn</html>", content_type="text/html")
    with pytest.raises(Timeout) as info:
        api.order_send("EURUSD", "Buy", 0.01)
    assert info.value.may_have_executed and info.value.status == status
    assert len(mock.calls("/OrderSend")) == 1 and sleeps.calls == []


def test_trade_500_not_retried_and_may_have_executed(api, mock, sleeps):
    mock.add("GET", "/OrderClose", status=500, body={"error": CONNECTION_FAULT})
    with pytest.raises(ServerError) as info:
        api.order_close(1)
    assert info.value.may_have_executed
    assert len(mock.calls("/OrderClose")) == 1 and sleeps.calls == []


def test_trade_not_ready_is_treated_like_timeout(api, mock, sleeps):
    mock.add("GET", "/OrderSend", status=503, body={"error": CONNECTION_NOT_READY, "command_id": 4})
    with pytest.raises(Timeout) as info:
        api.order_send("EURUSD", "Buy", 0.01)
    assert info.value.code == CONNECTION_NOT_READY and info.value.may_have_executed
    assert len(mock.calls("/OrderSend")) == 1 and sleeps.calls == []


def test_read_not_ready_still_retried(api, mock, sleeps):
    mock.add("GET", "/Ping", status=503, body={"error": CONNECTION_NOT_READY})
    assert api.ping() == "pong"
    assert len(mock.calls("/Ping")) == 2
