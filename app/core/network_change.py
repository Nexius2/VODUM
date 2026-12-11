"""Trial period for reverse proxy settings, with automatic rollback.

When the admin changes how VODUM is reached (trust reverse proxy, proxy
addresses, Admin public URL), the new values are applied at once but must be
confirmed within CONFIRM_SECONDS. Without confirmation, the previous values come
back on their own, so a mistake cannot lock the admin out of VODUM.
"""
from __future__ import annotations

import json
import threading
import time

from core.proxy_security import effective_trusted_proxies
from logging_utils import get_logger


CONFIRM_SECONDS = 20
NETWORK_FIELDS = ("web_trust_proxy", "web_trusted_proxies", "admin_public_url")
CONFIG_KEY = "NETWORK_CHANGE_PENDING"

_lock = threading.Lock()
_logger = get_logger("security")


def apply_runtime_values(app, values: dict) -> None:
    """Apply proxy values to the running app, exactly like Settings > Save."""
    app.config["TRUST_PROXY_ENABLED"] = bool(values.get("web_trust_proxy"))
    app.config["TRUSTED_PROXY_NETS"] = effective_trusted_proxies(values.get("web_trusted_proxies"))


def network_values(row) -> dict:
    row = dict(row or {})
    return {
        "web_trust_proxy": 1 if row.get("web_trust_proxy") else 0,
        "web_trusted_proxies": row.get("web_trusted_proxies") or None,
        "admin_public_url": row.get("admin_public_url") or None,
    }


def network_values_changed(old: dict, new: dict) -> bool:
    return network_values(old) != network_values(new)


def pending_change(app) -> dict | None:
    return app.config.get(CONFIG_KEY)


def remaining_seconds(app, now: float | None = None) -> int:
    pending = pending_change(app)
    if not pending:
        return 0
    return max(0, int(round(float(pending["deadline"]) - (now or time.time()))))


def _arm_timer(app, deadline: float) -> None:
    timer = threading.Timer(max(0.0, deadline - time.time()) + 0.5, revert_if_expired, args=(app,))
    timer.daemon = True
    timer.start()


def start_trial(app, db, previous: dict, now: float | None = None) -> None:
    """Start (or restart) the trial; the last confirmed values stay the fallback."""
    with _lock:
        current = pending_change(app)
        fallback = current["previous"] if current else network_values(previous)
        deadline = (now or time.time()) + CONFIRM_SECONDS
        pending = {"previous": fallback, "deadline": deadline}
        db.execute("UPDATE settings SET network_change_pending = ? WHERE id = 1", (json.dumps(pending),))
        app.config[CONFIG_KEY] = pending
    _arm_timer(app, deadline)


def confirm_trial(app, db) -> bool:
    with _lock:
        if not pending_change(app):
            return False
        db.execute("UPDATE settings SET network_change_pending = NULL WHERE id = 1")
        app.config[CONFIG_KEY] = None
    _logger.info("Network settings confirmed by the admin")
    return True


def _restore(db, previous: dict) -> None:
    db.execute(
        "UPDATE settings SET web_trust_proxy = ?, web_trusted_proxies = ?, admin_public_url = ?, "
        "network_change_pending = NULL WHERE id = 1",
        (previous["web_trust_proxy"], previous["web_trusted_proxies"], previous["admin_public_url"]),
    )


def revert_if_expired(app, now: float | None = None, db=None) -> bool:
    """Put the previous values back once the trial has expired."""
    pending = pending_change(app)
    if not pending or (now or time.time()) < float(pending["deadline"]):
        return False
    with _lock:
        pending = pending_change(app)
        if not pending or (now or time.time()) < float(pending["deadline"]):
            return False
        if db is None:
            from db_manager import DBManager

            db = DBManager(app.config["DATABASE"])
        _restore(db, pending["previous"])
        apply_runtime_values(app, pending["previous"])
        app.config[CONFIG_KEY] = None
    _logger.warning("Network settings were not confirmed in time: previous values restored")
    return True


def load_on_startup(app, db_path: str) -> None:
    """Resume a trial interrupted by a restart, or roll it back if it expired."""
    from db_manager import DBManager

    try:
        db = DBManager(db_path)
        row = db.query_one("SELECT network_change_pending FROM settings WHERE id = 1")
        raw = row["network_change_pending"] if row else None
        pending = json.loads(raw) if raw else None
    except Exception:
        _logger.warning("Could not read the pending network settings", exc_info=True)
        return
    if not pending:
        return
    app.config[CONFIG_KEY] = pending
    if not revert_if_expired(app, db=db):
        _arm_timer(app, float(pending["deadline"]))
