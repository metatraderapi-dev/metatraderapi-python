"""Live smoke test against production. Skipped unless MTAPI_KEY and MTAPI_ID are set.

Uses only: ping, account_summary, symbol_list, get_quote(first symbol), opened_orders,
order_history(last 7 days), 10 s of streamed quotes, and ONE zero-risk trade-path check:
order_send with volume 0, which is refused (HTTP 200 with state != 10009, or 400
TRADE_REQUEST_ERROR) and opens no position.
Run it against a broker demo account.
"""

import asyncio
import datetime as dt
import os

import pytest

from metatraderapi import BadRequest, HistoryPage, MetaTraderAPI, Stream, is_filled

KEY = os.environ.get("MTAPI_KEY")
ACCOUNT = os.environ.get("MTAPI_ID")
BASE_URL = os.environ.get("MTAPI_BASE_URL", "https://api.metatraderapi.net")

pytestmark = pytest.mark.skipif(
    not (KEY and ACCOUNT), reason="set MTAPI_KEY and MTAPI_ID to run the live smoke test"
)


@pytest.fixture(scope="module")
def live():
    client = MetaTraderAPI(KEY, ACCOUNT, base_url=BASE_URL)
    yield client
    client.close()


@pytest.fixture(scope="module")
def first_symbol(live):
    symbols = live.symbol_list()
    assert isinstance(symbols, list) and symbols
    return symbols[0]


def test_ping(live):
    assert live.ping() == "pong"


def test_account_summary(live):
    summary = live.account_summary()
    assert "balance" in summary and "currency" in summary


def test_quote(live, first_symbol):
    quote = live.get_quote(first_symbol)
    assert quote["symbol"] == first_symbol


def test_opened_orders_and_history(live):
    assert isinstance(live.opened_orders(), list)
    now = dt.datetime.now(dt.timezone.utc)
    page = live.order_history(now - dt.timedelta(days=7), now)
    assert isinstance(page, HistoryPage)
    assert isinstance(page.orders, list) and isinstance(page.partial_response, bool)
    assert isinstance(page.raw, dict) and "orders" in page.raw and "partialResponse" in page.raw


def test_stream_quotes_for_10_seconds(first_symbol):
    async def main():
        frames = []
        async with Stream(KEY, ACCOUNT, base_url=BASE_URL) as stream:
            await stream.subscribe(first_symbol)
            loop = asyncio.get_running_loop()
            end = loop.time() + 10
            while loop.time() < end:
                try:
                    frames.append(await stream.recv(timeout=end - loop.time()))
                except asyncio.TimeoutError:
                    break
            return frames, stream.connections

    frames, connections = asyncio.run(main())
    # Quotes depend on market hours and the POSITIONS/ORDERS snapshots are MT5-only, so only the
    # connection itself is asserted; every received frame must be a parsed object frame.
    assert connections >= 1
    assert all(f.type for f in frames)


def test_volume_zero_order_is_refused(live, first_symbol):
    before = {o.get("ticket") for o in live.opened_orders()}
    try:
        order = live.order_send(first_symbol, "Buy", 0, comment="sdk-smoke-volume-0")
    except BadRequest as err:  # the API may refuse it before the broker does
        assert err.code == "TRADE_REQUEST_ERROR", err
    else:
        # or HTTP 200 with the broker's refusal in state
        assert isinstance(order, dict)
        assert not is_filled(order), f"volume 0 must be refused, got {order}"
    after = {o.get("ticket") for o in live.opened_orders()}
    assert after <= before, "no position may be opened"
