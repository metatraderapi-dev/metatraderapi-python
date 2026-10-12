import pytest

from metatraderapi import (
    CONNECTION_FAULT,
    CONNECTION_NOT_READY,
    CONNECTION_UNREACHABLE,
    ENDPOINT_NOT_AVAILABLE,
    NOT_SENT,
    ApiError,
    AuthError,
    BadRequest,
    Conflict,
    ConnectionNotReady,
    MetaTraderAPI,
    MetaTraderAPIError,
    NotFound,
    PaymentRequired,
    PermissionDenied,
    RateLimited,
    ServerError,
    Timeout,
)
from metatraderapi import errors as E

from .mock_server import ACCOUNT, API_KEY


def test_neutral_names_map_to_api_codes():
    # the neutral names are what users see; values are the exact API codes from errors.py
    assert E.CONNECTION_UNREACHABLE is CONNECTION_UNREACHABLE
    assert E.CONNECTION_NOT_READY is CONNECTION_NOT_READY
    assert E.CONNECTION_FAULT is CONNECTION_FAULT
    assert E.ENDPOINT_NOT_AVAILABLE is ENDPOINT_NOT_AVAILABLE
    assert NOT_SENT == {
        "RATE_LIMITED",
        CONNECTION_UNREACHABLE,
        "ACCOUNT_RESUMING",
        "this account's API connection isn't connected yet",
    }
    # CONNECTION_NOT_READY can arrive after an order was sent
    assert CONNECTION_NOT_READY not in NOT_SENT
    assert CONNECTION_FAULT not in NOT_SENT and "TIMEOUT" not in NOT_SENT


def test_missing_key(mock):
    client = MetaTraderAPI(API_KEY, ACCOUNT, base_url=mock.url)
    client._http._headers = lambda: {"user-agent": "metatraderapi-python/test"}
    with pytest.raises(AuthError) as info:
        client.ping()
    err = info.value
    assert (err.status, err.code, err.message) == (401, "missing x-api-key header", None)
    assert err.body == {"error": "missing x-api-key header"}
    assert err.request_path == "/Ping"


def test_invalid_key_not_retried(mock, sleeps):
    client = MetaTraderAPI("mt5api_wrong", ACCOUNT, base_url=mock.url, sleep=sleeps)
    with pytest.raises(AuthError) as info:
        client.account_summary()
    assert info.value.code == "invalid api key"
    assert len(mock.requests) == 1 and sleeps.calls == []


def test_unknown_account(api):
    with pytest.raises(NotFound) as info:
        api.ping(account_id="00000000-0000-0000-0000-000000000000")
    assert info.value.code == "account not found"


ERROR_CASES = [
    (400, {"error": "BAD_REQUEST", "message": 'invalid operation "x"'}, BadRequest),
    (400, {"error": "TRADE_REQUEST_ERROR", "message": "unknown symbol EURUSDX", "command_id": 7}, BadRequest),
    (
        402,
        {"error": "NO_SUBSCRIPTION", "message": "...", "subscribeAt": "/v1/billing/subscribe"},
        PaymentRequired,
    ),
    (403, {"error": "this key is scoped to a single account"}, PermissionDenied),
    (403, {"error": "read-only key: trading is not permitted"}, AuthError),
    (404, {"error": "account not found"}, NotFound),
    (409, {"error": "IDEMPOTENCY_UNCERTAIN", "message": "check /OpenedOrders"}, Conflict),
    (422, {"error": "IDEMPOTENCY_KEY_REUSED", "message": "Use a NEW clientOrderId"}, BadRequest),
    (
        429,
        {"error": "RATE_LIMITED", "message": "too many requests -- slow down", "retryAfterSeconds": 1},
        RateLimited,
    ),
    (500, {"error": CONNECTION_FAULT, "command_id": 3}, ServerError),
    (501, {"error": ENDPOINT_NOT_AVAILABLE}, ServerError),
    (503, {"error": CONNECTION_UNREACHABLE, "retryable": True}, ConnectionNotReady),
    (503, {"error": CONNECTION_NOT_READY, "command_id": 9}, ConnectionNotReady),
    (503, {"error": "ACCOUNT_RESUMING", "retryAfterSeconds": 20}, ConnectionNotReady),
    (503, {"error": "this account's API connection isn't connected yet"}, ConnectionNotReady),
    (503, {"error": "TIMEOUT", "message": "the request may have been executed"}, Timeout),
    (418, {"error": "teapot"}, ApiError),
]


@pytest.mark.parametrize("status,body,cls", ERROR_CASES)
def test_error_mapping(mock, status, body, cls):
    client = MetaTraderAPI(API_KEY, ACCOUNT, base_url=mock.url, max_retries=0)
    mock.add("GET", "/AccountSummary", status=status, body=body)
    with pytest.raises(cls) as info:
        client.account_summary()
    err = info.value
    assert isinstance(err, ApiError) and isinstance(err, MetaTraderAPIError)
    assert err.status == status
    assert err.code == body["error"]
    assert err.message == body.get("message")
    assert err.body == body
    assert err.request_path == "/AccountSummary"
    assert str(status) in str(err)


def test_timeout_flags_possible_execution():
    err = E.error_from_response(503, {"error": "TIMEOUT"}, {"Retry-After": "5"}, "/OrderSend")
    assert isinstance(err, Timeout) and err.may_have_executed
    assert err.retry_after_seconds == 5.0


def test_retry_after_header_wins_over_body():
    err = E.error_from_response(
        429, {"error": "RATE_LIMITED", "retryAfterSeconds": 3}, {"retry-after": "2"}, "/x"
    )
    assert err.retry_after_seconds == 2.0
    err = E.error_from_response(503, {"error": "ACCOUNT_RESUMING", "retryAfterSeconds": 20}, {}, "/x")
    assert err.retry_after_seconds == 20.0
    err = E.error_from_response(503, {"error": "X"}, {"retry-after": "soon"}, "/x")
    assert err.retry_after_seconds is None


def test_auth_flood_flag():
    err = E.error_from_response(
        429, {"error": "too many failed auth attempts -- slow down"}, {"retry-after": "600"}, "/Ping"
    )
    assert isinstance(err, RateLimited) and err.is_auth_flood
    assert not E.error_from_response(429, {"error": "RATE_LIMITED"}, {}, "/Ping").is_auth_flood


@pytest.mark.parametrize(
    "text,ctype",
    [
        ("<html><body>Bad gateway</body></html>", "text/html"),
        ("internal server error", "text/plain"),
        ("{not json", "application/json"),
    ],
)
def test_non_json_error_body_does_not_crash(mock, text, ctype):
    client = MetaTraderAPI(API_KEY, ACCOUNT, base_url=mock.url, max_retries=0)
    mock.add("GET", "/Ping", status=500, text=text, content_type=ctype)
    with pytest.raises(ServerError) as info:
        client.ping()
    assert info.value.body == text
    assert info.value.code is None and info.value.message is None


def test_empty_and_non_object_error_bodies(mock):
    client = MetaTraderAPI(API_KEY, ACCOUNT, base_url=mock.url, max_retries=0)
    mock.add("GET", "/Ping", status=500, text="")
    mock.add("GET", "/Ping", status=400, body=["a", "b"])
    mock.add("GET", "/Ping", status=400, body={"error": 12, "message": None})
    with pytest.raises(ServerError) as a:
        client.ping()
    assert a.value.body is None
    with pytest.raises(BadRequest) as b:
        client.ping()
    assert b.value.body == ["a", "b"] and b.value.code is None
    with pytest.raises(BadRequest) as c:
        client.ping()
    assert c.value.code is None


def test_framework_404_for_unknown_path(api):
    with pytest.raises(NotFound) as info:
        api.call("/ordersend")
    assert info.value.code == "Not Found"


@pytest.mark.parametrize("status", [520, 521, 522, 523, 524])
def test_cdn_statuses_map_to_timeout(status):
    err = E.error_from_response(status, "<html>origin error</html>", {"content-type": "text/html"}, "/Ping")
    assert isinstance(err, Timeout) and err.may_have_executed
    assert err.body == "<html>origin error</html>" and err.code is None


def test_not_ready_on_a_trade_is_a_possible_execution():
    read = E.error_from_response(503, {"error": CONNECTION_NOT_READY}, {}, "/Ping")
    trade = E.error_from_response(503, {"error": CONNECTION_NOT_READY}, {}, "/OrderSend", trade=True)
    assert isinstance(read, ConnectionNotReady) and not read.may_have_executed
    assert isinstance(trade, Timeout) and trade.may_have_executed and trade.code == CONNECTION_NOT_READY


def test_500_on_a_trade_may_have_executed():
    trade = E.error_from_response(500, {"error": CONNECTION_FAULT}, {}, "/OrderSend", trade=True)
    read = E.error_from_response(500, {"error": CONNECTION_FAULT}, {}, "/Ping")
    assert isinstance(trade, ServerError) and trade.may_have_executed
    assert not read.may_have_executed
