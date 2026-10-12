"""Holding API keys so they never show up in repr, vars, pickles, logs or error messages."""

import re
from typing import Any, NoReturn

from .errors import InvalidCredentials

API_KEY_PREFIX = "mt5api_"
MANAGEMENT_KEY_PREFIX = "mt5mgmt_"
_KEY_BODY = re.compile(r"[A-Za-z0-9_-]+")


def mask(key: Any) -> str:
    """A safe description of a key: its known prefix and length, nothing else."""
    if not isinstance(key, str):
        return f"<{type(key).__name__}>"
    for prefix in (API_KEY_PREFIX, MANAGEMENT_KEY_PREFIX):
        if key.startswith(prefix):
            return f"{prefix}*** ({len(key)} chars)"
    return f"*** ({len(key)} chars)"


class Secret:
    """A key wrapper whose repr is masked and which refuses to be pickled."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return f"Secret({mask(self._value)})"

    __str__ = __repr__

    def __reduce__(self) -> NoReturn:
        raise TypeError("API keys cannot be pickled")

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Secret) and other._value == self._value

    def __hash__(self) -> int:
        return hash(("Secret", self._value))


def check_key(key: Any, prefix: str, what: str) -> Secret:
    """Validate a key locally; the error shows it masked only."""
    if not isinstance(key, str) or not key:
        raise InvalidCredentials(f"{what} is required (a string starting with {prefix})")
    other = MANAGEMENT_KEY_PREFIX if prefix == API_KEY_PREFIX else API_KEY_PREFIX
    if key.startswith(other):
        raise InvalidCredentials(
            f"{what} looks like a {'management' if other == MANAGEMENT_KEY_PREFIX else 'trading API'} key "
            f"({mask(key)}): use it with {'ProvisioningClient' if other == MANAGEMENT_KEY_PREFIX else 'MetaTraderAPI'}"
        )
    if not key.startswith(prefix) or _KEY_BODY.fullmatch(key[len(prefix) :]) is None:
        raise InvalidCredentials(
            f"{what} is malformed ({mask(key)}): expected {prefix} followed by letters, digits, '_' or '-', "
            "with no spaces or line breaks"
        )
    return Secret(key)
