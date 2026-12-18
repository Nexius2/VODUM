from __future__ import annotations

import ipaddress

# Private/local networks: used by the setup unlock and by the optional
# "No 2FA on the local network" admin setting.
LOCAL_NETWORKS = tuple(
    ipaddress.ip_network(value)
    for value in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "fc00::/7",
    )
)


def is_local_client_ip(ip_value: str | None) -> bool:
    try:
        ip = ipaddress.ip_address((ip_value or "").strip())
    except ValueError:
        return False
    return bool(
        ip.is_loopback
        or ip.is_link_local
        or any(ip in network for network in LOCAL_NETWORKS)
    )


def is_local_request(remote_addr: str | None, untrusted_proxy_peer: str | None) -> bool:
    """True only for a visitor on the local network.

    Behind a reverse proxy that VODUM does not trust, every visitor looks like
    the proxy (often a private Docker address), so such requests never count
    as local.
    """
    if untrusted_proxy_peer is not None:
        return False
    return is_local_client_ip(remote_addr)
