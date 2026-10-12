"""Error codes and exceptions of the MetaTrader API SDK."""

import math
import re
import time
from email.utils import parsedate_to_datetime
from typing import Any, Mapping, Optional

# exact error codes sent by the API
CONNECTION_UNREACHABLE = "TERMINAL_UNREACHABLE"
CONNECTION_NOT_READY = "TERMINAL_NOT_CONNECTED"
CONNECTION_FAULT = "TERMINAL_ERROR"
ENDPOINT_NOT_AVAILABLE = "NOT_ON_THIS_TERMINAL"

# Other documented `error` values (https://www.metatraderapi.net/docs/errors.md).
RATE_LIMITED = "RATE_LIMITED"
TIMEOUT = "TIMEOUT"
ACCOUNT_RESUMING = "ACCOUNT_RESUMING"
NOT_CONNECTED_YET = "this account's API connection isn't connected yet"
BAD_REQUEST = "BAD_REQUEST"
TRADE_REQUEST_ERROR = "TRADE_REQUEST_ERROR"
IDEMPOTENCY_UNCERTAIN = "IDEMPOTENCY_UNCERTAIN"
IDEMPOTENCY_KEY_REUSED = "IDEMPOTENCY_KEY_REUSED"
NO_SUBSCRIPTION = "NO_SUBSCRIPTION"
AUTH_FLOOD = "too many failed auth attempts -- slow down"

#: Errors that prove the request never reached the broker. Only these make a
#: trade call safe to retry (docs/errors.md, "A retry policy that is always safe").
#: ``CONNECTION_NOT_READY`` is not one of them: it can arrive after an order was sent.
NOT_SENT = frozenset(
    {
        RATE_LIMITED,
        CONNECTION_UNREACHABLE,
        ACCOUNT_RESUMING,
        NOT_CONNECTED_YET,
    }
)

#: Statuses of the CDN in front of the API (HTML body). Treated like ``TIMEOUT``.
CDN_STATUSES = frozenset({520, 521, 522, 523, 524})


class MetaTraderAPIError(Exception):
    """Base class of every exception raised by this SDK."""


class ApiError(MetaTraderAPIError):
    """The API answered with an HTTP error status (4xx/5xx).

    Attributes:
        status: HTTP status code.
        code: the body's ``error`` field (a code such as ``RATE_LIMITED`` or a sentence), or None.
        message: the body's ``message`` field, or None.
        body: the parsed JSON body, or the raw text when the body is not JSON.
        retry_after_seconds: ``Retry-After`` header, else body ``retryAfterSeconds``, else None.
        request_path: the path that was called, without the query string.
        may_have_executed: True when a trade may have reached the broker despite the error
            (``TIMEOUT``, CDN 520-524, and on trades ``CONNECTION_NOT_READY`` and 500): check
            ``/OpenedOrders`` before doing anything else.
    """

    may_have_executed = False

    def __init__(
        self,
        status: int,
        code: Optional[str] = None,
        message: Optional[str] = None,
        body: Any = None,
        retry_after_seconds: Optional[float] = None,
        request_path: Optional[str] = None,
        may_have_executed: Optional[bool] = None,
    ) -> None:
        self.status = status
        self.code = code
        self.message = message
        self.body = body
        self.retry_after_seconds = retry_after_seconds
        self.request_path = request_path
        if may_have_executed is not None:
            self.may_have_executed = may_have_executed
        text = f"HTTP {status}"
        if code:
            text += f" {code}"
        if message:
            text += f": {message}"
        if request_path:
            text += f" ({request_path})"
        super().__init__(text)

    @property
    def not_sent(self) -> bool:
        """True when the error proves the request never reached the broker."""
        return self.code in NOT_SENT


class AuthError(ApiError):
    """401 or 403: missing, invalid, revoked or insufficient key. Never retry in a loop."""


class PermissionDenied(AuthError):
    """403: the key may not do this (read-only key, account-scoped key, seat limit, ...)."""


class BadRequest(ApiError):
    """400 or 422: fix the request (``BAD_REQUEST``, ``TRADE_REQUEST_ERROR``, ``IDEMPOTENCY_KEY_REUSED``, ...)."""


class PaymentRequired(ApiError):
    """402: ``NO_SUBSCRIPTION``, ``PAYMENT_FAILED``, ``SUBSCRIPTION_NEEDS_ATTENTION``."""


class NotFound(ApiError):
    """404: unknown account or seat, or no such endpoint."""


class Conflict(ApiError):
    """409, including ``IDEMPOTENCY_UNCERTAIN``: check ``/OpenedOrders`` before sending again with a new id."""


class RateLimited(ApiError):
    """429: ``RATE_LIMITED``, or the failed-auth block of one IP (10 minutes)."""

    @property
    def is_auth_flood(self) -> bool:
        """True for the 10-minute failed-auth block: fix the key, do not retry."""
        return is_auth_flood(self.code)


class ConnectionNotReady(ApiError):
    """503 other than ``TIMEOUT``: the account's connection is not ready or could not be reached."""


class Timeout(ApiError):
    """No answer in time. **The request may have been executed.**

    Raised for 503 ``TIMEOUT``, for the CDN statuses 520-524 and, on trade calls, for 503
    ``CONNECTION_NOT_READY``. For a trade, look at ``/OpenedOrders`` before doing anything else.
    """

    may_have_executed = True


class ServerError(ApiError):
    """500 or 501: an unexpected fault, or an endpoint this account's connection does not offer yet."""


class TransportError(MetaTraderAPIError):
    """The HTTP request failed before an answer arrived (DNS, TLS, reset, client timeout).

    ``may_have_executed`` is True for trade calls: the request may have reached the broker.
    """

    def __init__(self, message: str, request_path: Optional[str] = None, may_have_executed: bool = False):
        self.request_path = request_path
        self.may_have_executed = may_have_executed
        super().__init__(message)


class TransportTimeout(Timeout, TransportError):
    """A trade call failed on the network **after the request was written** (reset, client timeout).

    The order may have been executed: look at ``/OpenedOrders`` before doing anything else. ``status`` is 0.
    Catch it as :class:`Timeout` (like a 503 ``TIMEOUT``) or as :class:`TransportError`.
    """

    def __init__(self, message: str, request_path: Optional[str] = None) -> None:
        ApiError.__init__(self, 0, None, message, None, None, request_path)
        self.request_path = request_path
        self.may_have_executed = True
        self.args = (message,)


class InvalidCredentials(MetaTraderAPIError, ValueError):
    """The API key or management key is malformed (checked locally, before any request).

    The message shows the key masked, never in full.
    """


class UnexpectedResponse(MetaTraderAPIError):
    """A 2xx answer whose body does not have the documented shape (e.g. HTML from a proxy)."""

    def __init__(self, message: str, body: Any = None, request_path: Optional[str] = None) -> None:
        self.body = body
        self.request_path = request_path
        super().__init__(message)


class OrderRejected(MetaTraderAPIError):
    """HTTP 200, but the broker refused the trade: ``state`` (retcode) is not 10009."""

    def __init__(self, retcode: Any, order: Any, description: Optional[str] = None) -> None:
        self.retcode = retcode
        self.order = order
        self.description = description
        text = f"broker refused the request, retcode {retcode}"
        if description:
            text += f" ({description})"
        super().__init__(text)


class SeatError(MetaTraderAPIError):
    """A seat ended in a state from which it will not become ACTIVE by itself (e.g. ``ERROR``)."""

    def __init__(self, seat: Mapping[str, Any]) -> None:
        self.seat = dict(seat)
        self.status = seat.get("status")
        self.status_reason = seat.get("statusReason")
        super().__init__(f"seat {seat.get('id')} is {self.status}: {self.status_reason}")


class WaitTimeout(MetaTraderAPIError, TimeoutError):
    """A wait (e.g. ``wait_until_active``) ran out of time. ``last`` holds the last state seen."""

    def __init__(self, message: str, last: Any = None) -> None:
        self.last = last
        super().__init__(message)


class StreamClosed(MetaTraderAPIError):
    """The stream ended. ``code``/``reason`` are the WebSocket close code and reason, when known."""

    def __init__(self, code: Optional[int], reason: str = "", http_status: Optional[int] = None) -> None:
        self.code = code
        self.reason = reason
        self.http_status = http_status
        if http_status is not None:
            text = f"stream handshake refused with HTTP {http_status} ({code})"
        else:
            text = f"stream closed ({code})"
            if reason:
                text += f": {reason}"
        super().__init__(text)


class StreamRejected(StreamClosed):
    """Close code 1008: authentication, scope, subscription or stream-limit problem. Not reconnected."""


def is_auth_flood(code: Optional[str]) -> bool:
    return isinstance(code, str) and code.startswith("too many failed auth attempts")


_SECONDS = re.compile(r"[0-9]+(?:\.[0-9]+)?")


def parse_retry_after_header(value: Optional[str], now: Optional[float] = None) -> Optional[float]:
    """``Retry-After``: integer or decimal seconds >= 0 (rounded up), or an HTTP-date (seconds until it,
    >= 0). Anything else (``-1``, ``0x10``, ``Infinity``, garbage) is ignored: None."""
    if value is None:
        return None
    text = str(value).strip()
    if _SECONDS.fullmatch(text):
        return float(math.ceil(float(text)))
    if not text or text[0].isdigit() or text[0] in "+-.":
        return None
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if when is None or when.tzinfo is None:
        return None
    current = time.time() if now is None else now
    return float(max(0, math.ceil(when.timestamp() - current)))


def _parse_retry_after(headers: Mapping[str, str], body: Any) -> Optional[float]:
    for name, raw in headers.items():
        if name.lower() == "retry-after":
            seconds = parse_retry_after_header(raw)
            if seconds is not None:
                return seconds
            break
    if isinstance(body, dict):
        raw = body.get("retryAfterSeconds")
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(raw) and raw >= 0:
            return float(math.ceil(raw))
    return None


def error_from_response(
    status: int, body: Any, headers: Mapping[str, str], request_path: str, trade: bool = False
) -> ApiError:
    """Build the matching :class:`ApiError` subclass for an HTTP error answer.

    ``trade=True`` for calls that change the account: errors after which the order may have
    been executed then raise :class:`Timeout` (or carry ``may_have_executed``).
    """
    code = message = None
    if isinstance(body, dict):
        raw_code = body.get("error")
        raw_message = body.get("message")
        code = raw_code if isinstance(raw_code, str) else None
        message = raw_message if isinstance(raw_message, str) else None
    retry_after = _parse_retry_after(headers, body)

    cls: type = ApiError
    if status == 401:
        cls = AuthError
    elif status == 403:
        cls = PermissionDenied
    elif status in (400, 422):
        cls = BadRequest
    elif status == 402:
        cls = PaymentRequired
    elif status == 404:
        cls = NotFound
    elif status == 409:
        cls = Conflict
    elif status == 429:
        cls = RateLimited
    elif status == 503:
        # On a trade, every 503 that does not prove "not sent" (incl. BILLING_UNAVAILABLE, an empty or
        # HTML body) may have been executed.
        if code == TIMEOUT or (trade and code not in NOT_SENT):
            cls = Timeout
        else:
            cls = ConnectionNotReady
    elif status in CDN_STATUSES:
        cls = Timeout
    elif status in (500, 501):
        cls = ServerError
    may_have_executed = True if (trade and status == 500) else None
    return cls(status, code, message, body, retry_after, request_path, may_have_executed)


__all__ = [
    "CONNECTION_UNREACHABLE",
    "CONNECTION_NOT_READY",
    "CONNECTION_FAULT",
    "ENDPOINT_NOT_AVAILABLE",
    "RATE_LIMITED",
    "TIMEOUT",
    "ACCOUNT_RESUMING",
    "NOT_CONNECTED_YET",
    "BAD_REQUEST",
    "TRADE_REQUEST_ERROR",
    "IDEMPOTENCY_UNCERTAIN",
    "IDEMPOTENCY_KEY_REUSED",
    "NO_SUBSCRIPTION",
    "AUTH_FLOOD",
    "NOT_SENT",
    "CDN_STATUSES",
    "MetaTraderAPIError",
    "ApiError",
    "AuthError",
    "PermissionDenied",
    "BadRequest",
    "PaymentRequired",
    "NotFound",
    "Conflict",
    "RateLimited",
    "ConnectionNotReady",
    "Timeout",
    "ServerError",
    "TransportError",
    "TransportTimeout",
    "InvalidCredentials",
    "UnexpectedResponse",
    "parse_retry_after_header",
    "OrderRejected",
    "SeatError",
    "WaitTimeout",
    "StreamClosed",
    "StreamRejected",
    "error_from_response",
    "is_auth_flood",
]
