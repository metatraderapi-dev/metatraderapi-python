"""Query-parameter encoding."""

import datetime as _dt
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from typing import Any, Iterable, List, Mapping, Optional, Tuple, Union

#: Numbers above this are unix milliseconds, not seconds.
MS_THRESHOLD = 1e11

TimeLike = Union[_dt.datetime, _dt.date, int, float, str]


def format_time(value: TimeLike) -> str:
    """Encode a point in time for the API.

    * ``datetime``: converted to UTC and sent as ISO-8601, e.g. ``2026-10-01T00:00:00Z``.
      A naive ``datetime`` (no ``tzinfo``) is taken to be UTC already.
    * ``date``: midnight UTC of that day.
    * ``int`` / ``float``: unix seconds (fractions are dropped). A number above ``1e11`` is taken to be
      unix **milliseconds** (``1e11`` seconds is the year 5138) and converted to seconds.
    * ``str``: sent unchanged (ISO-8601 or unix seconds).
    """
    if isinstance(value, bool):
        raise TypeError("a time cannot be a bool")
    if isinstance(value, _dt.datetime):
        if value.tzinfo is not None and value.utcoffset() is not None:
            value = value.astimezone(_dt.timezone.utc)
        return value.strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(value, _dt.date):
        return f"{value.isoformat()}T00:00:00Z"
    if isinstance(value, (int, float)):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("a time cannot be NaN or infinite")
        if value < 0:
            raise ValueError(f"a unix time cannot be negative (got {value!r})")
        if value > MS_THRESHOLD:
            return str(int(value // 1000))
        return str(int(value))
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("empty time string")
        return text
    raise TypeError(f"unsupported time value {value!r}")


MAX_DECIMALS = 10


def format_number(value: Union[int, float, Decimal]) -> str:
    """Plain decimal text: never scientific notation, at most 10 decimals (rounded half-even), trailing
    zeros trimmed, never ``-0``. NaN and infinities are refused (``ValueError``)."""
    if isinstance(value, bool):
        raise TypeError("a number cannot be a bool")
    if isinstance(value, int):
        return str(value)
    dec = value if isinstance(value, Decimal) else Decimal(repr(float(value)))
    if not dec.is_finite():
        raise ValueError(f"numbers must be finite (got {value!r})")
    with localcontext() as ctx:
        ctx.prec = 1000
        dec = dec.quantize(Decimal(1).scaleb(-MAX_DECIMALS), rounding=ROUND_HALF_EVEN)
    text = format(dec, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in ("", "-0", "-"):
        text = "0"
    return text


def format_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (_dt.datetime, _dt.date)):
        return format_time(value)
    if isinstance(value, (int, float, Decimal)):
        return format_number(value)
    if isinstance(value, (list, tuple)):
        return ",".join(format_value(v) for v in value)
    return str(value)


def join_symbols(symbols: Union[str, Iterable[str]]) -> str:
    """Comma-join symbol names. Names are sent as given (not trimmed); blank names are refused."""
    if isinstance(symbols, str) or not isinstance(symbols, (list, tuple)):
        raise ValueError("symbols must be a non-empty list of names, e.g. ['EURUSD', 'GBPUSD']")
    items = list(symbols)
    if not items:
        raise ValueError("symbols must be a non-empty list of names")
    for item in items:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"every symbol must be a non-blank name (got {item!r})")
    return ",".join(items)


def build_query(params: Optional[Mapping[str, Any]]) -> List[Tuple[str, str]]:
    """Drop ``None`` values and encode the rest as strings."""
    if not params:
        return []
    return [(str(k), format_value(v)) for k, v in params.items() if v is not None]
