"""Graduated response to repeated stream-limit stops (Usage risk settings).

Every option is disabled by default. Nothing here runs unless the admin
enables a sanction in Subscriptions > Settings > Usage risk & upgrade.

- Recidivism: a user stopped N times in M minutes by the same limit policy.
- Stop all streams: on recidivism, every stream of the account is stopped,
  including the one that was kept.
- Temporary block: on recidivism, the stopped device and/or public IP is
  blocked for this account only; any playback from it is stopped on sight.
- Account block (soft): after N stops in H hours, every playback of the
  account is stopped for D hours. Nothing is changed on Plex or Jellyfin.

Plex and Jellyfin cannot block a device or an IP for a single user, so blocks
are enforced by VODUM: the playback starts, then is stopped within seconds.
"""

from __future__ import annotations

import json
from typing import Iterable, Optional

from core.error_reporting import log_handled_failure
from core.stream_policy_utils import is_local_ip
from core.stream_same_device_ip_grace import same_device_identity
from logging_utils import get_logger


logger = get_logger("stream_enforcer")

LIMIT_RULES = frozenset({"max_streams_per_user", "max_ips_per_user", "max_streams_per_ip"})
TEMP_BLOCK_MODES = ("none", "device", "ip", "both")
SANCTION_REASON_PREFIXES = ("recidivism_stop_all", "blocked_device", "blocked_ip", "blocked_account")

SETTINGS_DEFAULTS = {
    "usage_risk_recidivism_stops": 3,
    "usage_risk_recidivism_window_minutes": 10,
    "usage_risk_recidivism_stop_all": 0,
    "usage_risk_temp_block_mode": "none",
    "usage_risk_temp_block_minutes": 30,
    "usage_risk_account_block_enabled": 0,
    "usage_risk_account_block_stops": 10,
    "usage_risk_account_block_window_hours": 24,
    "usage_risk_account_block_hours": 24,
}

SETTINGS_BOUNDS = {
    "usage_risk_recidivism_stops": (2, 50),
    "usage_risk_recidivism_window_minutes": (1, 1440),
    "usage_risk_temp_block_minutes": (1, 1440),
    "usage_risk_account_block_stops": (2, 500),
    "usage_risk_account_block_window_hours": (1, 720),
    "usage_risk_account_block_hours": (1, 720),
}

SETTINGS_COLUMNS = tuple(SETTINGS_DEFAULTS)


def _int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return int(default)


def normalize_settings(raw: Optional[dict]) -> dict:
    """Return clean recidivism settings, with defaults and bounds applied."""
    raw = dict(raw or {})
    out = {}
    for key, default in SETTINGS_DEFAULTS.items():
        value = raw.get(key)
        if key == "usage_risk_temp_block_mode":
            value = str(value or default).strip().lower()
            out[key] = value if value in TEMP_BLOCK_MODES else default
            continue
        if key in ("usage_risk_recidivism_stop_all", "usage_risk_account_block_enabled"):
            out[key] = 1 if _int(value, default) == 1 else 0
            continue
        number = _int(value if value not in (None, "") else default, default)
        low, high = SETTINGS_BOUNDS[key]
        out[key] = min(max(number, low), high)
    return out


def temp_block_mode_from_switches(device: bool, ip: bool) -> str:
    """Settings page switches (device, IP address) to usage_risk_temp_block_mode."""
    if device and ip:
        return "both"
    if device:
        return "device"
    return "ip" if ip else "none"


def load_settings(db) -> dict:
    try:
        row = db.query_one(f"SELECT {', '.join(SETTINGS_COLUMNS)} FROM settings WHERE id = 1")
        return normalize_settings(dict(row) if row else {})
    except Exception:
        log_handled_failure("stream_recidivism.load_settings")
        return normalize_settings({})


def recidivism_enabled(cfg: dict) -> bool:
    return bool(cfg.get("usage_risk_recidivism_stop_all")) or cfg.get("usage_risk_temp_block_mode") != "none"


def any_sanction_enabled(cfg: dict) -> bool:
    return recidivism_enabled(cfg) or bool(cfg.get("usage_risk_account_block_enabled"))


def is_sanction_reason(reason: Optional[str]) -> bool:
    return str(reason or "").startswith(SANCTION_REASON_PREFIXES)


# ---------------------------------------------------------------------------
# Users and sessions
# ---------------------------------------------------------------------------

def _user_where(vodum_user_id, external_user_id, server_id, alias: str = "") -> tuple[str, tuple]:
    prefix = f"{alias}." if alias else ""
    if vodum_user_id is not None:
        return f"{prefix}vodum_user_id = ?", (int(vodum_user_id),)
    return (
        f"{prefix}vodum_user_id IS NULL AND {prefix}external_user_id = ? AND {prefix}server_id = ?",
        (str(external_user_id or ""), int(server_id or 0)),
    )


def session_matches_user(session: dict, vodum_user_id, external_user_id, server_id) -> bool:
    if vodum_user_id is not None:
        return session.get("vodum_user_id") is not None and int(session["vodum_user_id"]) == int(vodum_user_id)
    return (
        session.get("vodum_user_id") is None
        and str(session.get("external_user_id") or "") == str(external_user_id or "")
        and int(session.get("server_id") or 0) == int(server_id or 0)
    )


def public_ip(session: dict) -> str:
    ip = str(session.get("ip") or "").strip()
    if not ip or ip.lower() == "unknown" or is_local_ip(ip):
        return ""
    return ip


# ---------------------------------------------------------------------------
# Counting stops
# ---------------------------------------------------------------------------

def count_policy_stops(db, policy_id: int, vodum_user_id, external_user_id, server_id, minutes: int) -> int:
    """Stops made by this limit policy for this user (sanction stops excluded)."""
    where, params = _user_where(vodum_user_id, external_user_id, server_id)
    row = db.query_one(
        f"""
        SELECT COUNT(*) AS n FROM stream_enforcements
        WHERE policy_id = ? AND action = 'kill' AND {where}
          AND COALESCE(reason, '') NOT LIKE 'recidivism_%'
          AND COALESCE(reason, '') NOT LIKE 'blocked_%'
          AND datetime(created_at) >= datetime('now', ?)
        """,
        (int(policy_id), *params, f"-{int(minutes)} minutes"),
    )
    return int((dict(row) if row else {}).get("n") or 0)


def count_account_stops(db, vodum_user_id, external_user_id, server_id, hours: int) -> int:
    """Every stop of this user by a limit policy, sanction stops included."""
    where, params = _user_where(vodum_user_id, external_user_id, server_id, alias="e")
    row = db.query_one(
        f"""
        SELECT COUNT(*) AS n FROM stream_enforcements e
        JOIN stream_policies p ON p.id = e.policy_id
        WHERE e.action = 'kill' AND {where}
          AND p.rule_type IN ('max_streams_per_user', 'max_ips_per_user', 'max_streams_per_ip')
          AND datetime(e.created_at) >= datetime('now', ?)
        """,
        (*params, f"-{int(hours)} hours"),
    )
    return int((dict(row) if row else {}).get("n") or 0)


# ---------------------------------------------------------------------------
# Blocks
# ---------------------------------------------------------------------------

def load_active_blocks(db) -> list[dict]:
    try:
        rows = db.query(
            """
            SELECT id, block_type, block_value, vodum_user_id, external_user_id,
                   server_id, account_username, policy_id, reason, stop_count,
                   created_at, expires_at
            FROM stream_usage_blocks
            WHERE lifted_at IS NULL AND datetime(expires_at) > datetime('now')
            ORDER BY created_at DESC
            """
        )
        return [dict(row) for row in (rows or [])]
    except Exception:
        log_handled_failure("stream_recidivism.load_active_blocks")
        return []


def _active_block_exists(db, block_type, block_value, vodum_user_id, external_user_id, server_id) -> bool:
    where, params = _user_where(vodum_user_id, external_user_id, server_id)
    row = db.query_one(
        f"""
        SELECT 1 FROM stream_usage_blocks
        WHERE block_type = ? AND block_value = ? AND {where}
          AND lifted_at IS NULL AND datetime(expires_at) > datetime('now')
        LIMIT 1
        """,
        (block_type, block_value, *params),
    )
    return bool(row)


def create_block(db, *, block_type, block_value, vodum_user_id, external_user_id, server_id,
                 account_username, policy_id, reason, stop_count, minutes) -> bool:
    if _active_block_exists(db, block_type, block_value, vodum_user_id, external_user_id, server_id):
        return False
    db.execute(
        """
        INSERT INTO stream_usage_blocks(
            block_type, block_value, vodum_user_id, external_user_id, server_id,
            account_username, policy_id, reason, stop_count, expires_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now', ?))
        """,
        (
            block_type, block_value, vodum_user_id, str(external_user_id or ""), int(server_id or 0),
            account_username, int(policy_id), reason, int(stop_count), f"+{int(minutes)} minutes",
        ),
    )
    return True


def lift_block(db, block_id: int) -> bool:
    row = db.query_one(
        "SELECT id FROM stream_usage_blocks WHERE id = ? AND lifted_at IS NULL",
        (int(block_id),),
    )
    if not row:
        return False
    db.execute(
        "UPDATE stream_usage_blocks SET lifted_at = CURRENT_TIMESTAMP WHERE id = ?",
        (int(block_id),),
    )
    logger.warning("[USAGE_BLOCK] lifted manually | block=%s", int(block_id))
    return True


def block_matches_session(block: dict, session: dict) -> bool:
    if not session_matches_user(session, block.get("vodum_user_id"), block.get("external_user_id"), block.get("server_id")):
        return False
    block_type = block.get("block_type")
    if block_type == "account":
        return True
    if block_type == "device":
        return bool(block.get("block_value")) and same_device_identity(session) == block.get("block_value")
    if block_type == "ip":
        return bool(block.get("block_value")) and public_ip(session) == block.get("block_value")
    return False


def blocked_sessions(blocks: Iterable[dict], sessions: Iterable[dict]) -> list[tuple[dict, dict]]:
    """Pair each live session with the first active block that matches it."""
    blocks = list(blocks or [])
    # An account block wins over a device or IP block (clearer reason).
    blocks.sort(key=lambda b: 0 if b.get("block_type") == "account" else 1)
    out = []
    for session in sessions or []:
        for block in blocks:
            if block_matches_session(block, session):
                out.append((block, session))
                break
    return out


def last_stop_id(db, policy_id: int, vodum_user_id, external_user_id, server_id) -> Optional[int]:
    """Id of the latest stop of this user by this policy (the one that triggers)."""
    try:
        where, params = _user_where(vodum_user_id, external_user_id, server_id)
        row = db.query_one(
            f"""
            SELECT id FROM stream_enforcements
            WHERE policy_id = ? AND action = 'kill' AND {where}
            ORDER BY id DESC LIMIT 1
            """,
            (int(policy_id), *params),
        )
        return int(dict(row)["id"]) if row else None
    except Exception:
        log_handled_failure("stream_recidivism.last_stop_id")
        return None


def annotate_stop(db, enforcement_id: int, sanctions: list[dict]) -> None:
    """Attach the sanctions to the stop that triggered them (Monitoring > Policies)."""
    if not sanctions:
        return
    try:
        row = db.query_one(
            "SELECT details_json FROM stream_enforcements WHERE id = ?",
            (int(enforcement_id),),
        )
        if not row:
            return
        try:
            details = json.loads(dict(row).get("details_json") or "{}")
            if not isinstance(details, dict):
                details = {"previous_details": details}
        except Exception:
            details = {}
        existing = details.get("sanctions") if isinstance(details.get("sanctions"), list) else []
        details["sanctions"] = existing + sanctions
        db.execute(
            "UPDATE stream_enforcements SET details_json = ? WHERE id = ?",
            (json.dumps(details, ensure_ascii=False), int(enforcement_id)),
        )
    except Exception:
        log_handled_failure("stream_recidivism.annotate_stop")


def plan_temp_blocks(mode: str, stopped: list[dict], kept: list[dict]) -> list[tuple[str, str]]:
    """Device IDs / public IPs to block, never those of a stream that was kept."""
    if mode not in ("device", "ip", "both"):
        return []
    kept_devices = {same_device_identity(s) for s in kept} - {""}
    kept_ips = {public_ip(s) for s in kept} - {""}
    out: list[tuple[str, str]] = []
    for session in stopped:
        if mode in ("device", "both"):
            identity = same_device_identity(session)
            if identity and identity not in kept_devices and ("device", identity) not in out:
                out.append(("device", identity))
        if mode in ("ip", "both"):
            ip = public_ip(session)
            if ip and ip not in kept_ips and ("ip", ip) not in out:
                out.append(("ip", ip))
    return out


def enforcement_sanctions(reason, details_json) -> list[str]:
    """Sanction codes of an enforcement row, for display.

    A stop made because of a sanction has a reason prefix (blocked_device…);
    the stop that triggered new sanctions carries them in details_json.
    """
    codes: list[str] = []
    reason = str(reason or "")
    for prefix in SANCTION_REASON_PREFIXES:
        if reason.startswith(prefix):
            codes.append(prefix)
            break
    try:
        details = json.loads(details_json or "{}") if isinstance(details_json, str) else (details_json or {})
        sanctions = details.get("sanctions") if isinstance(details, dict) else None
        for sanction in sanctions if isinstance(sanctions, list) else []:
            code = str((sanction or {}).get("type") or "") if isinstance(sanction, dict) else ""
            if code in ("stop_all", "block_device", "block_ip", "block_account") and code not in codes:
                codes.append(code)
    except Exception:
        pass
    return codes
