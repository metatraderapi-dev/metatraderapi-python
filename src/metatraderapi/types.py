"""Typed shapes of documented responses and stream frames.

These are ``TypedDict``s for editors and type checkers; at runtime every value is a plain ``dict``.
Fields the docs mark as "shortened" may carry more keys than listed here.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional, TypedDict


class AccountSummary(TypedDict, total=False):
    balance: float
    credit: float
    profit: float
    equity: float
    margin: float
    freeMargin: float
    marginLevel: float
    leverage: int
    currency: str
    method: int
    type: str
    isInvestor: bool
    synced: bool
    currencyDigits: int


class Quote(TypedDict, total=False):
    symbol: str
    bid: float
    ask: float
    time: Any
    last: float
    volume: float


class Order(TypedDict, total=False):
    """Order object of the classic endpoints. ``state`` 10009 = done; ``volume`` = lots x 10000."""

    ticket: int
    symbol: str
    orderType: int
    lots: float
    volume: int
    openPrice: float
    stopLoss: float
    takeProfit: float
    expertId: int
    comment: str
    state: int
    openTime: str
    openTimestampUTC: int
    digits: int
    contractSize: float
    requestId: int
    profit: float
    swap: float
    commission: float


class Seat(TypedDict, total=False):
    id: str
    label: str
    platform: str
    status: str
    statusReason: Optional[str]
    brokerLogin: str
    brokerServer: str
    privateHosting: bool
    serverBuilding: bool


class CreatedSeat(TypedDict, total=False):
    seat: Seat
    apiKey: str
    apiKeyId: str
    note: str


class CreatedKey(TypedDict, total=False):
    id: str
    apiKey: str
    readOnly: bool
    accountScoped: bool
    createdAt: str


# -- stream frame payloads ------------------------------------------------------


class QuoteData(TypedDict, total=False):
    symbol: str
    bid: float
    ask: float
    last: float
    volume: float
    volumeReal: float
    flags: int
    flagNames: List[str]
    time: Any
    timeMsc: int
    timeUtc: Any
    timeMscUtc: Optional[int]


class CandleData(TypedDict, total=False):
    symbol: str
    timeframe: str
    time: int
    open: float
    high: float
    low: float
    close: float
    ticks: int
    closed: bool
    partial: bool


class PositionData(TypedDict, total=False):
    ticket: int
    symbol: str
    type: str
    volume: float
    priceOpen: float
    priceCurrent: float
    sl: float
    tp: float
    profit: float


class PendingOrderData(TypedDict, total=False):
    ticket: int
    symbol: str
    type: Any
    volume: float
    priceOpen: float
    priceStopLimit: float
    sl: float
    tp: float
    expiration: Any
    magic: int
    comment: str
    timeSetup: Any
    timeSetupUtc: Any


class TradeData(TypedDict, total=False):
    deal: int
    order: int
    position: int
    ticket: int
    symbol: str
    type: str
    entry: str
    volume: float
    price: float
    commission: float
    swap: float
    profit: float
    fee: float
    magic: int
    expertId: int
    comment: str
    time: Any
    timeUtc: Any


class HeartbeatData(TypedDict, total=False):
    connection: str
    connectionDownSince: Any
    symbols: Dict[str, Dict[str, Any]]


class ErrorData(TypedDict, total=False):
    message: str


class BalanceHistory(TypedDict, total=False):
    """``/BalanceHistory``: deposits, withdrawals and other non-trade balance operations."""

    entries: List[Dict[str, Any]]
    count: int
    totals: Dict[str, float]


class News(TypedDict, total=False):
    """``/news``: this week's economic calendar."""

    count: int
    stale: bool
    updatedAt: Optional[str]
    events: List[Dict[str, Any]]


@dataclass(frozen=True)
class HistoryPage:
    """Answer of ``/OrderHistory`` and ``/OrderHistoryPagination``.

    The API answers ``{orders, internalDeals, internalOrders, action, partialResponse}``; ``raw`` keeps
    that object. Iterating a page iterates its orders.
    """

    orders: List["Order"]
    partial_response: bool = False
    raw: Any = field(default=None, repr=False, compare=False)

    def __iter__(self) -> Iterator["Order"]:
        return iter(self.orders)

    def __len__(self) -> int:
        return len(self.orders)


def history_page(raw: Any, path: str = "/OrderHistory") -> HistoryPage:
    """Build a :class:`HistoryPage`; any other shape raises ``UnexpectedResponse``."""
    from .errors import UnexpectedResponse

    if isinstance(raw, dict) and isinstance(raw.get("orders"), list):
        return HistoryPage(
            orders=list(raw["orders"]), partial_response=raw.get("partialResponse") is True, raw=raw
        )
    raise UnexpectedResponse(
        f"unexpected answer from {path}: expected {{orders, partialResponse}}, got {raw!r:.120}", raw, path
    )
