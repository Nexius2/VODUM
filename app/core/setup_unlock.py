"""First-run code required only when the setup wizard is opened from the internet."""
from __future__ import annotations

import secrets
import threading

from flask import request

from core.auth_local_trust import is_local_client_ip
from core.proxy_security import UNTRUSTED_PROXY_ENVIRON_KEY
from logging_utils import get_logger


SESSION_KEY = "setup_unlocked"
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_lock = threading.Lock()
_code: str | None = None
_logger = get_logger("security")


def setup_code() -> str:
    """Create the code once per process and print it in the container logs."""
    global _code
    with _lock:
        if _code is None:
            raw = "".join(secrets.choice(_ALPHABET) for _ in range(8))
            _code = f"{raw[:4]}-{raw[4:]}"
            message = (
                "VODUM setup code: %s (asked only when the installation wizard "
                "is opened from outside your local network)"
            )
            _logger.warning(message, _code)
            print(message % _code, flush=True)
        return _code


def setup_request_is_remote() -> bool:
    """True for internet visitors, including those behind an undeclared proxy."""
    if request.environ.get(UNTRUSTED_PROXY_ENVIRON_KEY) is not None:
        return True
    return not is_local_client_ip(request.remote_addr or "")


def setup_code_matches(submitted) -> bool:
    expected = setup_code().replace("-", "")
    typed = "".join(str(submitted or "").upper().split()).replace("-", "")
    return bool(typed) and secrets.compare_digest(typed, expected)


def reset_for_tests() -> None:
    global _code
    with _lock:
        _code = None
