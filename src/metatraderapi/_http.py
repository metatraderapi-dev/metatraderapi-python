"""Shared HTTP transport with the documented retry policy."""

import time
from typing import Any, Callable, Dict, Mapping, NoReturn, Optional

import requests
import urllib3

from ._params import build_query
from ._secret import Secret
from ._version import __version__
from .errors import (
    CDN_STATUSES,
    NOT_SENT,
    RATE_LIMITED,
    ApiError,
    TransportError,
    TransportTimeout,
    error_from_response,
    is_auth_flood,
)

REDACTED = "<redacted>"

DEFAULT_BASE_URL = "https://api.metatraderapi.net"
DEFAULT_TIMEOUT = 75.0
DEFAULT_MAX_RETRIES = 3
MAX_RETRY_WAIT = 30.0
USER_AGENT = f"metatraderapi-python/{__version__}"

# Retry classes.
READ = "read"
TRADE = "trade"
PROVISIONING = "provisioning"


def should_retry(err: ApiError, kind: str) -> bool:
    """The retry decision of docs/errors.md.

    * Never 400/401/402/403/404/409/422.
    * Never the 429 failed-auth block (it lasts 600 s).
    * Reads: 429, 500, 503 and the CDN statuses 520-524.
    * Trades: 429/503 only when ``error`` proves the request was not sent; never ``TIMEOUT``,
      ``CONNECTION_NOT_READY``, 500 or 52x.
    * Provisioning: ``429 RATE_LIMITED`` only.
    """
    if err.status == 429 and is_auth_flood(err.code):
        return False
    if kind == READ:
        return err.status in (429, 500, 503) or err.status in CDN_STATUSES
    if kind == TRADE:
        return err.status in (429, 503) and err.code in NOT_SENT
    if kind == PROVISIONING:
        return err.status == 429 and err.code == RATE_LIMITED
    return False


def retry_wait(err: ApiError, attempt: int) -> Optional[float]:
    """``Retry-After`` (or ``retryAfterSeconds``) when given, else 1, 2, 4 ... seconds (capped at 30 s).

    Returns None when the server asks for a wait longer than 30 s: the error is raised instead.
    """
    if err.retry_after_seconds is not None:
        if err.retry_after_seconds > MAX_RETRY_WAIT:
            return None
        return max(0.0, err.retry_after_seconds)
    return min(float(2**attempt), MAX_RETRY_WAIT)


def _parse_body(response: requests.Response) -> Any:
    text = response.text
    if not text:
        return None
    try:
        return response.json()
    except ValueError:
        return text


def _never_sent(exc: BaseException) -> bool:
    """True when a requests failure proves the request was not written (DNS, refused, connect timeout, TLS)."""
    if isinstance(exc, (requests.exceptions.ConnectTimeout, requests.exceptions.SSLError)):
        return True
    if isinstance(exc, (requests.exceptions.InvalidURL, requests.exceptions.InvalidHeader)):
        return True
    if isinstance(exc, requests.exceptions.ConnectionError) and not isinstance(
        exc, requests.exceptions.ProxyError
    ):
        seen = set()
        cur: Optional[BaseException] = exc
        while cur is not None and id(cur) not in seen:
            seen.add(id(cur))
            if isinstance(
                cur, (urllib3.exceptions.NewConnectionError, urllib3.exceptions.ConnectTimeoutError)
            ):
                return True
            reason = getattr(cur, "reason", None)
            nxt = reason if isinstance(reason, BaseException) else None
            if nxt is None and cur.args and isinstance(cur.args[0], BaseException):
                nxt = cur.args[0]
            cur = nxt or cur.__cause__ or cur.__context__
    return False


class Transport:
    """One HTTP endpoint with its credential. Never follows redirects; never resends by itself."""

    def __init__(
        self,
        base_url: str,
        auth_header: str,
        secret: Secret,
        auth_format: str,
        timeout: float,
        max_retries: int,
        session: Optional[requests.Session],
        sleep: Callable[[float], None],
    ) -> None:
        if not isinstance(base_url, str) or not base_url.lower().startswith(("https://", "http://")):
            raise ValueError("base_url must start with https:// or http://")
        if any(c.isspace() for c in base_url) or "?" in base_url or "#" in base_url:
            raise ValueError("base_url must not contain spaces, a query or a fragment")
        if isinstance(max_retries, bool) or not isinstance(max_retries, int) or max_retries < 0:
            raise ValueError("max_retries must be an integer >= 0")
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not 0 < timeout < float("inf")
        ):
            raise ValueError("timeout must be a positive number of seconds")
        self.base_url = base_url.rstrip("/")
        self.timeout = float(timeout)
        self.max_retries = max_retries
        self._own_session = session is None
        self.session = session or requests.Session()
        self._auth_header = auth_header
        self._auth_format = auth_format
        self._secret = secret
        self._sleep = sleep
        #: Headers of the last answer (e.g. ``x-ratelimit-remaining``, ``Idempotent-Replay``).
        self.last_headers: Mapping[str, str] = {}

    def __repr__(self) -> str:
        return f"Transport(base_url={self.base_url!r}, credentials=<redacted>)"

    def __reduce__(self) -> NoReturn:
        raise TypeError("clients hold an API key and cannot be pickled")

    def close(self) -> None:
        if self._own_session:
            self.session.close()

    def _headers(self) -> Dict[str, str]:
        return {
            "user-agent": USER_AGENT,
            "accept": "application/json",
            self._auth_header: self._auth_format.format(self._secret.reveal()),
        }

    def _clean(self, text: str) -> str:
        return text.replace(self._secret.reveal(), REDACTED)

    def request(
        self,
        method: str,
        path: str,
        kind: str,
        params: Optional[Mapping[str, Any]] = None,
        json: Any = None,
    ) -> Any:
        url = self.base_url + path
        query = build_query(params)
        attempt = 0
        while True:
            try:
                response = self.session.request(
                    method,
                    url,
                    params=query,
                    json=json,
                    headers=self._headers(),
                    timeout=self.timeout,
                    allow_redirects=False,
                )
            except requests.RequestException as exc:
                text = self._clean(f"{method} {path} failed: {exc}")
                # Reads (incl. provisioning GETs) never executed anything; for trades and provisioning
                # writes, only a failure that proves "not written" is a plain TransportError.
                writes = kind == TRADE or (kind == PROVISIONING and method != "GET")
                if writes and not _never_sent(exc):
                    raise TransportTimeout(
                        text + " -- the request may have been executed; check /OpenedOrders",
                        request_path=path,
                    ) from None
                raise TransportError(text, request_path=path, may_have_executed=False) from None
            self.last_headers = response.headers
            body = _parse_body(response)
            if 200 <= response.status_code < 300:
                return body
            err = error_from_response(response.status_code, body, response.headers, path, trade=kind == TRADE)
            wait = (
                retry_wait(err, attempt) if attempt < self.max_retries and should_retry(err, kind) else None
            )
            if wait is not None:
                self._sleep(wait)
                attempt += 1
                continue
            raise err


def default_sleep(seconds: float) -> None:
    time.sleep(seconds)
