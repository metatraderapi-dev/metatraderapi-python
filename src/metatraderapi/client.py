"""Synchronous REST client for the classic MetaTrader API endpoints."""

from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Union

import requests

from ._http import (
    DEFAULT_BASE_URL,
    DEFAULT_MAX_RETRIES,
    DEFAULT_TIMEOUT,
    READ,
    TRADE,
    Transport,
    default_sleep,
)
from ._params import TimeLike, format_time, join_symbols
from ._paths import NO_ACCOUNT_PATHS, policy_for
from ._secret import API_KEY_PREFIX, check_key
from .errors import OrderRejected, UnexpectedResponse
from .orders import OperationLike, new_client_order_id, operation_name, validate_client_order_id
from .retcodes import describe_retcode, is_filled
from .types import AccountSummary, BalanceHistory, HistoryPage, News, Order, Quote, history_page


def _check_int(value: Any, name: str, minimum: int) -> int:
    """An integer >= ``minimum``. Tickets (``minimum`` 0) may also be given as a string of ASCII digits."""
    if minimum == 0 and isinstance(value, str) and value.isascii() and value.isdigit():
        return int(value)
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum} (got {value!r})")
    return value


def _check_account_id(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"account_id must be a non-blank id (got {value!r})")
    return value


def _check_symbol(symbol: Any) -> str:
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError(f"symbol must be a non-blank broker symbol name (got {symbol!r})")
    return symbol


_UNSET: Any = object()


class MetaTraderAPI:
    """Client for one API key and (optionally) a default account id.

    >>> api = MetaTraderAPI("mt5api_...", "7f123497-63b2-496d-864d-cf3657f73b1f")
    >>> api.account_summary()["equity"]

    Every account method takes an optional ``account_id=`` that overrides the default for that call.
    """

    def __init__(
        self,
        api_key: str,
        account_id: Optional[str] = None,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        raise_on_reject: bool = False,
        session: Optional[requests.Session] = None,
        sleep: Callable[[float], None] = default_sleep,
    ) -> None:
        secret = check_key(api_key, API_KEY_PREFIX, "api_key")
        if account_id is not None:
            account_id = _check_account_id(account_id)
        self.account_id = account_id
        self.raise_on_reject = raise_on_reject
        self._http = Transport(base_url, "x-api-key", secret, "{}", timeout, max_retries, session, sleep)

    # -- plumbing ---------------------------------------------------------------

    @property
    def base_url(self) -> str:
        return self._http.base_url

    @property
    def last_headers(self) -> Mapping[str, str]:
        """Headers of the last answer, e.g. ``x-ratelimit-remaining`` or ``Idempotent-Replay``."""
        return self._http.last_headers

    def __repr__(self) -> str:
        return (
            f"MetaTraderAPI(base_url={self.base_url!r}, account_id={self.account_id!r}, api_key=<redacted>)"
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "MetaTraderAPI":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _account(self, account_id: Optional[str]) -> str:
        value = account_id if account_id is not None else self.account_id
        if not value:
            raise ValueError("account_id is required: pass it to MetaTraderAPI(...) or to this call")
        return _check_account_id(value)

    def call(
        self,
        path: str,
        params: Optional[Mapping[str, Any]] = None,
        *,
        account_id: Optional[str] = None,
        include_account_id: Optional[bool] = None,
        idempotent: Optional[bool] = None,
    ) -> Any:
        """GET any classic endpoint and return the parsed JSON.

        Args:
            path: e.g. ``"/SymbolSessions"``. Must start with ``/``; capitalisation matters.
            params: query parameters; ``None`` values are dropped, lists are comma-joined,
                dates become ISO-8601 UTC.
            account_id: overrides the client's default account for this call.
            include_account_id: send ``?id=`` (default: yes, except for ``/news``).
            idempotent: ``True`` retries an undocumented path like a read. Documented reads are always
                retried on 429/500/503/52x; trade and seat/state paths never are (``idempotent`` is
                ignored for them); every other path is retried only on errors that prove it was not sent.
        """
        if not isinstance(path, str) or not path.startswith("/"):
            raise ValueError('path must start with "/", e.g. "/AccountSummary"')
        if "?" in path or "#" in path:
            raise ValueError("pass query parameters in params; the path must not contain '?' or '#'")
        if any(c.isspace() or ord(c) < 32 for c in path):
            raise ValueError(f"invalid path {path!r}: no spaces or control characters")
        if "//" in path or any(seg in (".", "..") for seg in path.split("/")):
            raise ValueError(f"invalid path {path!r}: no empty, '.' or '..' segments")
        query: Dict[str, Any] = {}
        if include_account_id is None:
            include_account_id = path not in NO_ACCOUNT_PATHS
        if include_account_id and not (params and ("id" in params or "accountId" in params)):
            query["id"] = self._account(account_id)
        if params:
            query.update(params)
        # Trading and seat/state-changing endpoints are never retried like reads, whatever the caller asked.
        kind = READ if policy_for(path, bool(idempotent)) == "read" else TRADE
        return self._http.request("GET", path, kind, params=query)

    def _read(self, path: str, account_id: Optional[str], **params: Any) -> Any:
        return _expect(path, self.call(path, params, account_id=account_id, idempotent=True), False)

    def _trade(
        self, path: str, account_id: Optional[str], raise_on_reject: Optional[bool], **params: Any
    ) -> Any:
        order = _expect(path, self.call(path, params, account_id=account_id, idempotent=False), True)
        check = self.raise_on_reject if raise_on_reject is None else raise_on_reject
        if check and not is_filled(order):
            state = order.get("state") if isinstance(order, Mapping) else None
            if state is None:
                description = "no state in the response"
            elif isinstance(state, int) and not isinstance(state, bool):
                description = describe_retcode(state)
            else:
                description = f"unexpected state value {state!r}: expected the number 10009"
            raise OrderRejected(state, order, description)
        return order

    # -- account ----------------------------------------------------------------

    def account_summary(self, *, account_id: Optional[str] = None) -> AccountSummary:
        """Balance, equity, margin, ``synced`` (False = last known values while reconnecting)."""
        return self._read("/AccountSummary", account_id)

    def account_details(self, *, account_id: Optional[str] = None) -> Dict[str, Any]:
        """``login``, ``userName``, ``server``, ``company``, ``currency``, ``leverage``, ``marginMode``."""
        return self._read("/AccountDetails", account_id)

    def is_investor(self, *, account_id: Optional[str] = None) -> bool:
        """True when the account is connected with the investor (read-only) password."""
        return self._read("/IsInvestor", account_id)

    def check_connect(self, *, account_id: Optional[str] = None) -> bool:
        """True when the account is connected to its broker right now."""
        return self._read("/CheckConnect", account_id)

    def ping(self, *, account_id: Optional[str] = None) -> str:
        """``"pong"``: an end-to-end check of key, account and connection."""
        return self._read("/Ping", account_id)

    def server_timezone(self, *, account_id: Optional[str] = None) -> int:
        """The broker server's offset from UTC in minutes (e.g. ``180`` = UTC+3)."""
        return self._read("/ServerTimezone", account_id)

    def connect_state(self, account_id: Optional[str] = None) -> Dict[str, Any]:
        """Connection status.

        Without an argument: ALL your connections, ``{connections: [...]}`` (``GET /ConnectState``
        without ``id``; the client's default account is not used). With an account id: that one,
        ``{id, status, connected, statusReason, platform, brokerLogin, brokerServer, ...}``.
        """
        if account_id is None:
            return _expect("/ConnectState", self.call("/ConnectState", None, include_account_id=False), False)
        params = {"id": _check_account_id(account_id)}
        return _expect("/ConnectState", self.call("/ConnectState", params), False)

    # -- symbols and quotes -----------------------------------------------------

    def symbol_list(self, *, account_id: Optional[str] = None) -> List[str]:
        """The account's symbol names, exactly as the broker spells them. Resolve names here; never guess."""
        return self._read("/SymbolList", account_id)

    def symbol_params(self, symbol: str, *, account_id: Optional[str] = None) -> Dict[str, Any]:
        """``symbolInfo`` and ``symbolGroup`` (volumes in lots x 10000) of one symbol."""
        return self._read("/SymbolParams", account_id, symbol=_check_symbol(symbol))

    def is_trade_session(self, symbol: str, *, account_id: Optional[str] = None) -> bool:
        """An estimate of whether the symbol can be traded now: True when a price arrived in the last
        2 minutes and the symbol is tradable. It is not the broker's session calendar."""
        return self._read("/IsTradeSession", account_id, symbol=_check_symbol(symbol))

    def get_quote(self, symbol: str, *, cached: bool = True, account_id: Optional[str] = None) -> Quote:
        """``symbol, bid, ask, time, last, volume``. ``cached=False`` bypasses the 250 ms cache."""
        return self._read("/GetQuote", account_id, symbol=_check_symbol(symbol), cached=None if cached else 0)

    def get_quote_many(self, symbols: Union[str, Iterable[str]], *, account_id: Optional[str] = None) -> Any:
        """Quotes of several symbols (sent as ``symbols=A,B``)."""
        return self._read("/GetQuoteMany", account_id, symbols=join_symbols(symbols))

    def required_margin(
        self,
        symbol: str,
        lots: float,
        operation: OperationLike,
        price: Optional[float] = None,
        *,
        account_id: Optional[str] = None,
    ) -> Any:
        """The margin an order would need; compare with ``freeMargin`` of :meth:`account_summary`."""
        return self._read(
            "/RequiredMargin",
            account_id,
            symbol=_check_symbol(symbol),
            lots=lots,
            operation=operation_name(operation),
            price=price,
        )

    # -- price history ------------------------------------------------------------

    def price_history(
        self,
        symbol: str,
        from_: TimeLike,
        to: TimeLike,
        time_frame: Union[str, int],
        *,
        account_id: Optional[str] = None,
    ) -> Any:
        """Bars between ``from_`` and ``to`` (``time_frame`` e.g. ``"M1"``, ``"H1"`` or an MT5 code)."""
        return self._read(
            "/PriceHistory",
            account_id,
            symbol=_check_symbol(symbol),
            **{"from": format_time(from_)},
            to=format_time(to),
            timeFrame=time_frame,
        )

    def price_history_ex(
        self,
        symbol: str,
        from_: TimeLike,
        num_bars: int,
        time_frame: Union[str, int],
        *,
        account_id: Optional[str] = None,
    ) -> Any:
        """The ``num_bars`` bars up to ``from_``, counting backwards (MetaTrader's rule). The API reads
        ``from`` in broker server time."""
        return self._read(
            "/PriceHistoryEx",
            account_id,
            symbol=_check_symbol(symbol),
            **{"from": format_time(from_)},
            numBars=_check_int(num_bars, "num_bars", 1),
            timeFrame=time_frame,
        )

    # -- positions and history ------------------------------------------------------

    def opened_orders(self, *, account_id: Optional[str] = None) -> List[Order]:
        """Open positions and pending orders."""
        return self._read("/OpenedOrders", account_id)

    def opened_order(self, ticket: int, *, account_id: Optional[str] = None) -> Order:
        return self._read("/OpenedOrder", account_id, ticket=_check_int(ticket, "ticket", 0))

    def order_history(
        self,
        from_: Optional[TimeLike] = None,
        to: Optional[TimeLike] = None,
        *,
        account_id: Optional[str] = None,
    ) -> HistoryPage:
        """Closed trades as a :class:`HistoryPage` (``.orders``, ``.partial_response``, ``.raw``).

        Without ``from_``/``to``: the whole history.
        """
        return history_page(self._read("/OrderHistory", account_id, **_range(from_, to)))

    def order_history_pagination(
        self,
        from_: Optional[TimeLike] = None,
        to: Optional[TimeLike] = None,
        orders_per_page: Optional[int] = None,
        page_number: Optional[int] = None,
        *,
        account_id: Optional[str] = None,
    ) -> HistoryPage:
        """Closed trades, paged (defaults 100 per page, page 1). ``partial_response`` True = more pages."""
        return history_page(
            self._read(
                "/OrderHistoryPagination",
                account_id,
                **_range(from_, to),
                ordersPerPage=None
                if orders_per_page is None
                else _check_int(orders_per_page, "orders_per_page", 1),
                pageNumber=None if page_number is None else _check_int(page_number, "page_number", 1),
            ),
            "/OrderHistoryPagination",
        )

    def history_positions(self, *, account_id: Optional[str] = None) -> List[Order]:
        """Closed positions."""
        return self._read("/HistoryPositions", account_id)

    def history_deals_by_position_id(self, ticket: int, *, account_id: Optional[str] = None) -> Any:
        """All deals of one position."""
        return self._read("/HistoryDealsByPositionId", account_id, ticket=_check_int(ticket, "ticket", 0))

    def balance_history(
        self,
        from_: Optional[TimeLike] = None,
        to: Optional[TimeLike] = None,
        *,
        account_id: Optional[str] = None,
    ) -> BalanceHistory:
        """Deposits, withdrawals and other balance operations: ``{entries, count, totals}``."""
        return self._read("/BalanceHistory", account_id, **_range(from_, to))

    def news(self, *, country: Optional[str] = None, impact: Optional[str] = None) -> News:
        """This week's economic calendar: ``{count, stale, updatedAt, events}``. No account id.

        Each event has ``title, country, impact, time, forecast, previous``.
        """
        answer = self.call("/news", {"country": country, "impact": impact}, include_account_id=False)
        return _expect("/news", answer, False)

    # -- trading ------------------------------------------------------------------

    def order_send(
        self,
        symbol: str,
        operation: OperationLike,
        volume: float,
        *,
        price: Optional[float] = None,
        stoploss: Optional[float] = None,
        takeprofit: Optional[float] = None,
        slippage: Optional[int] = None,
        stop_limit_price: Optional[float] = None,
        expiration: Optional[TimeLike] = None,
        expert_id: Optional[int] = None,
        comment: Optional[str] = None,
        client_order_id: Optional[str] = None,
        raise_on_reject: Optional[bool] = None,
        account_id: Optional[str] = None,
    ) -> Order:
        """Place an order. **HTTP 200 does not mean filled: check** :func:`is_filled` (``state == 10009``).

        ``volume`` is in lots; ``stoploss``/``takeprofit``/``price`` are absolute prices; ``slippage`` is in
        points. A ``client_order_id`` is generated when none is given, so a resend never opens a second order.
        With ``raise_on_reject=True`` a broker refusal raises :class:`OrderRejected`.
        """
        coid = (
            validate_client_order_id(client_order_id)
            if client_order_id is not None
            else new_client_order_id()
        )
        return self._trade(
            "/OrderSend",
            account_id,
            raise_on_reject,
            symbol=_check_symbol(symbol),
            operation=operation_name(operation),
            volume=volume,
            price=price,
            stoploss=stoploss,
            takeprofit=takeprofit,
            slippage=slippage,
            stopLimitPrice=stop_limit_price,
            expiration=format_time(expiration) if expiration is not None else None,
            expertId=expert_id,
            comment=comment,
            clientOrderId=coid,
        )

    def order_modify(
        self,
        ticket: int,
        *,
        stoploss: Optional[float] = None,
        takeprofit: Optional[float] = None,
        price: Optional[float] = None,
        expiration: Optional[TimeLike] = None,
        stop_limit: Optional[float] = None,
        raise_on_reject: Optional[bool] = None,
        account_id: Optional[str] = None,
    ) -> Order:
        """Change SL/TP (or price/expiration of a pending order). Omitted values are kept."""
        return self._trade(
            "/OrderModify",
            account_id,
            raise_on_reject,
            ticket=_check_int(ticket, "ticket", 0),
            stoploss=stoploss,
            takeprofit=takeprofit,
            price=price,
            expiration=format_time(expiration) if expiration is not None else None,
            stoplimit=stop_limit,
        )

    def order_close(
        self,
        ticket: int,
        *,
        lots: Optional[float] = None,
        price: Optional[float] = None,
        slippage: Optional[int] = None,
        comment: Optional[str] = None,
        raise_on_reject: Optional[bool] = None,
        account_id: Optional[str] = None,
    ) -> Order:
        """Close a position (``lots`` less than open = partial close). Not de-duplicated by the API."""
        return self._trade(
            "/OrderClose",
            account_id,
            raise_on_reject,
            ticket=_check_int(ticket, "ticket", 0),
            lots=lots,
            price=price,
            slippage=slippage,
            comment=comment,
        )

    def order_delete(
        self, ticket: int, *, raise_on_reject: Optional[bool] = None, account_id: Optional[str] = None
    ) -> Order:
        """Delete a pending order."""
        return self._trade(
            "/OrderDelete", account_id, raise_on_reject, ticket=_check_int(ticket, "ticket", 0)
        )

    def order_close_by(
        self,
        ticket: int,
        opposite: int,
        *,
        raise_on_reject: Optional[bool] = None,
        account_id: Optional[str] = None,
    ) -> Order:
        """Close a position by an opposite position of the same symbol (hedging accounts)."""
        return self._trade(
            "/OrderCloseBy",
            account_id,
            raise_on_reject,
            ticket=_check_int(ticket, "ticket", 0),
            opposite=_check_int(opposite, "opposite", 0),
        )


def _range(from_: Optional[TimeLike], to: Optional[TimeLike]) -> Dict[str, Optional[str]]:
    return {
        "from": format_time(from_) if from_ is not None else None,
        "to": format_time(to) if to is not None else None,
    }


_NUMBER = "number"
_EXPECTED: Dict[str, Any] = {
    "/AccountSummary": dict,
    "/AccountDetails": dict,
    "/IsInvestor": bool,
    "/CheckConnect": bool,
    "/IsTradeSession": bool,
    "/Ping": str,
    "/ServerTimezone": _NUMBER,
    "/ConnectState": dict,
    "/SymbolList": list,
    "/SymbolParams": dict,
    "/GetQuote": dict,
    "/GetQuoteMany": list,
    "/RequiredMargin": _NUMBER,
    "/PriceHistory": list,
    "/PriceHistoryEx": list,
    "/OpenedOrders": list,
    "/OpenedOrder": dict,
    "/OrderHistory": dict,
    "/OrderHistoryPagination": dict,
    "/HistoryPositions": list,
    "/HistoryDealsByPositionId": list,
    "/BalanceHistory": dict,
    "/news": dict,
    "/OrderSend": dict,
    "/OrderModify": dict,
    "/OrderClose": dict,
    "/OrderDelete": dict,
    "/OrderCloseBy": dict,
}


def _expect(path: str, value: Any, trade: bool) -> Any:
    """Raise :class:`UnexpectedResponse` when a typed method's 2xx answer has the wrong shape."""
    want = _EXPECTED.get(path)
    if want is None:
        return value
    if path == "/news" and not (isinstance(value, dict) and isinstance(value.get("events"), list)):
        want = "news"
    if want == "news":
        err = UnexpectedResponse(
            f"unexpected answer from /news: expected an object with an events array, got {value!r:.120}",
            value,
            path,
        )
        raise err
    if want is _NUMBER:
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        name = "a number"
    elif want is int:
        ok = isinstance(value, int) and not isinstance(value, bool)
        name = "an integer"
    else:
        ok = isinstance(value, want)
        name = {dict: "a JSON object", list: "a JSON array", bool: "true/false", str: "a string"}[want]
    if ok:
        return value
    text = f"unexpected answer from {path}: expected {name}, got {type(value).__name__} {value!r:.120}"
    if trade:
        text += " -- the request may have been executed; check /OpenedOrders"
    err = UnexpectedResponse(text, value, path)
    err.may_have_executed = trade
    raise err
