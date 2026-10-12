"""Provisioning client: create and remove seats and API keys with a management key."""

import math
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Union
from urllib.parse import quote

import requests

from ._http import (
    DEFAULT_BASE_URL,
    DEFAULT_MAX_RETRIES,
    DEFAULT_TIMEOUT,
    PROVISIONING,
    Transport,
    default_sleep,
)
from ._secret import MANAGEMENT_KEY_PREFIX, check_key
from .errors import SeatError, UnexpectedResponse, WaitTimeout
from .types import CreatedKey, CreatedSeat, Seat

#: Seat states that continue by themselves.
IN_PROGRESS_STATES = frozenset({"PENDING", "CONNECTING", "BUILDING_SERVER"})
ACTIVE = "ACTIVE"


def _seat_path(seat_id: str, suffix: str = "") -> str:
    if not isinstance(seat_id, str) or not seat_id.strip():
        raise ValueError(f"seat id must be a non-blank id (got {seat_id!r})")
    return f"/v1/seats/{quote(seat_id, safe='')}{suffix}"


def _compact(values: Mapping[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in values.items() if v is not None}


class ProvisioningClient:
    """Seats and keys for your own users, authenticated with a management key (``mt5mgmt_...``).

    Sent as ``Authorization: Bearer <key>``. Keep management keys on your server. Calls are never
    retried, except on ``429 RATE_LIMITED`` (the request was not executed); other 429 answers such as
    "too many pending purchases" are raised at once.
    """

    def __init__(
        self,
        management_key: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        session: Optional[requests.Session] = None,
        sleep: Callable[[float], None] = default_sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        secret = check_key(management_key, MANAGEMENT_KEY_PREFIX, "management_key")
        self._http = Transport(
            base_url, "authorization", secret, "Bearer {}", timeout, max_retries, session, sleep
        )
        self._sleep = sleep
        self._clock = clock

    def __repr__(self) -> str:
        return f"ProvisioningClient(base_url={self._http.base_url!r}, management_key=<redacted>)"

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "ProvisioningClient":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _req(self, method: str, path: str, body: Any = None) -> Any:
        return self._http.request(method, path, PROVISIONING, json=body)

    # -- seats ----------------------------------------------------------------------

    def create_seat(
        self,
        broker_server: str,
        broker_login: str,
        broker_password: str,
        *,
        platform: Optional[str] = None,
        label: Optional[str] = None,
        private_hosting: Optional[bool] = None,
        region: Optional[str] = None,
    ) -> CreatedSeat:
        """``POST /v1/seats``. Creates a **paid** seat. Returns ``{seat, apiKey, apiKeyId, note}``.

        ``apiKey`` is returned only here: store it. ``seat["id"]`` is the account id for ``?id=``.
        ``broker_login`` is the numeric account number (digits only, not an email); checked locally.
        """
        login = _check_login(broker_login)
        if not isinstance(broker_server, str) or not broker_server.strip():
            raise ValueError("broker_server must be the broker's server name (non-blank)")
        _check_password(broker_password)
        if label is not None:
            _check_label(label)
        body = _compact(
            {
                "brokerServer": broker_server,
                "brokerLogin": login,
                "brokerPassword": broker_password,
                "platform": platform,
                "label": label,
                "privateHosting": private_hosting,
                "region": region,
            }
        )
        return self._req("POST", "/v1/seats", body)

    def get_seat(self, seat_id: str) -> Seat:
        """``GET /v1/seats/{id}``: returns the seat object (the API's ``{seat}`` wrapper is removed)."""
        path = _seat_path(seat_id)
        answer = self._req("GET", path)
        if isinstance(answer, dict) and isinstance(answer.get("seat"), dict):
            return answer["seat"]
        raise UnexpectedResponse(
            f"unexpected answer from GET {path}: expected {{seat}}, got {answer!r:.120}", answer, path
        )

    def list_seats(self) -> List[Seat]:
        """``GET /v1/seats``: returns the list of seats (the API's ``{seats}`` wrapper is removed)."""
        answer = self._req("GET", "/v1/seats")
        if isinstance(answer, dict) and isinstance(answer.get("seats"), list):
            return answer["seats"]
        raise UnexpectedResponse(
            f"unexpected answer from GET /v1/seats: expected {{seats}}, got {answer!r:.120}",
            answer,
            "/v1/seats",
        )

    def delete_seat(self, seat_id: str) -> Dict[str, Any]:
        """``DELETE /v1/seats/{id}``. The seat stays paid until the end of its period."""
        return self._req("DELETE", _seat_path(seat_id))

    def create_key(
        self,
        seat_id: str,
        *,
        label: Optional[str] = None,
        read_only: Optional[bool] = None,
        account_scoped: Optional[bool] = None,
    ) -> CreatedKey:
        if label is not None:
            _check_label(label)
        """``POST /v1/seats/{id}/keys`` -> ``{id, apiKey, readOnly, accountScoped, createdAt}``.

        For a browser or an end user, use ``read_only=True, account_scoped=True``.
        """
        body = _compact({"label": label, "readOnly": read_only, "accountScoped": account_scoped})
        return self._req("POST", _seat_path(seat_id, "/keys"), body)

    # -- billing ----------------------------------------------------------------------

    def balance(self) -> Dict[str, Any]:
        """``GET /v1/balance``: subscription status, seats in use, paid seats, price."""
        return self._req("GET", "/v1/balance")

    def seat_capacity(self) -> Dict[str, Any]:
        """``GET /v1/seat-capacity`` -> ``{paid, used, available, privateHostingAvailable}``."""
        return self._req("GET", "/v1/seat-capacity")

    def buy_seat_capacity(self, count: int, private_hosting: Optional[bool] = None) -> Dict[str, Any]:
        """``POST /v1/seat-capacity/buy``: buys seats ahead of time (**charged now**). ``count`` 1-100."""
        _check_count(count)
        return self._req(
            "POST", "/v1/seat-capacity/buy", _compact({"count": count, "privateHosting": private_hosting})
        )

    def release_seat_capacity(self, count: int, private_hosting: Optional[bool] = None) -> Dict[str, Any]:
        """``POST /v1/seat-capacity/release``: releases unused paid seats (effective now, no credit)."""
        _check_count(count)
        return self._req(
            "POST", "/v1/seat-capacity/release", _compact({"count": count, "privateHosting": private_hosting})
        )

    # -- waiting ------------------------------------------------------------------------

    def wait_until_active(
        self, seat_id: str, timeout_seconds: float = 180.0, poll: float = 3.0
    ) -> Dict[str, Any]:
        """Poll ``GET /v1/seats/{id}`` until the seat is ``ACTIVE`` and return the seat object.

        Raises:
            SeatError: the seat reached ``ERROR`` (see ``status_reason``) or another state that does not
                continue by itself.
            WaitTimeout: still not ``ACTIVE`` after ``timeout_seconds``.
        """
        if not _finite_number(timeout_seconds) or timeout_seconds < 0:
            raise ValueError(f"timeout_seconds must be a finite number >= 0 (got {timeout_seconds!r})")
        if not _finite_number(poll) or poll <= 0:
            raise ValueError(f"poll must be a finite number of seconds > 0 (got {poll!r})")
        _seat_path(seat_id)
        deadline = self._clock() + timeout_seconds
        seat: Dict[str, Any] = {}
        while True:
            seat = self.get_seat(seat_id)
            status = seat.get("status")
            if status == ACTIVE:
                return seat
            if status not in IN_PROGRESS_STATES:
                raise SeatError(seat)
            remaining = deadline - self._clock()
            if remaining <= 0:
                raise WaitTimeout(
                    f"seat {seat_id} not ACTIVE after {timeout_seconds:g} s (status {status})", seat
                )
            self._sleep(min(poll, remaining))


def _finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _check_password(password: Any) -> None:
    if (
        not isinstance(password, str)
        or not password.strip()
        or not 1 <= len(password) <= 200
        or any(c in password for c in "\r\n\0")
    ):
        raise ValueError("broker_password must be 1-200 characters without line breaks")


def _check_label(label: Any) -> None:
    if not isinstance(label, str) or not 1 <= len(label) <= 80:
        raise ValueError("label must be 1-80 characters")


def _check_count(count: int) -> None:
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 100:
        raise ValueError("count must be an integer from 1 to 100")


def _check_login(login: Union[str, int]) -> str:
    if isinstance(login, bool):
        raise ValueError("broker_login must be the numeric account number")
    text = str(login) if isinstance(login, (str, int)) else ""
    if not text.isascii() or not text.isdigit():
        raise ValueError(f"broker_login must be the numeric account number, digits only (got {login!r})")
    return text
