"""Bounded grace for one device seen on several public IPs (max_ips_per_user).

When the extra IPs all belong to the same user, the same client and the same
device ID, VODUM waits a few minutes before enforcing: a quick media or
network change ends one of the streams on its own. Two streams that are both
still playing after the grace are treated as a real excess and enforced.
"""

from __future__ import annotations

import threading
import time

from logging_utils import get_logger
from core.stream_session_identity import extract_machine_identifier, safe_lower


logger = get_logger("stream_enforcer")
SAME_DEVICE_IP_GRACE_SECONDS = 300
_LOCK = threading.RLock()
SAME_DEVICE_IP_GRACE_CACHE: dict[str, dict[str, float]] = {}


def same_device_identity(session: dict) -> str:
    """Client + device ID, or "" when the session cannot be identified."""
    machine = extract_machine_identifier(session)
    product = safe_lower(session.get("client_product"))
    if not machine or not product:
        return ""
    return f"{product}|{machine}"


def ip_count_by_device(ip_sessions: list[tuple[str, dict]]) -> int:
    """Count IPs, merging those used at the same time by one identified device."""
    parent: dict[str, str] = {}

    def find(ip: str) -> str:
        while parent[ip] != ip:
            parent[ip] = parent[parent[ip]]
            ip = parent[ip]
        return ip

    first_ip_by_device: dict[str, str] = {}
    for ip, session in ip_sessions:
        parent.setdefault(ip, ip)
        identity = same_device_identity(session)
        if not identity:
            continue
        other = first_ip_by_device.setdefault(identity, ip)
        parent[find(ip)] = find(other)
    return len({find(ip) for ip in parent})


def should_grace_same_device_ips(
    policy: dict,
    user_key,
    ip_sessions: list[tuple[str, dict]],
    ip_count: int,
    max_ips: int,
    now: float | None = None,
) -> bool:
    """True while an IP excess caused only by one device is inside its grace."""
    now = float(time.time() if now is None else now)
    prefix = f"policy:{int(policy.get('id') or 0)}|user:{user_key}|"
    key = f"{prefix}same_device"

    with _LOCK:
        for cached in list(SAME_DEVICE_IP_GRACE_CACHE):
            # An entry not observed for a whole grace window belongs to an
            # earlier episode. Expired deadlines that are still observed are
            # kept, so enforcement and its recheck cannot restart the grace.
            if now - SAME_DEVICE_IP_GRACE_CACHE[cached]["last_seen"] > SAME_DEVICE_IP_GRACE_SECONDS:
                SAME_DEVICE_IP_GRACE_CACHE.pop(cached, None)

        # Deliberately narrow: exactly one IP above the limit, and that excess
        # disappears once the same device's IPs are merged. Several extra IPs
        # for one device ID stay a real, immediate violation.
        eligible = (
            max_ips > 0
            and ip_count == max_ips + 1
            and ip_count_by_device(ip_sessions) <= max_ips
        )
        if not eligible:
            SAME_DEVICE_IP_GRACE_CACHE.pop(key, None)
            return False

        entry = SAME_DEVICE_IP_GRACE_CACHE.get(key)
        if entry is None:
            entry = {"first_seen": now, "last_seen": now}
            SAME_DEVICE_IP_GRACE_CACHE[key] = entry
            logger.info(
                "[max_ips_same_device] same user, client and device ID on several IPs, waiting | policy=%s | user=%s | ips=%s | max_ips=%s | grace=%ss",
                policy.get("id"), user_key, sorted({ip for ip, _ in ip_sessions}), max_ips,
                SAME_DEVICE_IP_GRACE_SECONDS,
            )
            return True

        entry["last_seen"] = now
        if now - entry["first_seen"] < SAME_DEVICE_IP_GRACE_SECONDS:
            return True
        logger.warning(
            "[max_ips_same_device] grace expired, both streams still active, enforcing | policy=%s | user=%s | ips=%s | max_ips=%s",
            policy.get("id"), user_key, sorted({ip for ip, _ in ip_sessions}), max_ips,
        )
        return False


def reset_same_device_ip_grace() -> None:
    with _LOCK:
        SAME_DEVICE_IP_GRACE_CACHE.clear()
