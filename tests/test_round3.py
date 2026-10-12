"""Regression tests for the shared rules R1-R10 (fuzz audit 2026-10-13)."""

import datetime as dt
import email.utils
import math
import pickle
import time

import pytest

from metatraderapi import (
    ApiError,
    ConnectionNotReady,
    MetaTraderAPI,
    ProvisioningClient,
    Stream,
    Timeout,
    TransportError,
    is_filled,
)
from metatraderapi._params import format_number
from metatraderapi._paths import READ_PATHS, WRITE_PATHS, is_read_path, is_write_path, policy_for
from metatraderapi.errors import (
    InvalidCredentials,
    TransportTimeout,
    UnexpectedResponse,
    parse_retry_after_header,
)
from metatraderapi.orders import operation_name

from .mock_server import ACCOUNT, API_KEY, MGMT_KEY, SEAT, SEAT_VIEW, MockAPI

# -- R1: never follow redirects ----------------------------------------------------------------


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("trade", [False, True])
def test_redirects_are_never_followed(api, mock, sleeps, status, trade):
    foreign = MockAPI()
    try:
        path = "/OrderSend" if trade else "/AccountSummary"
        mock.add("GET", path, status=status, text="", headers={"location": foreign.url + "/stolen?x=1"})
        with pytest.raises(ApiError) as info:
            if trade:
                api.order_send("EURUSD", "Buy", 0.01)
            else:
                api.account_summary()
        assert info.value.status == status
        assert type(info.value) is ApiError
        assert foreign.requests == []  # the key went nowhere else
        assert len(mock.calls(path)) == 1 and sleeps.calls == []
    finally:
        foreign.close()


def test_provisioning_redirect_not_followed(prov, mock):
    foreign = MockAPI()
    try:
        mock.add("GET", "/v1/balance", status=307, text="", headers={"location": foreign.url + "/v1/balance"})
        with pytest.raises(ApiError) as info:
            prov.balance()
        assert info.value.status == 307 and foreign.requests == []
    finally:
        foreign.close()


# -- R2: no hidden transport retries; a drop after send on a trade = Timeout -------------------


@pytest.mark.parametrize(
    "call",
    [
        lambda api: api.order_send("EURUSD", "Buy", 0.01),
        lambda api: api.order_close(5),
        lambda api: api.order_modify(5, stoploss=1.0),
        lambda api: api.order_delete(5),
        lambda api: api.order_close_by(5, 6),
    ],
)
def test_drop_after_send_on_a_trade_is_timeout(api, mock, sleeps, call):
    for path in ("/OrderSend", "/OrderClose", "/OrderModify", "/OrderDelete", "/OrderCloseBy"):
        mock.add("GET", path, drop=True)
    with pytest.raises(Timeout) as info:
        call(api)
    err = info.value
    assert isinstance(err, TransportTimeout) and isinstance(err, TransportError)
    assert err.may_have_executed and err.status == 0
    sent = [r for r in mock.requests if r.path.startswith("/Order")]
    assert len(sent) == 1 and sleeps.calls == []  # sent exactly once
    assert API_KEY not in str(err)


def test_drop_after_send_on_a_read_is_transport_error(api, mock, sleeps):
    mock.add("GET", "/OpenedOrders", drop=True)
    with pytest.raises(TransportError) as info:
        api.opened_orders()
    assert not isinstance(info.value, Timeout) and not info.value.may_have_executed
    assert len(mock.calls("/OpenedOrders")) == 1 and sleeps.calls == []


def test_drop_after_send_on_provisioning_may_have_executed(prov, mock):
    mock.add("POST", "/v1/seat-capacity/buy", drop=True)
    with pytest.raises(Timeout):
        prov.buy_seat_capacity(1)
    assert len(mock.calls("/v1/seat-capacity/buy")) == 1


# -- R3: the trade policy cannot be overridden ---------------------------------------------------

WRITE = [
    "/OrderSend", "/OrderSendSafe", "/OrderSendWithoutChecks", "/OrderModify", "/OrderModifySafe",
    "/OrderClose", "/OrderCloseSafe", "/OrderCloseBy", "/OrderCloseDelete", "/OrderDelete", "/ConnectEx",
    "/Connect", "/ConnectProxy", "/ConnectByToken", "/Reconnect", "/Disconnect", "/DemoAccount/Open",
    "/EaUpload", "/MarketBookAdd", "/MarketBookRelease", "/SymbolSelect",
]  # fmt: skip


@pytest.mark.parametrize("path", WRITE)
def test_write_paths_never_retried_even_when_marked_idempotent(api, mock, sleeps, path):
    assert is_write_path(path) and not is_read_path(path)
    mock.add("GET", path, status=503, body={"error": "TIMEOUT"}, times=4)
    with pytest.raises(Timeout):
        api.call(path, idempotent=True)
    assert len(mock.calls(path)) == 1 and sleeps.calls == []


@pytest.mark.parametrize(
    "path", ["/Mails", "/GetId", "/OrderCheck", "/PendingOrderHistory", "/MarketBookGet"]
)
def test_documented_reads_are_retried(api, mock, sleeps, path):
    assert is_read_path(path)
    mock.add("GET", path, status=503, body={"error": "TIMEOUT"})
    mock.add("GET", path, body=[])
    assert api.call(path) == []
    assert len(mock.calls(path)) == 2


def test_unknown_paths_use_the_trade_policy_unless_idempotent(api, mock, sleeps):
    mock.add("GET", "/SomethingNew", status=503, body={"error": "TIMEOUT"})
    with pytest.raises(Timeout):
        api.call("/SomethingNew")
    assert len(mock.calls("/SomethingNew")) == 1
    mock.add("GET", "/SomethingNew", status=503, body={"error": "TIMEOUT"})
    mock.add("GET", "/SomethingNew", body={"ok": True})
    assert api.call("/SomethingNew", idempotent=True) == {"ok": True}


@pytest.mark.parametrize("path", ["/OrderSomethingNew", "/OpenAnything", "/MarketBookX", "/ConnectNew"])
def test_write_prefixes_block_idempotent(api, mock, sleeps, path):
    mock.add("GET", path, status=503, body={"error": "TIMEOUT"}, times=2)
    with pytest.raises(Timeout):
        api.call(path, idempotent=True)
    assert len(mock.calls(path)) == 1


def test_policy_table_matches_the_shared_rule():
    assert policy_for("/NewEndpoint") == "read"
    assert policy_for("/OrderSend", True) == "trade"
    assert policy_for("/OrderHistory") == "read"
    assert policy_for("/Unlisted") == "trade" and policy_for("/Unlisted", True) == "read"
    assert policy_for("/OpenedOrders") == "read"


@pytest.mark.parametrize(
    "path,has_id",
    [("/ConnectState", False), ("/ConnectionStatus", False), ("/ConnectEx", False), ("/Connect", False),
     ("/ConnectProxy", False), ("/GetBrokerServersByBrokerName", False), ("/NewEndpoint", False),
     ("/EaUpload", False), ("/news", False), ("/ConnectByToken", True), ("/AccountSummary", True)],
)  # fmt: skip
def test_default_id_rules(api, mock, path, has_id):
    mock.add("GET", path, body={})
    api.call(path)
    assert ("id" in mock.calls(path)[0].query) is has_id


def test_read_table():
    assert len(READ_PATHS) == 88  # identical to the Node.js and Java SDKs
    assert {"/news", "/ConnectState", "/NewEndpoint", "/OrderHistory", "/OrderCheck"} <= READ_PATHS
    assert not any(is_write_path(p) for p in READ_PATHS)
    assert not READ_PATHS & WRITE_PATHS


# -- R4: error class of 503s on trades ------------------------------------------------------------


@pytest.mark.parametrize(
    "kw",
    [
        {"body": {"error": "BILLING_UNAVAILABLE"}},
        {"body": {"error": "SOMETHING_NEW"}},
        {"text": ""},
        {"text": "<html>busy</html>", "content_type": "text/html"},
        {"body": ["x"]},
        {"body": "a string"},
        {"body": {"error": 42}},
    ],
)
def test_trade_503_not_in_not_sent_is_timeout(api, mock, sleeps, kw):
    mock.add("GET", "/OrderSend", status=503, **kw)
    with pytest.raises(Timeout) as info:
        api.order_send("EURUSD", "Buy", 0.01)
    assert info.value.may_have_executed
    assert len(mock.calls("/OrderSend")) == 1


def test_read_503_is_connection_not_ready_after_retries(api, mock, sleeps):
    mock.add("GET", "/Ping", status=503, text="", times=4)
    with pytest.raises(ConnectionNotReady):
        api.ping()
    assert len(mock.calls("/Ping")) == 4


# -- R5: secrets ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad", [API_KEY + "\n", " " + API_KEY, API_KEY + " ", "mt5api_a b", "mt5api_", "key", "", None, 123]
)
def test_malformed_api_key_rejected_with_masked_message(bad):
    with pytest.raises(InvalidCredentials) as info:
        MetaTraderAPI(bad, ACCOUNT)
    text = str(info.value) + repr(info.value)
    assert API_KEY not in text and (not isinstance(bad, str) or len(bad) < 8 or bad.strip() not in text)
    with pytest.raises(InvalidCredentials):
        Stream(bad, ACCOUNT)


def test_keys_of_the_other_kind_are_refused():
    with pytest.raises(InvalidCredentials, match="ProvisioningClient"):
        MetaTraderAPI(MGMT_KEY, ACCOUNT)
    with pytest.raises(InvalidCredentials, match="MetaTraderAPI"):
        ProvisioningClient(API_KEY)
    with pytest.raises(InvalidCredentials) as info:
        ProvisioningClient(MGMT_KEY + "\n")
    assert MGMT_KEY not in str(info.value)


def test_no_key_in_repr_vars_or_pickle(mock):
    api = MetaTraderAPI(API_KEY, ACCOUNT, base_url=mock.url)
    prov = ProvisioningClient(MGMT_KEY, base_url=mock.url)
    stream = Stream(API_KEY, ACCOUNT)
    for obj, key in ((api, API_KEY), (prov, MGMT_KEY), (stream, API_KEY)):
        assert key not in repr(obj) and key not in str(obj)
        assert key not in repr(vars(obj))
        http = getattr(obj, "_http", None)
        if http is not None:
            assert key not in repr(vars(http))
        with pytest.raises(TypeError) as info:
            pickle.dumps(obj)
        assert key not in str(info.value)


def test_no_key_in_error_messages(api, mock):
    mock.add("GET", "/Ping", status=500, text="echo " + API_KEY, content_type="text/plain")
    with pytest.raises(ApiError) as info:
        MetaTraderAPI(API_KEY, ACCOUNT, base_url=mock.url, max_retries=0).ping()
    assert API_KEY not in str(info.value)


# -- R6 / R7 / R8 --------------------------------------------------------------------------------------


def test_is_filled_rule():
    assert is_filled({"state": 10009}) and is_filled({"state": "10009"})
    assert is_filled({"state": 10009.0})  # the same JSON number as 10009
    for state in (10009.5, "10009.0", 99999999999, True, None, "x"):
        assert not is_filled({"state": state})


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_non_finite_numbers_rejected_locally(api, mock, bad):
    calls = [
        lambda: api.order_send("EURUSD", "Buy", bad),
        lambda: api.order_send("EURUSD", "Buy", 0.1, price=bad),
        lambda: api.order_send("EURUSD", "Buy", 0.1, stoploss=bad),
        lambda: api.order_close(1, lots=bad),
        lambda: api.required_margin("EURUSD", bad, "Buy"),
        lambda: api.price_history_ex("EURUSD", 1791796502, bad, "M1"),
        lambda: api.order_history(bad, None),
        lambda: api.call("/Symbols", {"x": bad}),
    ]
    for call in calls:
        with pytest.raises(ValueError):
            call()
    assert mock.requests == []


def test_plain_decimals():
    assert format_number(-0.0) == "0"
    assert format_number(1e-11) == "0"
    assert format_number(1.234567e-7) == "0.0000001235"
    assert format_number(1.23456789012345) == "1.2345678901"
    assert format_number(1e300) == "1" + "0" * 300
    assert format_number(-1.5) == "-1.5"


@pytest.mark.parametrize(
    "value,name",
    [("BUY_LIMIT", "BuyLimit"), (" buy ", "Buy"), ("buy-limit", "BuyLimit"), ("sell stop", "SellStop"),
     ("Sell_Stop_Limit", "SellStopLimit"), (3, "SellLimit"), (0, "Buy")],
)  # fmt: skip
def test_operation_normalisation(value, name):
    assert operation_name(value) == name


@pytest.mark.parametrize("bad", ["", "buyy", "8", "0", 8, -1, "b u y x"])
def test_operation_rejects(bad):
    with pytest.raises(ValueError):
        operation_name(bad)


# -- R9: Retry-After ---------------------------------------------------------------------------------


def test_retry_after_parser():
    now = time.time()
    future = email.utils.formatdate(now + 5, usegmt=True)
    past = email.utils.formatdate(now - 50, usegmt=True)
    assert parse_retry_after_header("2") == 2.0
    assert parse_retry_after_header("1.5") == 2.0
    assert parse_retry_after_header("0") == 0.0
    assert parse_retry_after_header(" 3 ") == 3.0
    assert 4.0 <= parse_retry_after_header(future, now) <= 6.0
    assert parse_retry_after_header(past, now) == 0.0
    for bad in ("-1", "0x10", "Infinity", "NaN", "garbage", "", "1d", "30f", "+5", ".5"):
        assert parse_retry_after_header(bad) is None, bad


@pytest.mark.parametrize("header", ["-1", "0x10", "Infinity", "soon"])
def test_bad_retry_after_falls_back_to_body_or_backoff(api, mock, sleeps, header):
    mock.add(
        "GET",
        "/Ping",
        status=503,
        body={"error": "X", "retryAfterSeconds": 3},
        headers={"retry-after": header},
    )
    mock.add("GET", "/Ping", status=503, body={"error": "X"}, headers={"retry-after": header})
    assert api.ping() == "pong"
    assert sleeps.calls == [3.0, 2.0]


def test_http_date_retry_after_honoured(api, mock, sleeps):
    when = email.utils.formatdate(time.time() + 4, usegmt=True)
    mock.add("GET", "/Ping", status=429, body={"error": "RATE_LIMITED"}, headers={"retry-after": when})
    assert api.ping() == "pong"
    assert 3.0 <= sleeps.calls[0] <= 5.0


def test_long_http_date_raises_immediately(api, mock, sleeps):
    when = email.utils.formatdate(time.time() + 120, usegmt=True)
    mock.add("GET", "/Ping", status=429, body={"error": "RATE_LIMITED"}, headers={"retry-after": when})
    with pytest.raises(ApiError):
        api.ping()
    assert sleeps.calls == []


def test_fractional_body_wait_rounded_up(api, mock, sleeps):
    mock.add("GET", "/Ping", status=503, body={"error": "X", "retryAfterSeconds": 0.4})
    assert api.ping() == "pong"
    assert sleeps.calls == [1.0]


# -- shapes, validation ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path,call,body",
    [
        ("/IsInvestor", lambda a: a.is_investor(), "<html>x</html>"),
        ("/Ping", lambda a: a.ping(), None),
        ("/SymbolList", lambda a: a.symbol_list(), {}),
        ("/AccountSummary", lambda a: a.account_summary(), []),
        ("/ServerTimezone", lambda a: a.server_timezone(), True),
        ("/RequiredMargin", lambda a: a.required_margin("EURUSD", 0.1, "Buy"), "1.5"),
        ("/OrderHistory", lambda a: a.order_history(), "<html/>"),
        ("/news", lambda a: a.news(), []),
    ],
)
def test_unexpected_shapes_raise(api, mock, path, call, body):
    if isinstance(body, str) and body.startswith("<"):
        mock.add("GET", path, text=body, content_type="text/html")
    elif body is None:
        mock.add("GET", path, text="null")
    else:
        mock.add("GET", path, body=body)
    with pytest.raises(UnexpectedResponse):
        call(api)


def test_unexpected_trade_answer_may_have_executed(api, mock):
    mock.add("GET", "/OrderSend", text="<html>ok</html>", content_type="text/html")
    with pytest.raises(UnexpectedResponse) as info:
        api.order_send("EURUSD", "Buy", 0.01)
    assert info.value.may_have_executed


@pytest.mark.parametrize("symbol", ["", " ", "\t", None])
def test_blank_symbols_refused(api, mock, symbol):
    with pytest.raises(ValueError):
        api.get_quote(symbol)
    with pytest.raises(ValueError):
        api.order_send(symbol, "Buy", 0.1)
    with pytest.raises(ValueError):
        api.get_quote_many(["EURUSD", symbol])
    assert mock.requests == []


def test_symbols_sent_as_given(api, mock):
    api.get_quote("GER 40")
    api.get_quote_many(["US30#", " XAUUSD+"])
    assert mock.calls("/GetQuote")[0].q("symbol") == "GER 40"
    assert mock.calls("/GetQuoteMany")[0].q("symbols") == "US30#, XAUUSD+"


def test_negative_unix_time_refused(api, mock):
    with pytest.raises(ValueError):
        api.order_history(-1, None)
    with pytest.raises(ValueError):
        api.order_history(dt.datetime(2026, 1, 1), -5)
    assert mock.requests == []


@pytest.mark.parametrize(
    "path",
    ["/Ping#x", "/Ping?x=1", "/Account Summary", "/Ping\n", "Ping", "//AccountSummary", "/a/../AccountSummary",
     "/./AccountSummary", "/AccountSummary/.", "/AccountSummary/..", "/a//b"],
)  # fmt: skip
def test_call_rejects_bad_paths(api, path):
    with pytest.raises(ValueError):
        api.call(path)


@pytest.mark.parametrize("bad", [" ", "\t", ""])
def test_account_id_validated(mock, bad):
    with pytest.raises(ValueError):
        MetaTraderAPI(API_KEY, bad or None, base_url=mock.url).ping(account_id=bad or " ")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"broker_server": " "},
        {"broker_server": ""},
        {"broker_password": ""},
        {"broker_password": "x" * 201},
        {"broker_password": "pw\nx"},
        {"label": ""},
        {"label": "x" * 81},
    ],
)
def test_seat_inputs_validated_locally(prov, mock, kwargs):
    args = {"broker_server": "Srv", "broker_login": "123", "broker_password": "pw"}
    args.update(kwargs)
    label = args.pop("label", None)
    with pytest.raises(ValueError):
        prov.create_seat(args["broker_server"], args["broker_login"], args["broker_password"], label=label)
    assert mock.requests == []


@pytest.mark.parametrize("seat_id", [" ", "", None, 5])
def test_seat_ids_validated(prov, mock, seat_id):
    with pytest.raises(ValueError):
        prov.get_seat(seat_id)
    assert mock.requests == []


@pytest.mark.parametrize(
    "kw",
    [{"timeout_seconds": math.nan}, {"timeout_seconds": -1}, {"poll": 0}, {"poll": -1}, {"poll": math.inf}],
)
def test_wait_arguments_validated(prov, mock, kw):
    with pytest.raises(ValueError):
        prov.wait_until_active(SEAT, **kw)
    assert mock.requests == []


def test_seat_wrappers_removed(prov, mock):
    assert prov.get_seat(SEAT)["id"] == SEAT
    assert prov.list_seats() == [SEAT_VIEW]
    mock.add("GET", f"/v1/seats/{SEAT}", text="null")
    with pytest.raises(UnexpectedResponse):
        prov.get_seat(SEAT)


def test_read_503_timeout_is_timeout_after_retries(api, mock, sleeps):
    mock.add("GET", "/Ping", status=503, body={"error": "TIMEOUT"}, times=4)
    with pytest.raises(Timeout):
        api.ping()
    assert len(mock.calls("/Ping")) == 4


@pytest.mark.parametrize(
    "call",
    [
        lambda a: a.opened_order(-1),
        lambda a: a.opened_order(""),
        lambda a: a.order_close(1.5),
        lambda a: a.order_close_by(1, -2),
        lambda a: a.history_deals_by_position_id(True),
        lambda a: a.price_history_ex("EURUSD", 1791796502, 0, "M1"),
        lambda a: a.order_history_pagination(orders_per_page=0),
        lambda a: a.order_history_pagination(page_number=0),
    ],
)
def test_integer_arguments_validated_locally(api, mock, call):
    with pytest.raises(ValueError):
        call(api)
    assert mock.requests == []


def test_blank_password_refused(prov, mock):
    with pytest.raises(ValueError):
        prov.create_seat("Srv", "123", "   ")
    assert mock.requests == []


def test_scheme_is_case_insensitive(mock):
    url = mock.url.replace("http://", "HTTP://")
    assert MetaTraderAPI(API_KEY, ACCOUNT, base_url=url).ping() == "pong"


def test_provisioning_get_drop_is_transport_error(prov, mock):
    mock.add("GET", "/v1/seats", drop=True)
    with pytest.raises(TransportError) as info:
        prov.list_seats()
    assert not isinstance(info.value, Timeout) and not info.value.may_have_executed


def test_call_accepts_dotted_names(api, mock):
    mock.add("GET", "/Logs/Journal", body=[])
    assert api.call("/Logs/Journal") == []


def test_digit_string_tickets_accepted(api, mock):
    api.opened_order("123")
    api.order_close("124")
    assert mock.calls("/OpenedOrder")[0].q("ticket") == "123"
    assert mock.calls("/OrderClose")[0].q("ticket") == "124"
    for bad in ("12a", " 12", "-1", "1.5"):
        with pytest.raises(ValueError):
            api.opened_order(bad)


@pytest.mark.parametrize(
    "path", ["/ordersend", "/ORDERCLOSE", "/connectex", "/openTHING", "/marketbookadd", "/symbolselect"]
)
def test_write_prefixes_are_case_insensitive(api, mock, sleeps, path):
    assert policy_for(path, True) == "trade" and is_write_path(path)
    mock.add("GET", path, status=503, body={"error": "TIMEOUT"}, times=2)
    with pytest.raises(Timeout):
        api.call(path, idempotent=True)
    assert len(mock.calls(path)) == 1 and sleeps.calls == []


def test_read_lookup_is_case_sensitive():
    assert policy_for("/OrderHistory") == "read"
    assert policy_for("/orderhistory") == "trade"
    assert policy_for("/orderhistory", True) == "trade"  # blocked by the /Order prefix
