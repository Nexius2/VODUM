"""Confirm an IP excess (max_ips_per_user) on a later read before stopping.

One connection can briefly report another address for a stream (IPv6 then
IPv4 of the same box, a reconnect). That change is gone at the next collector
read, while two really different places are still there. The limit itself
always comes from the user's subscription policy: only the timing changes.
"""

from __future__ import annotations

import threading
import time

from logging_utils import get_logger


logger = get_logger("stream_enforcer")
IP_EXCESS_CONFIRM_SECONDS = 45
# An excess not observed for this long belongs to an earlier episode.
_FORGET_AFTER_SECONDS = 120
_LOCK = threading.RLock()
IP_EXCESS_CONFIRM_CACHE: dict[str, dict[str, float]] = {}


def should_wait_ip_excess_confirmation(
    policy: dict,
    user_key,
    ips: set,
    max_ips: int,
    now: float | None = None,
) -> bool:
    """True while an IP excess has not been seen long enough to be confirmed."""
    now = float(time.time() if now is None else now)
    key = f"policy:{int(policy.get('id') or 0)}|user:{user_key}|ip_excess"

    with _LOCK:
        for cached in list(IP_EXCESS_CONFIRM_CACHE):
            if now - IP_EXCESS_CONFIRM_CACHE[cached]["last_seen"] > _FORGET_AFTER_SECONDS:
                IP_EXCESS_CONFIRM_CACHE.pop(cached, None)

        if len(ips) <= max_ips:
            IP_EXCESS_CONFIRM_CACHE.pop(key, None)
            return False

        entry = IP_EXCESS_CONFIRM_CACHE.get(key)
        if entry is not None and now < entry["first_seen"]:
            entry = None  # clock moved back: start a new confirmation
        if entry is None:
            entry = {"first_seen": now, "last_seen": now}
            IP_EXCESS_CONFIRM_CACHE[key] = entry
            if IP_EXCESS_CONFIRM_SECONDS > 0:
                logger.info(
                    "[max_ips_confirm] IP excess seen, waiting for confirmation | policy=%s | user=%s | ips=%s | max_ips=%s | wait=%ss",
                    policy.get("id"), user_key, sorted(ips), max_ips, IP_EXCESS_CONFIRM_SECONDS,
                )
        entry["last_seen"] = now
        return now - entry["first_seen"] < IP_EXCESS_CONFIRM_SECONDS


def reset_ip_excess_confirmation() -> None:
    with _LOCK:
        IP_EXCESS_CONFIRM_CACHE.clear()
