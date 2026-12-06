from __future__ import annotations

import ipaddress
import os

from werkzeug.middleware.proxy_fix import ProxyFix

from web.security import ip_in_networks


DEFAULT_TRUSTED_PROXY_NETS = "127.0.0.1/32,::1/128"
FORWARDING_HEADERS = ("HTTP_X_FORWARDED_FOR", "HTTP_X_REAL_IP", "HTTP_FORWARDED")
UNTRUSTED_PROXY_ENVIRON_KEY = "vodum.untrusted_proxy_peer"


class ConditionalProxyFix:
    """Trust forwarded headers only when the direct peer is configured."""
    def __init__(self, wsgi_app, enabled_getter, trusted_networks_getter):
        self._raw_app = wsgi_app
        self._proxy_app = ProxyFix(wsgi_app, x_for=1, x_proto=1, x_host=1)
        self._enabled_getter = enabled_getter
        self._trusted_networks_getter = trusted_networks_getter

    def __call__(self, environ, start_response):
        peer_ip = environ.get("REMOTE_ADDR")
        if self._enabled_getter() and ip_in_networks(peer_ip, self._trusted_networks_getter()):
            return self._proxy_app(environ, start_response)
        # A reverse proxy that VODUM does not trust: its headers are ignored and
        # every visitor looks like the proxy. Remember it for the admin warning
        # and for checks that must not treat these visitors as local.
        if any(environ.get(header) for header in FORWARDING_HEADERS):
            environ[UNTRUSTED_PROXY_ENVIRON_KEY] = str(peer_ip or "")
        return self._raw_app(environ, start_response)


def normalize_trusted_proxies(value) -> tuple[str, str | None]:
    """Return (canonical comma list, error key) for addresses typed by the admin."""
    entries = [part for part in str(value or "").replace("\n", ",").replace(" ", ",").split(",") if part.strip()]
    networks = []
    for entry in entries:
        try:
            network = ipaddress.ip_network(entry.strip(), strict=False)
        except ValueError:
            return "", "trusted_proxies_invalid"
        if network.prefixlen == 0:
            return "", "trusted_proxies_invalid"
        text = str(network)
        if text not in networks:
            networks.append(text)
    return ",".join(networks), None


def environment_trusted_proxies() -> str:
    return (os.environ.get("VODUM_TRUSTED_PROXY_NETS") or "").strip()


def effective_trusted_proxies(saved_value) -> str:
    """Environment first (existing installs), then the admin setting, then loopback."""
    return environment_trusted_proxies() or str(saved_value or "").strip() or DEFAULT_TRUSTED_PROXY_NETS
