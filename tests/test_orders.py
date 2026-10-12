import datetime as dt
import re

import pytest

from metatraderapi import (
    DONE,
    RETCODES,
    BadRequest,
    Conflict,
    MetaTraderAPI,
    Operation,
    OrderRejected,
    describe_retcode,
    is_filled,
    new_client_order_id,
    validate_client_order_id,
)
from metatraderapi.orders import operation_name

from .mock_server import ACCOUNT, API_KEY, ORDER_FILLED

COID = re.compile(r"^mtapi-[0-9a-f]{24}$")


def test_generated_client_order_id(api, mock):
    api.order_send("EURUSD", Operation.BUY, 0.01)
    api.order_send("EURUSD", Operation.BUY, 0.01)
    ids = [r.q("clientOrderId") for r in mock.calls("/OrderSend")]
    assert all(COID.match(i) for i in ids)
    assert ids[0] != ids[1]
    assert re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", ids[0])


def test_new_client_order_id_format():
    assert COID.match(new_client_order_id())


def test_caller_client_order_id_passed_through(api, mock):
    api.order_send("EURUSD", "Buy", 0.01, client_order_id="sig-7781-acct-3:a.b_c")
    assert mock.calls("/OrderSend")[0].q("clientOrderId") == "sig-7781-acct-3:a.b_c"


@pytest.mark.parametrize("bad", ["", "x" * 65, "has space", "semi;colon", "slash/", "line\n", "ü"])
def test_invalid_client_order_id_rejected_locally(api, mock, bad):
    with pytest.raises(ValueError):
        api.order_send("EURUSD", "Buy", 0.01, client_order_id=bad)
    assert mock.requests == []


def test_validate_client_order_id_limits():
    assert validate_client_order_id("a" * 64) == "a" * 64
    assert validate_client_order_id("A") == "A"
    with pytest.raises(ValueError):
        validate_client_order_id("abc\n")


@pytest.mark.parametrize(
    "value,name",
    [
        (Operation.BUY_LIMIT, "BuyLimit"),
        ("buylimit", "BuyLimit"),
        ("SELLSTOP", "SellStop"),
        (2, "BuyLimit"),
        (0, "Buy"),
        (7, "SellStopLimit"),
        (" Sell ", "Sell"),
    ],
)
def test_operation_names(value, name):
    assert operation_name(value) == name


@pytest.mark.parametrize("bad", ["x", 8, -1, True, None, 1.0])
def test_invalid_operation(bad):
    with pytest.raises(ValueError):
        operation_name(bad)


def test_order_send_params(api, mock):
    api.order_send(
        "EURUSD.m",
        "buystoplimit",
        0.01,
        price=1.1,
        stoploss=1.08,
        takeprofit=1.095,
        slippage=20,
        stop_limit_price=1.0995,
        expiration=dt.datetime(2026, 10, 13, 12, 0, tzinfo=dt.timezone.utc),
        expert_id=42,
        comment="bot-1",
        client_order_id="my-order-0001",
    )
    q = mock.calls("/OrderSend")[0].query
    assert q == {
        "id": [ACCOUNT],
        "symbol": ["EURUSD.m"],
        "operation": ["BuyStopLimit"],
        "volume": ["0.01"],
        "price": ["1.1"],
        "stoploss": ["1.08"],
        "takeprofit": ["1.095"],
        "slippage": ["20"],
        "stopLimitPrice": ["1.0995"],
        "expiration": ["2026-10-13T12:00:00Z"],
        "expertId": ["42"],
        "comment": ["bot-1"],
        "clientOrderId": ["my-order-0001"],
    }


def test_order_send_minimal_params(api, mock):
    api.order_send("EURUSD", "Sell", 0.1)
    q = mock.calls("/OrderSend")[0].query
    assert set(q) == {"id", "symbol", "operation", "volume", "clientOrderId"}
    assert q["operation"] == ["Sell"]


def test_volume_zero_is_sent_not_validated(api, mock):
    mock.add("GET", "/OrderSend", body=dict(ORDER_FILLED, state=10014, ticket=0))
    order = api.order_send("EURUSD", "Buy", 0)
    assert mock.calls("/OrderSend")[0].q("volume") == "0"
    assert not is_filled(order)


def test_filled_order(api):
    order = api.order_send("EURUSD", "Buy", 0.1)
    assert order["state"] == DONE == 10009
    assert is_filled(order)


def test_refusal_is_http_200_and_returned(api, mock):
    mock.add("GET", "/OrderSend", body=dict(ORDER_FILLED, state=10016, ticket=0))
    order = api.order_send("EURUSD", "Buy", 0.1, stoploss=1.0999)
    assert order["state"] == 10016
    assert not is_filled(order)
    assert describe_retcode(order["state"]) == "Invalid stops in the request"


def test_raise_on_reject(api, mock):
    mock.add("GET", "/OrderSend", body=dict(ORDER_FILLED, state=10018, ticket=0))
    with pytest.raises(OrderRejected) as info:
        api.order_send("EURUSD", "Buy", 0.1, raise_on_reject=True)
    assert info.value.retcode == 10018
    assert info.value.order["ticket"] == 0
    assert "Market is closed" in str(info.value)
    # a filled order does not raise
    assert api.order_send("EURUSD", "Buy", 0.1, raise_on_reject=True)["state"] == 10009


def test_client_level_raise_on_reject(mock):
    client = MetaTraderAPI(API_KEY, ACCOUNT, base_url=mock.url, raise_on_reject=True)
    mock.add("GET", "/OrderClose", body=dict(ORDER_FILLED, state=10019))
    with pytest.raises(OrderRejected):
        client.order_close(5)
    mock.add("GET", "/OrderClose", body=dict(ORDER_FILLED, state=10019))
    assert client.order_close(5, raise_on_reject=False)["state"] == 10019


def test_mt4_error_number_in_state(api, mock):
    mock.add("GET", "/OrderSend", body=dict(ORDER_FILLED, state=130))
    order = api.order_send("EURUSD", "Buy", 0.1)
    assert not is_filled(order)
    assert "MT4" in describe_retcode(130)


def test_is_filled_edge_cases():
    assert not is_filled(None)
    assert is_filled({"state": "10009"})  # numeric string accepted (R6)
    assert not is_filled({"state": 10009.5})
    assert is_filled({"state": 10009.0})  # the same JSON number as 10009
    assert not is_filled({"state": " 10009"})
    assert not is_filled({})
    assert not is_filled({"state": True})
    assert not is_filled([])
    assert is_filled({"state": 10009})


def test_retcode_table_is_the_documented_range():
    assert min(RETCODES) == 10004 and max(RETCODES) == 10046
    for code, text in {
        10004: "Requote",
        10006: "Request rejected",
        10013: "Invalid request",
        10014: "Invalid volume in the request",
        10015: "Invalid price in the request",
        10019: "There is not enough money to complete the request",
    }.items():
        assert RETCODES[code] == text
    assert describe_retcode("abc").startswith("unknown")


def test_idempotency_errors(api, mock):
    mock.add(
        "GET",
        "/OrderSend",
        status=409,
        body={"error": "IDEMPOTENCY_UNCERTAIN"},
        headers={"Idempotent-Replay": "true"},
    )
    with pytest.raises(Conflict):
        api.order_send("EURUSD", "Buy", 0.1, client_order_id="dup-1")
    mock.add("GET", "/OrderSend", status=422, body={"error": "IDEMPOTENCY_KEY_REUSED"})
    with pytest.raises(BadRequest):
        api.order_send("EURUSD", "Sell", 0.1, client_order_id="dup-1")
    assert len(mock.calls("/OrderSend")) == 2


def test_idempotent_replay_header_visible(api, mock):
    mock.add("GET", "/OrderSend", body=ORDER_FILLED, headers={"Idempotent-Replay": "true"})
    api.order_send("EURUSD", "Buy", 0.1, client_order_id="again-1")
    assert api.last_headers["idempotent-replay"] == "true"


def test_modify_close_delete_closeby_params(api, mock):
    api.order_modify(11, stoploss=1.07, takeprofit=1.2, price=1.1, stop_limit=1.09, expiration=1791796502)
    api.order_close(12, lots=0.05, price=1.1, slippage=5, comment="part")
    api.order_delete(13)
    api.order_close_by(14, 15)
    assert mock.calls("/OrderModify")[0].query == {
        "id": [ACCOUNT],
        "ticket": ["11"],
        "stoploss": ["1.07"],
        "takeprofit": ["1.2"],
        "price": ["1.1"],
        "expiration": ["1791796502"],
        "stoplimit": ["1.09"],
    }
    assert mock.calls("/OrderClose")[0].query == {
        "id": [ACCOUNT],
        "ticket": ["12"],
        "lots": ["0.05"],
        "price": ["1.1"],
        "slippage": ["5"],
        "comment": ["part"],
    }
    assert mock.calls("/OrderDelete")[0].query == {"id": [ACCOUNT], "ticket": ["13"]}
    assert mock.calls("/OrderCloseBy")[0].query == {"id": [ACCOUNT], "ticket": ["14"], "opposite": ["15"]}
    # close/modify/delete are not de-duplicated by the API: no clientOrderId is invented for them
    assert all("clientOrderId" not in r.query for r in mock.requests if r.path != "/OrderSend")


def test_non_numeric_state_is_not_filled_and_explained(api, mock):
    mock.add("GET", "/OrderSend", body=dict(ORDER_FILLED, state="done"))
    with pytest.raises(OrderRejected, match="unexpected state value 'done'"):
        api.order_send("EURUSD", "Buy", 0.1, raise_on_reject=True)
