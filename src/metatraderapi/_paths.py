"""Retry classes and default-id rules of the classic endpoints.

Shared by the Python, Node.js and Java SDKs (the lists are identical in all three; generated from
https://www.metatraderapi.net/openapi.json):

* READ_PATHS: the spec's GET endpoints that only read, plus ``/news``. Retried like reads.
* WRITE_PATHS: trades and endpoints that create or change paid seats or state. Always the trade policy
  (only errors that prove "not sent" are retried); ``idempotent=True`` is ignored for them.
* WRITE_PREFIXES: ``idempotent=True`` is also ignored for any other path starting with one of these
  (for example the documented endpoint that opens a chart with an EA).
* Any other path uses the trade policy unless the caller passes ``idempotent=True``.
"""

#: 88 documented read paths.
READ_PATHS = frozenset(
    {
        "/Account",
        "/AccountSummary",
        "/AccountDetails",
        "/IsInvestor",
        "/OpenedOrders",
        "/OpenedOrder",
        "/OpenedOrdersTickets",
        "/ClosedOrders",
        "/Symbols",
        "/SymbolList",
        "/GetQuote",
        "/GetQuoteMany",
        "/MarketWatchMany",
        "/SymbolParams",
        "/SymbolParamsMany",
        "/SymbolSessions",
        "/ServerTimezone",
        "/IsTradeSession",
        "/IsTradeSessionMany",
        "/IsQuoteSession",
        "/IsQuoteSessionMany",
        "/GetTickValueMany",
        "/TickValueWithSize",
        "/RequiredMargin",
        "/ServerTimezoneInfo",
        "/CheckConnect",
        "/Mails",
        "/Ping",
        "/OrderHistory",
        "/PendingOrderHistory",
        "/BalanceHistory",
        "/OrderHistoryPagination",
        "/HistoryDealsByPositionId",
        "/HistoryPositions",
        "/HistoryPositionsByCloseTime",
        "/PriceHistory",
        "/PriceHistoryMany",
        "/PriceHistoryToday",
        "/PriceHistoryTodayMany",
        "/PriceHistoryMonth",
        "/PriceHistoryMonthMany",
        "/PriceHistoryHighLow",
        "/PriceHistoryEx",
        "/PriceHistoryExMany",
        "/Quote",
        "/EquityHistory",
        "/TradeStats",
        "/TradeStatsEquityHistory",
        "/OrdersHistory",
        "/AllHistoryOrders",
        "/DepositsWithdrawals",
        "/AccountHistory",
        "/PositionsHistory",
        "/QuoteMany",
        "/QuoteHistory",
        "/ConnectState",
        "/ConnectionStatus",
        "/GetId",
        "/GetBrokerServersByBrokerName",
        "/NewEndpoint",
        "/AccountInfoDouble",
        "/AccountInfoInteger",
        "/AccountInfoString",
        "/SymbolInfoDouble",
        "/SymbolInfoInteger",
        "/SymbolInfoString",
        "/SymbolInfoTick",
        "/SymbolInfoMarginRate",
        "/SymbolsTotal",
        "/SymbolExist",
        "/SymbolName",
        "/SymbolIsSynchronized",
        "/PositionsTotal",
        "/TradeUnrealizedPL",
        "/OrderCalcMargin",
        "/OrderCheck",
        "/OrderCalcProfit",
        "/SymbolInfoSessionQuote",
        "/SymbolInfoSessionTrade",
        "/Logs/Journal",
        "/Logs/Experts",
        "/DemoAccount/FindCompanies",
        "/DemoAccount/ServersAndAccountTypes",
        "/MarketBookGet",
        "/Screenshot",
        "/CopyTicks",
        "/GetEaParams",
        "/news",
    }
)

#: Trades and seat/state-changing endpoints.
WRITE_PATHS = frozenset(
    {
        "/OrderSend",
        "/OrderSendSafe",
        "/OrderSendWithoutChecks",
        "/OrderModify",
        "/OrderModifySafe",
        "/OrderClose",
        "/OrderCloseSafe",
        "/OrderDelete",
        "/OrderCloseBy",
        "/OrderCloseDelete",
        "/ConnectEx",
        "/Connect",
        "/ConnectProxy",
        "/ConnectByToken",
        "/Reconnect",
        "/Disconnect",
        "/DemoAccount/Open",
        "/EaUpload",
        "/MarketBookAdd",
        "/MarketBookRelease",
        "/SymbolSelect",
    }
)

#: ``idempotent=True`` is ignored for paths starting with one of these (compared case-insensitively, so
#: ``/ordersend`` can never get the read policy).
WRITE_PREFIXES = (
    "/Order",
    "/Connect",
    "/Disconnect",
    "/Reconnect",
    "/DemoAccount/Open",
    "/EaUpload",
    "/Open",
    "/MarketBook",
    "/SymbolSelect",
)

#: Paths documented without an ``id`` parameter, plus ``/news``: no default account id is added.
NO_ACCOUNT_PATHS = frozenset(
    {
        "/news",
        "/ConnectEx",
        "/Connect",
        "/ConnectProxy",
        "/ConnectState",
        "/ConnectionStatus",
        "/GetBrokerServersByBrokerName",
        "/NewEndpoint",
        "/EaUpload",
    }
)

READ = "read"
TRADE = "trade"


def policy_for(path: str, idempotent: bool = False) -> str:
    """The retry policy :meth:`MetaTraderAPI.call` uses for ``path``: ``"read"`` or ``"trade"``."""
    if path in WRITE_PATHS:
        return TRADE
    if path in READ_PATHS:  # exact, case-sensitive
        return READ
    if idempotent and not _has_write_prefix(path):
        return READ
    return TRADE


_WRITE_PREFIXES_LOWER = tuple(p.lower() for p in WRITE_PREFIXES)


def _has_write_prefix(path: str) -> bool:
    return path.lower().startswith(_WRITE_PREFIXES_LOWER)


def is_read_path(path: str) -> bool:
    return path in READ_PATHS


def is_write_path(path: str) -> bool:
    """True for paths whose trade policy ``idempotent=True`` can never change."""
    return path in WRITE_PATHS or (path not in READ_PATHS and _has_write_prefix(path))
