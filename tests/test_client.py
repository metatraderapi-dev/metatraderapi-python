import datetime as dt

import pytest

from metatraderapi import DEFAULT_BASE_URL, DEFAULT_MAX_RETRIES, DEFAULT_TIMEOUT, HistoryPage, MetaTraderAPI
from metatraderapi.errors import UnexpectedResponse
from metatraderapi.types import history_page

from .mock_server import ACCOUNT, ACCOUNT_SUMMARY, API_KEY, OTHER_ACCOUNT


def test_defaults():
    assert DEFAULT_BASE_URL == "https://api.metatraderapi.net"
    assert DEFAULT_TIMEOUT == 75.0
    assert DEFAULT_MAX_RETRIES == 3
    client = MetaTraderAPI(API_KEY, ACCOUNT)
    assert client.base_url == "https://api.metatraderapi.net"


def test_auth_header_and_account_id(api, mock):
    assert api.account_summary() == ACCOUNT_SUMMARY
    req = mock.calls("/AccountSummary")[0]
    assert req.method == "GET"
    assert req.headers["x-api-key"] == API_KEY
    assert "authorization" not in req.headers
    assert req.query == {"id": [ACCOUNT]}
    assert req.headers["user-agent"].startswith("metatraderapi-python/")


def test_per_call_account_override(api, mock):
    api.ping(account_id=OTHER_ACCOUNT)
    assert mock.calls("/Ping")[0].q("id") == OTHER_ACCOUNT


def test_account_id_required(mock):
    client = MetaTraderAPI(API_KEY, base_url=mock.url)
    with pytest.raises(ValueError, match="account_id"):
        client.account_summary()
    assert mock.requests == []
    assert client.account_summary(account_id=ACCOUNT)["currency"] == "USD"


def test_api_key_required():
    with pytest.raises(ValueError):
        MetaTraderAPI("", ACCOUNT)


def test_bad_base_url():
    with pytest.raises(ValueError):
        MetaTraderAPI(API_KEY, ACCOUNT, base_url="ftp://x")


def test_ping_returns_json_string(api):
    assert api.ping() == "pong"


def test_rate_limit_headers_exposed(api):
    api.ping()
    assert api.last_headers["x-ratelimit-limit"] == "40"


def test_generic_call(api, mock):
    mock.add("GET", "/SymbolSessions", body={"trade": [], "quote": []})
    assert api.call("/SymbolSessions", {"symbol": "EURUSD", "skip": None}) == {"trade": [], "quote": []}
    req = mock.calls("/SymbolSessions")[0]
    assert req.query == {"id": [ACCOUNT], "symbol": ["EURUSD"]}


@pytest.mark.parametrize("path", ["AccountSummary", "", "https://x/AccountSummary", "/Ping?id=1"])
def test_generic_call_validates_path(api, path):
    with pytest.raises(ValueError):
        api.call(path)


def test_generic_call_keeps_explicit_id(api, mock):
    api.call("/Ping", {"id": OTHER_ACCOUNT})
    assert mock.calls("/Ping")[0].query["id"] == [OTHER_ACCOUNT]


def test_news_has_no_account_id(api, mock):
    assert api.news(country="USD", impact="High")["count"] == 1
    req = mock.calls("/news")[0]
    assert req.query == {"country": ["USD"], "impact": ["High"]}
    assert req.headers["x-api-key"] == API_KEY


def test_connect_state(api, mock):
    # no argument = ALL connections (no ?id=, the default account is not used)
    assert api.connect_state() == {"connections": []}
    # with an id = that one
    assert api.connect_state(OTHER_ACCOUNT)["status"] == "ACTIVE"
    first, second = mock.calls("/ConnectState")
    assert first.query == {}
    assert second.query == {"id": [OTHER_ACCOUNT]}


def test_symbols_and_quotes(api, mock):
    symbols = api.symbol_list()
    quote = api.get_quote(symbols[0])
    assert quote["symbol"] == "EURUSD.m"
    api.get_quote("EURUSD.m", cached=False)
    api.get_quote_many(["EURUSD.m", "GBPUSD.m"])
    api.get_quote_many(("EURUSD.m", "GBPUSD.m"))
    with pytest.raises(ValueError):
        api.get_quote_many("EURUSD.m,GBPUSD.m")  # a list is required
    first, second = mock.calls("/GetQuote")
    assert "cached" not in first.query
    assert second.q("cached") == "0"
    many = mock.calls("/GetQuoteMany")
    assert [r.q("symbols") for r in many] == ["EURUSD.m,GBPUSD.m", "EURUSD.m,GBPUSD.m"]


def test_get_quote_many_rejects_empty(api):
    with pytest.raises(ValueError):
        api.get_quote_many([])


def test_read_helpers_params(api, mock):
    api.symbol_params("EURUSD")
    api.is_trade_session("EURUSD")
    api.opened_order(42)
    api.history_deals_by_position_id(42)
    api.required_margin("EURUSD", 0.1, "sell", 1.1)
    api.price_history("EURUSD", dt.datetime(2026, 10, 1, tzinfo=dt.timezone.utc), 1791796502, "H1")
    api.price_history_ex("EURUSD", "2026-10-01T00:00:00Z", 100, "M1")
    api.order_history_pagination(orders_per_page=50, page_number=2)
    api.account_details()
    api.is_investor()
    api.check_connect()
    api.server_timezone()
    api.history_positions()
    api.balance_history(dt.date(2026, 9, 1))
    assert mock.calls("/SymbolParams")[0].q("symbol") == "EURUSD"
    assert mock.calls("/OpenedOrder")[0].q("ticket") == "42"
    assert mock.calls("/HistoryDealsByPositionId")[0].q("ticket") == "42"
    margin = mock.calls("/RequiredMargin")[0]
    assert (margin.q("symbol"), margin.q("lots"), margin.q("operation"), margin.q("price")) == (
        "EURUSD",
        "0.1",
        "Sell",
        "1.1",
    )
    ph = mock.calls("/PriceHistory")[0]
    assert (ph.q("from"), ph.q("to"), ph.q("timeFrame")) == ("2026-10-01T00:00:00Z", "1791796502", "H1")
    phx = mock.calls("/PriceHistoryEx")[0]
    assert (phx.q("from"), phx.q("numBars"), phx.q("timeFrame")) == ("2026-10-01T00:00:00Z", "100", "M1")
    page = mock.calls("/OrderHistoryPagination")[0]
    assert page.query == {"id": [ACCOUNT], "ordersPerPage": ["50"], "pageNumber": ["2"]}
    assert mock.calls("/BalanceHistory")[0].query == {"id": [ACCOUNT], "from": ["2026-09-01T00:00:00Z"]}
    assert mock.calls("/HistoryPositions")[0].query == {"id": [ACCOUNT]}


def test_order_history_dates_are_utc_iso(api, mock):
    cet = dt.timezone(dt.timedelta(hours=2))
    api.order_history(dt.datetime(2026, 10, 1, 2, 0, tzinfo=cet), dt.datetime(2026, 10, 8, 0, 0))
    api.order_history()
    first, second = mock.calls("/OrderHistory")
    assert first.q("from") == "2026-10-01T00:00:00Z"
    assert first.q("to") == "2026-10-08T00:00:00Z"
    assert second.query == {"id": [ACCOUNT]}


def test_non_json_success_body_returned_as_text(api, mock):
    mock.add("GET", "/Symbols", text="57", content_type="text/plain")
    mock.add("GET", "/Mails", text="<html>ok</html>", content_type="text/html")
    assert api.call("/Symbols") == 57
    assert api.call("/Mails") == "<html>ok</html>"


def test_context_manager(mock):
    with MetaTraderAPI(API_KEY, ACCOUNT, base_url=mock.url) as client:
        assert client.ping() == "pong"


def test_typed_methods_return_real_shapes(api):
    assert api.is_trade_session("EURUSD") is True
    assert api.server_timezone() == 180
    assert api.required_margin("EURUSD", 0.1, "Buy") == 108.73
    assert api.account_details()["marginMode"] == 2
    assert api.symbol_params("EURUSD")["symbolGroup"]["volumeStep"] == 100
    assert api.price_history_ex("EURUSD", 1791796502, 1, "M1")[0]["closePrice"] == 1.15
    balance = api.balance_history()
    assert balance["count"] == 1 and balance["entries"][0]["kind"] == "deposit"
    news = api.news()
    assert set(news) == {"count", "stale", "updatedAt", "events"}
    assert news["events"][0]["impact"] == "High"


def test_order_history_is_a_history_page(api):
    page = api.order_history()
    assert isinstance(page, HistoryPage)
    assert page.partial_response is False
    assert page.orders[0]["closeTimestampUTC"] == 1791799200
    assert list(page) == page.orders and len(page) == 1
    # the raw API object is kept
    assert set(page.raw) == {"orders", "internalDeals", "internalOrders", "action", "partialResponse"}


def test_order_history_pagination_partial(api):
    page = api.order_history_pagination(orders_per_page=1, page_number=1)
    assert isinstance(page, HistoryPage) and page.partial_response is True


@pytest.mark.parametrize("raw", [[{"ticket": 1}], {"partialResponse": True}, "x", None, {"orders": "x"}])
def test_history_page_rejects_other_shapes(raw):
    with pytest.raises(UnexpectedResponse):
        history_page(raw)


def test_repr_hides_key(api):
    assert API_KEY not in repr(api)
    assert API_KEY not in repr(api._http)
