import datetime as dt
from decimal import Decimal

import pytest

from metatraderapi import format_time
from metatraderapi._params import build_query, format_number, join_symbols


def test_format_time_aware_datetime_converted_to_utc():
    t = dt.datetime(2026, 10, 1, 5, 30, 15, 999, tzinfo=dt.timezone(dt.timedelta(hours=3)))
    assert format_time(t) == "2026-10-01T02:30:15Z"


def test_format_time_naive_is_utc():
    assert format_time(dt.datetime(2026, 10, 1)) == "2026-10-01T00:00:00Z"


def test_format_time_date_and_numbers_and_strings():
    assert format_time(dt.date(2026, 10, 1)) == "2026-10-01T00:00:00Z"
    assert format_time(1791796502) == "1791796502"
    assert format_time(1791796502.9) == "1791796502"
    assert format_time(" 2026-10-01T00:00:00Z ") == "2026-10-01T00:00:00Z"


@pytest.mark.parametrize("bad", [True, None, [1], ""])
def test_format_time_rejects(bad):
    with pytest.raises((TypeError, ValueError)):
        format_time(bad)


def test_format_number_never_scientific():
    assert format_number(0.01) == "0.01"
    assert format_number(1e-05) == "0.00001"
    assert format_number(100.0) == "100"
    assert format_number(Decimal("1.08000")) == "1.08"
    assert format_number(0) == "0"
    assert format_number(0.0) == "0"


def test_build_query():
    assert build_query({"a": None, "b": True, "c": [1, 2], "d": "x", "e": 0.5}) == [
        ("b", "true"),
        ("c", "1,2"),
        ("d", "x"),
        ("e", "0.5"),
    ]
    assert build_query(None) == []


def test_join_symbols():
    assert join_symbols(("EURUSD", "GBPUSD")) == "EURUSD,GBPUSD"
    with pytest.raises(ValueError):
        join_symbols(["EURUSD", " "])


def test_format_time_milliseconds_become_seconds():
    assert format_time(1759276800000) == "1759276800"
    assert format_time(1759276800000.9) == "1759276800"
    assert format_time(1759276800.9) == "1759276800"
    assert format_time(99_999_999_999) == "99999999999"  # just below 1e11: still seconds
    with pytest.raises(ValueError):
        format_time(float("nan"))


def test_order_history_sends_seconds_for_ms(api, mock):
    api.order_history(1759276800000, 1759363200000)
    req = mock.calls("/OrderHistory")[0]
    assert (req.q("from"), req.q("to")) == ("1759276800", "1759363200")
