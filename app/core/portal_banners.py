"""Admin-managed announcement banners shown at the top of the user portal.

A banner targets every portal user or only the users holding an account on at
least one selected server. It is visible between its start and optional end
date, both entered in the VODUM timezone and stored in UTC.
"""
from __future__ import annotations

from datetime import datetime, timezone

LEVELS = ("info", "warning", "critical")
MESSAGE_MAX_LENGTH = 1000
_LEVEL_RANK = {"critical": 0, "warning": 1, "info": 2}
_STORAGE_FORMAT = "%Y-%m-%d %H:%M:%S"
_INPUT_FORMAT = "%Y-%m-%dT%H:%M"

SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS portal_banners (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        message TEXT NOT NULL,
        level TEXT NOT NULL DEFAULT 'info' CHECK(level IN ('info','warning','critical')),
        target_all INTEGER NOT NULL DEFAULT 1,
        starts_at TIMESTAMP NOT NULL,
        ends_at TIMESTAMP DEFAULT NULL,
        enabled INTEGER NOT NULL DEFAULT 1,
        dismissible INTEGER NOT NULL DEFAULT 1,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS portal_banner_servers (
        banner_id INTEGER NOT NULL,
        server_id INTEGER NOT NULL,
        PRIMARY KEY (banner_id, server_id),
        FOREIGN KEY(banner_id) REFERENCES portal_banners(id) ON DELETE CASCADE,
        FOREIGN KEY(server_id) REFERENCES servers(id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_portal_banners_enabled ON portal_banners(enabled, starts_at)",
    "CREATE INDEX IF NOT EXISTS idx_portal_banner_servers_server ON portal_banner_servers(server_id)",
)


def ensure_portal_banner_schema(cursor) -> None:
    for statement in SCHEMA:
        cursor.execute(statement)


def local_timezone(db):
    from zoneinfo import ZoneInfo
    try:
        row = db.query_one("SELECT timezone FROM settings WHERE id=1")
        return ZoneInfo((dict(row).get("timezone") if row else None) or "UTC")
    except Exception:
        return ZoneInfo("UTC")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _parse_stored(value) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text[:19], _STORAGE_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _local_input_to_utc(value, tz) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        local = datetime.strptime(text[:16], _INPUT_FORMAT).replace(tzinfo=tz)
    except ValueError:
        raise ValueError("invalid_datetime") from None
    return local.astimezone(timezone.utc).strftime(_STORAGE_FORMAT)


def _utc_to_local_input(value, tz) -> str:
    moment = _parse_stored(value)
    return moment.astimezone(tz).strftime(_INPUT_FORMAT) if moment else ""


def banner_status(row, now: datetime | None = None) -> str:
    """Return disabled, scheduled, active or ended for an admin listing."""
    if not int(row.get("enabled") or 0):
        return "disabled"
    now = now or _utc_now()
    starts_at = _parse_stored(row.get("starts_at"))
    ends_at = _parse_stored(row.get("ends_at"))
    if starts_at and now < starts_at:
        return "scheduled"
    if ends_at and now >= ends_at:
        return "ended"
    return "active"


def normalize_banner_form(form, *, valid_server_ids, tz):
    """Validate an admin banner form; return (values, server_ids, errors)."""
    errors = []
    message = str(form.get("message") or "").replace("\r\n", "\n").strip()
    if not message:
        errors.append("portal_banner_error_message")
    elif len(message) > MESSAGE_MAX_LENGTH:
        errors.append("portal_banner_error_message_length")
    level = str(form.get("level") or "info").strip()
    if level not in LEVELS:
        level = "info"
    target_all = str(form.get("target") or "all") != "servers"
    server_ids = []
    if not target_all:
        for raw in form.getlist("server_ids") if hasattr(form, "getlist") else form.get("server_ids") or []:
            try:
                server_id = int(raw)
            except (TypeError, ValueError):
                continue
            if server_id in valid_server_ids and server_id not in server_ids:
                server_ids.append(server_id)
        if not server_ids:
            errors.append("portal_banner_error_servers")
    starts_at = ends_at = None
    try:
        starts_at = _local_input_to_utc(form.get("starts_at"), tz)
        ends_at = _local_input_to_utc(form.get("ends_at"), tz)
    except ValueError:
        errors.append("portal_banner_error_dates")
    if not starts_at and "portal_banner_error_dates" not in errors:
        errors.append("portal_banner_error_start")
    if starts_at and ends_at and ends_at <= starts_at:
        errors.append("portal_banner_error_end_before_start")
    values = {
        "message": message[:MESSAGE_MAX_LENGTH],
        "level": level,
        "target_all": 1 if target_all else 0,
        "starts_at": starts_at,
        "ends_at": ends_at,
        "enabled": 1 if form.get("enabled") else 0,
        "dismissible": 1 if form.get("dismissible") else 0,
    }
    return values, server_ids if not target_all else [], errors


def save_banner(db, banner_id, values, server_ids) -> int:
    """Create (banner_id None) or update a banner and its target servers."""
    stamp = _utc_now().strftime(_STORAGE_FORMAT)
    params = dict(values, updated_at=stamp)
    with db.transaction() as cursor:
        if banner_id is None:
            cursor.execute(
                "INSERT INTO portal_banners(message,level,target_all,starts_at,ends_at,enabled,dismissible,created_at,updated_at) "
                "VALUES (:message,:level,:target_all,:starts_at,:ends_at,:enabled,:dismissible,:updated_at,:updated_at)",
                params,
            )
            banner_id = int(cursor.lastrowid)
        else:
            banner_id = int(banner_id)
            cursor.execute(
                "UPDATE portal_banners SET message=:message,level=:level,target_all=:target_all,starts_at=:starts_at,"
                "ends_at=:ends_at,enabled=:enabled,dismissible=:dismissible,updated_at=:updated_at WHERE id=:id",
                dict(params, id=banner_id),
            )
            cursor.execute("DELETE FROM portal_banner_servers WHERE banner_id=?", (banner_id,))
        cursor.executemany(
            "INSERT INTO portal_banner_servers(banner_id,server_id) VALUES (?,?)",
            [(banner_id, server_id) for server_id in server_ids],
        )
    return banner_id


def banner_exists(db, banner_id) -> bool:
    return bool(db.query_one("SELECT id FROM portal_banners WHERE id=?", (int(banner_id),)))


def delete_banner(db, banner_id) -> None:
    with db.transaction() as cursor:
        cursor.execute("DELETE FROM portal_banner_servers WHERE banner_id=?", (int(banner_id),))
        cursor.execute("DELETE FROM portal_banners WHERE id=?", (int(banner_id),))


def load_banner_servers(db) -> list[dict]:
    # Members only hold accounts on media servers; request services are never targets.
    return [dict(row) for row in (db.query(
        "SELECT id,name,type FROM servers WHERE LOWER(type) IN ('plex','jellyfin') "
        "ORDER BY LOWER(COALESCE(name,'')),id"
    ) or [])]


def load_banners_admin(db, *, now: datetime | None = None) -> list[dict]:
    tz = local_timezone(db)
    rows = [dict(row) for row in (db.query(
        "SELECT id,message,level,target_all,starts_at,ends_at,enabled,dismissible,updated_at "
        "FROM portal_banners ORDER BY starts_at DESC,id DESC"
    ) or [])]
    targets: dict[int, list[int]] = {}
    for link in db.query("SELECT banner_id,server_id FROM portal_banner_servers ORDER BY server_id") or []:
        targets.setdefault(int(link["banner_id"]), []).append(int(link["server_id"]))
    for row in rows:
        row["server_ids"] = targets.get(int(row["id"]), [])
        row["status"] = banner_status(row, now)
        row["starts_at_input"] = _utc_to_local_input(row["starts_at"], tz)
        row["ends_at_input"] = _utc_to_local_input(row["ends_at"], tz)
    return rows


def load_active_banners_for_user(db, vodum_user_id: int, *, now: datetime | None = None) -> list[dict]:
    """Banners the user must see now: important ones first, then the most recent."""
    now = now or _utc_now()
    # One query scoped to the member: banners for everyone or for a server
    # where the member has an account.
    rows = [dict(row) for row in (db.query(
        "SELECT pb.id,pb.message,pb.level,pb.target_all,pb.starts_at,pb.ends_at,pb.enabled,pb.dismissible,pb.updated_at "
        "FROM portal_banners pb WHERE pb.enabled=1 AND (pb.target_all=1 OR EXISTS ("
        "SELECT 1 FROM portal_banner_servers pbs JOIN media_users mu ON mu.server_id=pbs.server_id "
        "WHERE pbs.banner_id=pb.id AND mu.vodum_user_id=?))",
        (int(vodum_user_id),),
    ) or [])]
    rows = [row for row in rows if banner_status(row, now) == "active"]
    rows.sort(key=lambda row: str(row.get("starts_at") or ""), reverse=True)
    rows.sort(key=lambda row: _LEVEL_RANK.get(row.get("level"), 2))
    return [{
        "id": int(row["id"]),
        "message": row["message"],
        "level": row["level"] if row.get("level") in LEVELS else "info",
        "dismissible": bool(int(row.get("dismissible") or 0)),
        "version": str(row.get("updated_at") or ""),
    } for row in rows]
