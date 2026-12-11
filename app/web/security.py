from __future__ import annotations

import ipaddress
import hmac
from urllib.parse import urljoin, urlsplit


def csrf_tokens_match(sent_token: str | None, session_token: str | None) -> bool:
    sent = str(sent_token or "").strip()
    stored = str(session_token or "").strip()
    return bool(sent and stored and hmac.compare_digest(sent, stored))


def get_client_ip() -> str:
    """
    Return the client address resolved by the WSGI stack.

    ProxyFix already rewrites REMOTE_ADDR when proxy trust is enabled. Reading
    X-Forwarded-For again here would allow clients to influence the IP filter.
    """
    from flask import request

    return (request.remote_addr or "").strip()


def ip_in_networks(ip_value: str | None, networks_value: str | None) -> bool:
    try:
        ip = ipaddress.ip_address((ip_value or "").strip())
    except ValueError:
        return False

    for raw_network in (networks_value or "").split(","):
        raw_network = raw_network.strip()
        if not raw_network:
            continue
        try:
            if ip in ipaddress.ip_network(raw_network, strict=False):
                return True
        except ValueError:
            continue

    return False


def is_safe_redirect_target(target: str | None, host_url: str) -> bool:
    if not target:
        return False
    # Browsers read "\\" as "/" and ignore control characters: "/\\evil.test"
    # would leave VODUM. A local next URL never needs them.
    if "\\" in str(target) or any(ord(char) < 32 or ord(char) == 127 for char in str(target)):
        return False

    try:
        host = urlsplit(host_url)
        resolved = urlsplit(urljoin(host_url, target))
    except Exception:
        return False

    return (
        resolved.scheme in ("http", "https")
        and resolved.scheme == host.scheme
        and resolved.netloc == host.netloc
    )


def safe_redirect_target(target: str | None, fallback: str) -> str:
    from flask import request

    if is_safe_redirect_target(target, request.host_url):
        return str(target)
    return fallback
