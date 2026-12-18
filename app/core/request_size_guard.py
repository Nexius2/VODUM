from __future__ import annotations

from flask import abort, request

from core.auth_principal import current_principal, principal_has_role
from core.route_access_policy import classify_route_path


# Forms of the portal, login pages and public endpoints are a few kilobytes.
# Large bodies are only expected from a signed-in admin (backup restore,
# attachments, Tautulli import) or from the first-run setup restore.
UNAUTHENTICATED_MAX_BODY_BYTES = 64 * 1024


def _auth_disabled() -> bool:
    from core.global_access_guard import _get_auth_settings

    value = _get_auth_settings().get("auth_enabled")
    return int(1 if value is None else value) == 0


def request_size_guard():
    """Refuse large bodies before any hook reads the form (CSRF included)."""
    length = request.content_length or 0
    if length <= UNAUTHENTICATED_MAX_BODY_BYTES:
        return None
    path = request.path
    if path.startswith("/portal") or path.startswith("/api/portal/"):
        abort(413)
    if classify_route_path(path) == "setup":
        return None
    if principal_has_role(current_principal(), "admin"):
        return None
    if _auth_disabled():
        return None
    abort(413)
