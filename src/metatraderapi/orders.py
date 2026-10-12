"""Order types and ``clientOrderId`` helpers."""

import re
import secrets
from enum import Enum
from typing import Union


class Operation(str, Enum):
    """Order types accepted by ``/OrderSend``. Stop-limit types are MT5 only."""

    BUY = "Buy"
    SELL = "Sell"
    BUY_LIMIT = "BuyLimit"
    SELL_LIMIT = "SellLimit"
    BUY_STOP = "BuyStop"
    SELL_STOP = "SellStop"
    BUY_STOP_LIMIT = "BuyStopLimit"
    SELL_STOP_LIMIT = "SellStopLimit"

    def __str__(self) -> str:
        return self.value


#: Operation names in MetaTrader code order (0 = Buy ... 7 = SellStopLimit).
OPERATION_NAMES = tuple(op.value for op in Operation)
_BY_LOWER = {name.lower(): name for name in OPERATION_NAMES}
_IGNORED = str.maketrans("", "", " _-\t")

OperationLike = Union[Operation, str, int]

#: Allowed ``clientOrderId`` values: 1-64 characters of ``A-Z a-z 0-9 _ . : -``.
CLIENT_ORDER_ID_PATTERN = re.compile(r"[A-Za-z0-9_.:-]{1,64}")


def operation_name(operation: OperationLike) -> str:
    """Return the canonical operation NAME (e.g. ``"BuyLimit"``) sent to the API.

    Accepts an :class:`Operation`, a name in any case with spaces, ``_`` and ``-`` ignored
    (``"BUY_LIMIT"``, ``" buy "``, ``"buy-limit"``), or the MetaTrader code 0-7 (an int).
    """
    if isinstance(operation, Operation):
        return operation.value
    if isinstance(operation, bool):
        raise ValueError(f"invalid operation {operation!r}")
    if isinstance(operation, int):
        if 0 <= operation < len(OPERATION_NAMES):
            return OPERATION_NAMES[operation]
        raise ValueError(f"invalid operation code {operation!r}: use 0-7")
    if isinstance(operation, str):
        key = operation.translate(_IGNORED).lower()
        name = _BY_LOWER.get(key)
        if name is not None:
            return name
    raise ValueError(f"invalid operation {operation!r}: use one of {', '.join(OPERATION_NAMES)}")


def new_client_order_id() -> str:
    """A fresh, random ``clientOrderId``: ``mtapi-`` followed by 24 hex characters."""
    return "mtapi-" + secrets.token_hex(12)


def validate_client_order_id(value: str) -> str:
    """Return ``value`` if it is a valid ``clientOrderId``, else raise ``ValueError``."""
    if not isinstance(value, str) or CLIENT_ORDER_ID_PATTERN.fullmatch(value) is None:
        raise ValueError(f"clientOrderId must be 1-64 characters of A-Z a-z 0-9 _ . : - (got {value!r})")
    return value
