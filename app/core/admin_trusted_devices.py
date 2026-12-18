"""Trusted devices for the admin 2FA ("Trust this device for 30 days").

After a successful 2FA login, the admin may tick "Trust this device". The
browser then receives a random token in an HttpOnly cookie, and the server keeps
only its hash with a readable device name. While the token is valid (30 days,
not revoked, same 2FA secret and login email), the 2FA code is not asked again
on that browser. The password is always required.

Device identification relies on this random token, not on a browser
fingerprint: fingerprints change with browser updates and are unreliable on
phones. Each device can be revoked on its own from Settings > Security.
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

TRUSTED_DEVICE_COOKIE_NAME = "vodum_trusted_device"
TRUSTED_DEVICE_DAYS = 30
TRUSTED_DEVICE_TTL = timedelta(days=TRUSTED_DEVICE_DAYS)
TRUSTED_DEVICE_SECONDS = int(TRUSTED_DEVICE_TTL.total_seconds())
LAST_USED_WRITE_INTERVAL = timedelta(minutes=5)
MAX_LABEL_LENGTH = 120


def _now(now=None) -> datetime:
    return now or datetime.now(timezone.utc)


def _sql_datetime(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _parse_sql_datetime(value) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _sha256(value: str) -> str:
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()


def secret_fingerprint(stored_totp_secret: Any) -> str:
    """Bind a device to the current 2FA secret: a new secret ends the trust."""
    return _sha256(str(stored_totp_secret or ""))


def _normalized_email(email: str | None) -> str:
    return str(email or "").strip().lower()


def device_label_from_user_agent(user_agent: str | None) -> str:
    """Readable name such as "Chrome on Android" from a User-Agent string."""
    ua = str(user_agent or "")
    low = ua.lower()

    if "edg/" in low or "edga/" in low or "edgios/" in low:
        browser = "Edge"
    elif "opr/" in low or "opera" in low:
        browser = "Opera"
    elif "samsungbrowser/" in low:
        browser = "Samsung Internet"
    elif "firefox/" in low or "fxios/" in low:
        browser = "Firefox"
    elif "chrome/" in low or "crios/" in low or "chromium/" in low:
        browser = "Chrome"
    elif "safari/" in low:
        browser = "Safari"
    else:
        browser = ""

    if "iphone" in low:
        system = "iPhone"
    elif "ipad" in low:
        system = "iPad"
    elif "android" in low:
        system = "Android"
    elif "windows" in low:
        system = "Windows"
    elif "mac os x" in low or "macintosh" in low:
        system = "macOS"
    elif "cros" in low:
        system = "ChromeOS"
    elif "linux" in low:
        system = "Linux"
    else:
        system = ""

    if browser and system:
        label = f"{browser} · {system}"
    else:
        label = browser or system or ua.strip() or "?"
    return label[:MAX_LABEL_LENGTH]


def _split_cookie(value: str | None) -> tuple[int, str] | None:
    raw = str(value or "").strip()
    device_id, sep, token = raw.partition(".")
    if not sep or not token or not device_id.isdigit():
        return None
    return int(device_id), token


def create_trusted_device(
    db,
    *,
    admin_email: str,
    stored_totp_secret: Any,
    user_agent: str | None,
    client_ip: str | None,
    now=None,
) -> str:
    """Store a new trusted device and return the cookie value."""
    current = _now(now)
    token = secrets.token_urlsafe(32)
    token_hash = _sha256(token)
    db.execute(
        "INSERT INTO admin_trusted_devices("
        "admin_account_id,token_hash,label,admin_email,totp_fingerprint,"
        "created_at,last_used_at,last_ip,expires_at) "
        "VALUES(1,?,?,?,?,?,?,?,?)",
        (
            token_hash,
            device_label_from_user_agent(user_agent),
            _normalized_email(admin_email),
            secret_fingerprint(stored_totp_secret),
            _sql_datetime(current),
            _sql_datetime(current),
            str(client_ip or "")[:64] or None,
            _sql_datetime(current + TRUSTED_DEVICE_TTL),
        ),
    )
    row = db.query_one(
        "SELECT id FROM admin_trusted_devices WHERE token_hash=?", (token_hash,)
    )
    if not row:
        raise RuntimeError("trusted_device_not_persisted")
    return f"{int(row['id'])}.{token}"


def check_trusted_device(
    db,
    cookie_value: str | None,
    *,
    admin_email: str,
    stored_totp_secret: Any,
    client_ip: str | None = None,
    now=None,
) -> bool:
    """True when the cookie names a valid, unrevoked device of this admin."""
    parts = _split_cookie(cookie_value)
    if not parts:
        return False
    device_id, token = parts
    row = db.query_one(
        "SELECT token_hash,admin_email,totp_fingerprint,last_used_at,expires_at,revoked_at "
        "FROM admin_trusted_devices WHERE id=? AND admin_account_id=1",
        (device_id,),
    )
    if not row or row["revoked_at"]:
        return False
    if not secrets.compare_digest(str(row["token_hash"] or ""), _sha256(token)):
        return False
    if str(row["admin_email"] or "") != _normalized_email(admin_email):
        return False
    if not secrets.compare_digest(
        str(row["totp_fingerprint"] or ""), secret_fingerprint(stored_totp_secret)
    ):
        return False
    current = _now(now)
    expires_at = _parse_sql_datetime(row["expires_at"])
    if expires_at is None or expires_at <= current:
        return False
    last_used = _parse_sql_datetime(row["last_used_at"])
    if last_used is None or current - last_used >= LAST_USED_WRITE_INTERVAL:
        db.execute(
            "UPDATE admin_trusted_devices SET last_used_at=?,last_ip=COALESCE(?,last_ip) "
            "WHERE id=? AND revoked_at IS NULL",
            (_sql_datetime(current), str(client_ip or "")[:64] or None, device_id),
        )
    return True


def cookie_device_id(cookie_value: str | None) -> int | None:
    parts = _split_cookie(cookie_value)
    return parts[0] if parts else None


def list_trusted_devices(db, *, now=None) -> list[dict]:
    """Active (unrevoked, unexpired) devices, most recently used first."""
    rows = db.query(
        "SELECT id,label,created_at,last_used_at,last_ip,expires_at "
        "FROM admin_trusted_devices "
        "WHERE admin_account_id=1 AND revoked_at IS NULL AND expires_at > ? "
        "ORDER BY last_used_at DESC, id DESC",
        (_sql_datetime(_now(now)),),
    )
    return [dict(row) for row in rows or []]


def revoke_trusted_device(db, device_id: int, *, reason: str = "revoked") -> None:
    db.execute(
        "UPDATE admin_trusted_devices SET revoked_at=COALESCE(revoked_at,CURRENT_TIMESTAMP),"
        "revoke_reason=COALESCE(revoke_reason,?) WHERE id=? AND admin_account_id=1",
        (str(reason or "revoked")[:80], int(device_id)),
    )


def revoke_all_trusted_devices(db, *, reason: str = "revoked") -> None:
    db.execute(
        "UPDATE admin_trusted_devices SET revoked_at=COALESCE(revoked_at,CURRENT_TIMESTAMP),"
        "revoke_reason=COALESCE(revoke_reason,?) WHERE admin_account_id=1 AND revoked_at IS NULL",
        (str(reason or "revoked")[:80],),
    )


def set_trusted_device_cookie(response, cookie_value: str, *, secure: bool) -> None:
    response.set_cookie(
        TRUSTED_DEVICE_COOKIE_NAME,
        cookie_value,
        max_age=TRUSTED_DEVICE_SECONDS,
        httponly=True,
        secure=bool(secure),
        samesite="Lax",
    )


def ensure_trusted_devices_schema(cursor, table_exists) -> None:
    if not table_exists(cursor, "admin_trusted_devices"):
        cursor.execute(
            """
            CREATE TABLE admin_trusted_devices (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_account_id INTEGER NOT NULL DEFAULT 1,
                token_hash TEXT NOT NULL UNIQUE,
                label TEXT,
                admin_email TEXT,
                totp_fingerprint TEXT NOT NULL,
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                last_used_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                last_ip TEXT,
                expires_at TIMESTAMP NOT NULL,
                revoked_at TIMESTAMP,
                revoke_reason TEXT,
                FOREIGN KEY(admin_account_id) REFERENCES admin_accounts(id)
                    ON DELETE CASCADE
            )
            """
        )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_admin_trusted_devices_active "
        "ON admin_trusted_devices(admin_account_id,revoked_at,expires_at)"
    )
    cursor.execute(
        "DELETE FROM admin_trusted_devices WHERE expires_at < datetime('now','-30 days')"
    )
