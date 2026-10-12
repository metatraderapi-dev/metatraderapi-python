"""Official Python SDK for MetaTrader API (https://www.metatraderapi.net).

* :class:`MetaTraderAPI`: REST client (``x-api-key`` + ``?id=``) with the documented retry policy.
* :class:`Stream`: async WebSocket stream with reconnect and re-subscribe.
* :class:`ProvisioningClient`: seats and keys with a management key.

MetaTrader is a trademark of MetaQuotes Ltd. MetaTrader API is not affiliated with MetaQuotes.
"""

from ._http import DEFAULT_BASE_URL, DEFAULT_MAX_RETRIES, DEFAULT_TIMEOUT
from ._params import format_time
from ._version import __version__
from .client import MetaTraderAPI
from .errors import (
    CONNECTION_FAULT,
    CONNECTION_NOT_READY,
    CONNECTION_UNREACHABLE,
    ENDPOINT_NOT_AVAILABLE,
    NOT_SENT,
    ApiError,
    AuthError,
    BadRequest,
    Conflict,
    ConnectionNotReady,
    MetaTraderAPIError,
    NotFound,
    OrderRejected,
    PaymentRequired,
    PermissionDenied,
    RateLimited,
    SeatError,
    ServerError,
    StreamClosed,
    StreamRejected,
    Timeout,
    TransportError,
    WaitTimeout,
)
from .orders import Operation, new_client_order_id, validate_client_order_id
from .provisioning import ProvisioningClient
from .retcodes import DONE, RETCODES, describe_retcode, is_filled
from .stream import Frame, FrameType, Stream, StreamState
from .types import HistoryPage

__all__ = [
    "__version__",
    "DEFAULT_BASE_URL",
    "DEFAULT_MAX_RETRIES",
    "DEFAULT_TIMEOUT",
    "MetaTraderAPI",
    "ProvisioningClient",
    "Stream",
    "StreamState",
    "Frame",
    "HistoryPage",
    "FrameType",
    "Operation",
    "new_client_order_id",
    "validate_client_order_id",
    "format_time",
    "DONE",
    "RETCODES",
    "describe_retcode",
    "is_filled",
    "CONNECTION_UNREACHABLE",
    "CONNECTION_NOT_READY",
    "CONNECTION_FAULT",
    "ENDPOINT_NOT_AVAILABLE",
    "NOT_SENT",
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
    "OrderRejected",
    "SeatError",
    "WaitTimeout",
    "StreamClosed",
    "StreamRejected",
]
