"""Broker result codes (``state`` on the classic trading endpoints).

``10009`` is the only success code on the classic endpoints. The texts below are
the MT5 trade-server return codes 10004-10046. On an MT4 account a refused order
carries the MT4 error number in ``state`` instead (for example 130 invalid stops,
134 not enough money, 132 market closed); those are not listed here.
"""

from typing import Any, Dict, Mapping

#: Success: the order is placed or filled.
DONE = 10009

#: MT5 return codes and their meaning.
RETCODES: Dict[int, str] = {
    10004: "Requote",
    10006: "Request rejected",
    10007: "Request canceled by trader",
    10008: "Order placed",
    10009: "Request completed",
    10010: "Only part of the request was completed",
    10011: "Request processing error",
    10012: "Request canceled by timeout",
    10013: "Invalid request",
    10014: "Invalid volume in the request",
    10015: "Invalid price in the request",
    10016: "Invalid stops in the request",
    10017: "Trade is disabled",
    10018: "Market is closed",
    10019: "There is not enough money to complete the request",
    10020: "Prices changed",
    10021: "There are no quotes to process the request",
    10022: "Invalid order expiration date in the request",
    10023: "Order state changed",
    10024: "Too frequent requests",
    10025: "No changes in request",
    10026: "Autotrading disabled by server",
    10027: "Algo trading disabled in the client",
    10028: "Request locked for processing",
    10029: "Order or position frozen",
    10030: "Invalid order filling type",
    10031: "No connection with the trade server",
    10032: "Operation is allowed only for live accounts",
    10033: "The number of pending orders has reached the limit",
    10034: "The volume of orders and positions for the symbol has reached the limit",
    10035: "Incorrect or prohibited order type",
    10036: "Position with the specified POSITION_IDENTIFIER has already been closed",
    10038: "A close volume exceeds the current position volume",
    10039: "A close order already exists for a specified position",
    10040: "The number of open positions has reached the limit",
    10041: "The pending order activation request is rejected, the order is canceled",
    10042: "Only long positions are allowed",
    10043: "Only short positions are allowed",
    10044: "Only position closing is allowed",
    10045: "Position closing is allowed only by FIFO rule",
    10046: "Opposite positions on a single symbol are disabled",
}


def describe_retcode(code: Any) -> str:
    """Human-readable meaning of a ``state`` value."""
    try:
        number = int(code)
    except (TypeError, ValueError):
        return f"unknown result code {code!r}"
    text = RETCODES.get(number)
    if text is not None:
        return text
    return f"unknown result code {number} (on MT4 accounts this is the MT4 error number)"


def is_filled(order: Any) -> bool:
    """True when a trade answer reports success: ``state`` is the number 10009 (``10009.0`` and the
    numeric string ``"10009"`` are accepted too). ``10009.5``, ``True`` or a missing state are not filled.

    HTTP 200 alone does not mean the order was filled: always check this.
    """
    if not isinstance(order, Mapping):
        return False
    state = order.get("state")
    if isinstance(state, bool):
        return False
    if isinstance(state, int):
        return state == DONE
    if isinstance(state, float):  # JSON 10009.0 is the same number as 10009 (as in JavaScript)
        return state == DONE
    return isinstance(state, str) and state == str(DONE)
