from __future__ import annotations

import os
from urllib.parse import urlsplit


def admin_public_url_from_environment() -> str:
    return (os.environ.get("VODUM_ADMIN_PUBLIC_URL") or os.environ.get("VODUM_ADMIN_PUBLIC_HOST") or "").strip()


def normalize_admin_public_url(value) -> tuple[str | None, str | None]:
    """Return (url or None, error key). Empty keeps Admin and Portal on any host."""
    text = str(value or "").strip()
    if not text:
        return None, None
    try:
        parsed = urlsplit(text)
        _ = parsed.port
    except ValueError:
        return None, "admin_public_url_invalid"
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return None, "admin_public_url_invalid"
    return f"{parsed.scheme}://{parsed.netloc}", None
