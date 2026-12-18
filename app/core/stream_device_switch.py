"""Device switch: the same media continued on another device.

A user who moves from one device to another (computer then phone) briefly
has two streams of the same media. For a stream or IP limit with exactly one
stream in excess, VODUM stops the previous device instead of the new one,
without the "stream blocked" message and without counting it as a stop.

Deliberately narrow, so it cannot be used to bypass a limit:
- exactly two streams for the user, on the same server and the same media;
- two different devices (a same-device case is handled by other graces);
- the new stream started at most DEVICE_SWITCH_WINDOW_SECONDS ago;
- at most once per user and policy every DEVICE_SWITCH_COOLDOWN_SECONDS.
Any other case keeps the normal enforcement.
"""

from __future__ import annotations

import threading
import time
from typing import Optional, Tuple

from core.stream_session_identity import extract_machine_identifier, parse_datetime, safe_lower


DEVICE_SWITCH_RULES = {"max_ips_per_user", "max_streams_per_user"}
DEVICE_SWITCH_WINDOW_SECONDS = 300
DEVICE_SWITCH_COOLDOWN_SECONDS = 1800
_LOCK = threading.RLock()
DEVICE_SWITCH_CACHE: dict[str, float] = {}


def _device_identity(session: dict) -> str:
    machine = extract_machine_identifier(session)
    if machine:
        return f"id:{machine}"
    device = "|".join(
        safe_lower(session.get(key)) for key in ("device", "client_product", "client_name")
    )
    return f"name:{device}" if device.strip("|") else ""


def _cooldown_key(policy: dict, session: dict) -> str:
    return (
        f"policy:{int(policy.get('id') or 0)}|user:{session.get('vodum_user_id')}|"
        f"ext:{session.get('external_user_id') or ''}"
    )


def find_device_switch(policy: dict, violation: dict) -> Optional[Tuple[dict, dict]]:
    """(previous, new) streams when the violation is a device switch, else None."""
    if (policy or {}).get("rule_type") not in DEVICE_SWITCH_RULES:
        return None
    sessions = list(violation.get("sessions") or [])
    if len(sessions) != 2:
        return None
    first, second = sessions
    if str(first.get("session_key")) == str(second.get("session_key")):
        return None
    if int(first.get("server_id") or 0) != int(second.get("server_id") or 0):
        return None
    media_key = str(first.get("media_key") or "").strip()
    if not media_key or media_key != str(second.get("media_key") or "").strip():
        return None
    first_device, second_device = _device_identity(first), _device_identity(second)
    if not first_device or not second_device or first_device == second_device:
        return None
    first_start = parse_datetime(first.get("started_at"))
    second_start = parse_datetime(second.get("started_at"))
    if not first_start or not second_start or first_start == second_start:
        return None
    previous, new = (first, second) if first_start < second_start else (second, first)
    # Age of the new stream, measured on the same clock as its start.
    new_start = max(first_start, second_start)
    new_seen = parse_datetime(new.get("last_seen_at"))
    if not new_seen or (new_seen - new_start).total_seconds() > DEVICE_SWITCH_WINDOW_SECONDS:
        return None
    with _LOCK:
        last = DEVICE_SWITCH_CACHE.get(_cooldown_key(policy, new))
        if last is not None and time.time() - last < DEVICE_SWITCH_COOLDOWN_SECONDS:
            return None
    return previous, new


def remember_device_switch(policy: dict, session: dict) -> None:
    now = time.time()
    with _LOCK:
        for key, value in list(DEVICE_SWITCH_CACHE.items()):
            if now - value >= DEVICE_SWITCH_COOLDOWN_SECONDS:
                DEVICE_SWITCH_CACHE.pop(key, None)
        DEVICE_SWITCH_CACHE[_cooldown_key(policy, session)] = now


def reset_device_switch() -> None:
    with _LOCK:
        DEVICE_SWITCH_CACHE.clear()
