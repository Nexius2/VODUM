from datetime import datetime, timezone, timedelta
from requests.exceptions import HTTPError, RequestException


class LocalDeadlineExpired(TimeoutError):
    """VODUM ran out of its own time budget before asking the server.

    This says nothing about the server: it must never mark it offline.
    """


def _exception_chain(exc):
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__ or exc.__context__


def is_server_unreachable_error(exc) -> bool:
    """Only a failed exchange with the server may mark it offline.

    VODUM's own time budget, its Plex request queue and local processing
    errors (database, parsing) keep the last known status.
    """
    chain = list(_exception_chain(exc))
    if any(isinstance(item, LocalDeadlineExpired) for item in chain):
        return False
    return any(isinstance(item, RequestException) for item in chain)


def authentication_failure_status(exc):
    """Read structured HTTP failures, including wrapped provider exceptions."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, HTTPError):
            code = getattr(exc.response, "status_code", None)
            if code in (401, 403):
                return code
        exc = exc.__cause__ or exc.__context__
    return None


def mark_server_authentication_failed(db, server_id, status_code):
    # An HTTP authentication rejection proves reachability, not API access.
    db.execute(
        """UPDATE servers SET status='up', last_checked=CURRENT_TIMESTAMP,
           cooldown_until=NULL, unavailable_since=NULL, last_failure=? WHERE id=?""",
        (f"API authentication failed (HTTP {status_code}); check the configured API key and permissions",
         int(server_id)),
    )


DEFAULT_COOLDOWN_SECONDS = 300


def _dt_sqlite(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _row_get(row, key, default=None):
    if not row:
        return default

    if isinstance(row, dict):
        return row.get(key, default)

    try:
        return row[key]
    except Exception:
        return default


def _parse_sqlite_utc(value):
    if not value:
        return None

    try:
        return datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except Exception:
        return None


def get_server_cooldown_remaining_seconds(server_row) -> int:
    cooldown_until = _row_get(server_row, "cooldown_until")
    until = _parse_sqlite_utc(cooldown_until)

    if not until:
        return 0

    remaining = int((until - datetime.now(timezone.utc)).total_seconds())
    return max(0, remaining)


def is_server_in_cooldown(server_row) -> bool:
    return get_server_cooldown_remaining_seconds(server_row) > 0


def should_skip_monitoring_poll(server_row) -> bool:
    """Monitoring retries a "down" server once its cooldown has expired.

    A successful poll marks the server up again, so one slow answer no longer
    keeps it unavailable until the next server check (up to 30 minutes).
    """
    return is_server_in_cooldown(server_row)


def should_skip_unreachable_server(server_row) -> bool:
    status = str(_row_get(server_row, "status") or "").lower().strip()
    return status == "down" or is_server_in_cooldown(server_row)



# Plex and Jellyfin are polled every minute by monitoring: one failed exchange
# keeps the last status and is retried at once; a second one in a row marks
# the server offline. Other server types are checked rarely and go offline
# at the first failure.
GRACE_SERVER_TYPES = ("plex", "jellyfin")


def mark_server_unreachable(db, server_id: int, reason: str, cooldown_seconds: int = DEFAULT_COOLDOWN_SECONDS) -> bool:
    """Record a failed exchange; return True when the server is now offline."""
    from logging_utils import get_logger
    now = datetime.now(timezone.utc)
    cooldown_until = _dt_sqlite(now + timedelta(seconds=cooldown_seconds))
    first_failure = (
        "LOWER(TRIM(COALESCE(type, ''))) IN ('plex', 'jellyfin') "
        "AND LOWER(TRIM(COALESCE(status, ''))) <> 'down' "
        "AND unavailable_since IS NULL"
    )

    # SQLite evaluates every SET expression on the row as it was before the update.
    db.execute(
        f"""
        UPDATE servers
        SET status = CASE WHEN {first_failure} THEN status ELSE 'down' END,
            cooldown_until = CASE WHEN {first_failure} THEN NULL ELSE ? END,
            last_checked = CURRENT_TIMESTAMP,
            unavailable_since = COALESCE(unavailable_since, CURRENT_TIMESTAMP),
            last_failure = ?
        WHERE id = ?
        """,
        (cooldown_until, str(reason or "")[:1000], int(server_id)),
    )

    offline = True
    query_one = getattr(db, "query_one", None)
    if callable(query_one):
        row = query_one("SELECT status FROM servers WHERE id = ?", (int(server_id),))
        if row is not None:
            offline = str(_row_get(row, "status") or "").strip().lower() == "down"
    if offline:
        get_logger("servers").warning(
            "Server marked unreachable | server_id=%s | cooldown_seconds=%s",
            int(server_id), int(cooldown_seconds),
        )
    else:
        get_logger("servers").info(
            "Server did not answer once; status kept until the next check | server_id=%s",
            int(server_id),
        )
    return offline


def clear_server_cooldown(db, server_id: int) -> None:
    db.execute(
        """
        UPDATE servers
        SET cooldown_until = NULL,
            unavailable_since = NULL,
            last_failure = NULL
        WHERE id = ?
        """,
        (int(server_id),),
    )
