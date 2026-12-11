"""What happened after a stream stop, computed on read (no stored state).

Answers two questions for one enforcement row:
- did the user relaunch after the stop, and how often was it stopped again;
- did the limit stay exceeded without being stopped (an uncut overlap).

Wall-clock intervals are used: a paused stream still counts as playing.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from core.stream_policy_utils import is_local_ip, loads_json

FOLLOWUP_WINDOW_MINUTES = 30
# Shorter excesses are the normal delay between a relaunch and its stop.
UNCUT_MIN_SECONDS = 60
_FORMAT = "%Y-%m-%d %H:%M:%S"
_SUPPORTED_RULES = {"max_ips_per_user", "max_streams_per_user"}


def _as_dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _parse(value):
    if not value:
        return None
    text = str(value).strip().replace("T", " ")[:19]
    try:
        return datetime.strptime(text, _FORMAT)
    except ValueError:
        return None


def _fmt(value: datetime) -> str:
    return value.strftime(_FORMAT)


def _user_sessions(db, vodum_user_id: int, start: datetime, end: datetime) -> list[dict]:
    """History and live sessions of the user overlapping [start, end]."""
    params = (int(vodum_user_id), _fmt(end), _fmt(start))
    history = db.query(
        """
        SELECT h.server_id, h.session_key, h.ip, h.device, h.started_at,
               h.stopped_at AS ended_at
        FROM media_session_history h
        JOIN media_users mu ON mu.id = h.media_user_id
        WHERE mu.vodum_user_id = ?
          AND datetime(h.started_at) <= datetime(?)
          AND datetime(h.stopped_at) >= datetime(?)
        """,
        params,
    ) or []
    live = db.query(
        """
        SELECT ms.server_id, ms.session_key, ms.ip, ms.device,
               COALESCE(ms.started_at, ms.last_seen_at) AS started_at,
               ms.last_seen_at AS ended_at
        FROM media_sessions ms
        JOIN media_users mu ON mu.id = ms.media_user_id
        WHERE mu.vodum_user_id = ?
          AND datetime(COALESCE(ms.started_at, ms.last_seen_at)) <= datetime(?)
          AND datetime(ms.last_seen_at) >= datetime(?)
        """,
        params,
    ) or []
    sessions = []
    for row in [*history, *live]:
        item = dict(row)
        item["_start"] = _parse(item.get("started_at"))
        item["_end"] = _parse(item.get("ended_at"))
        if item["_start"] and item["_end"] and item["_end"] >= item["_start"]:
            sessions.append(item)
    return sessions


def _excess_seconds(sessions, rule_type, limit, allow_local_ip, start, end) -> int:
    """Seconds in [start, end] above the limit, counting only long stretches."""
    points = sorted({start, end, *(
        moment for s in sessions for moment in (s["_start"], s["_end"]) if start < moment < end
    )})
    total = 0
    stretch = 0
    for left, right in zip(points, points[1:]):
        active = [s for s in sessions if s["_start"] <= left and s["_end"] >= right]
        if rule_type == "max_ips_per_user":
            ips = {
                (s.get("ip") or "").strip() for s in active
                if (s.get("ip") or "").strip()
                and (s.get("ip") or "").strip().lower() != "unknown"
                and not (allow_local_ip and is_local_ip(s.get("ip")))
            }
            count = len(ips)
        else:
            count = len({(s.get("server_id"), s.get("session_key")) for s in active})
        if count > limit:
            stretch += int((right - left).total_seconds())
            continue
        if stretch >= UNCUT_MIN_SECONDS:
            total += stretch
        stretch = 0
    if stretch >= UNCUT_MIN_SECONDS:
        total += stretch
    return total


def compute_kill_followup(db, row: dict) -> dict | None:
    """Follow-up of one 'kill' enforcement, or None when it does not apply."""
    if (row.get("action") or "") != "kill" or row.get("vodum_user_id") is None:
        return None
    killed_at = _parse(row.get("created_at"))
    if killed_at is None:
        return None

    window_end = killed_at + timedelta(minutes=FOLLOWUP_WINDOW_MINUTES)
    now = datetime.utcnow().replace(microsecond=0)
    observed_end = min(window_end, now)
    vodum_user_id = int(row["vodum_user_id"])

    later = db.query(
        """
        SELECT action, created_at, server_id, session_key FROM stream_enforcements
        WHERE policy_id = ? AND vodum_user_id = ? AND id > ?
          AND action IN ('kill', 'kill_failed')
          AND datetime(created_at) <= datetime(?)
        ORDER BY id
        """,
        (row.get("policy_id"), vodum_user_id, int(row["enforcement_id"]), _fmt(window_end)),
    ) or []

    target = _as_dict(_as_dict(loads_json(row.get("details_json"))).get("target_session"))
    target_ip = (target.get("ip") or "").strip()
    target_device = (target.get("device") or "").strip()
    target_key = (str(target.get("server_id") or row.get("server_id") or ""), str(row.get("session_key") or ""))

    sessions = _user_sessions(db, vodum_user_id, killed_at, observed_end)
    # A confirmed stop ends the stream at the stop time, even when the
    # collector recorded its end a few seconds later.
    stop_times = {target_key: killed_at}
    for item in later:
        stopped = _parse(item["created_at"])
        if item["action"] == "kill" and stopped:
            stop_times.setdefault((str(item["server_id"] or ""), str(item["session_key"] or "")), stopped)
    for session in sessions:
        stopped = stop_times.get((str(session.get("server_id") or ""), str(session.get("session_key") or "")))
        if stopped and session["_start"] <= stopped < session["_end"]:
            session["_end"] = stopped
    relaunches = sorted(
        (
            s for s in sessions
            if s["_start"] > killed_at
            and (str(s.get("server_id") or ""), str(s.get("session_key") or "")) != target_key
            and (
                (target_ip and (s.get("ip") or "").strip() == target_ip)
                or (target_device and (s.get("device") or "").strip() == target_device)
            )
        ),
        key=lambda s: s["_start"],
    )

    result = {
        "window_minutes": FOLLOWUP_WINDOW_MINUTES,
        "complete": now >= window_end,
        "relaunch_count": len(relaunches),
        "first_relaunch_seconds": (
            int((relaunches[0]["_start"] - killed_at).total_seconds()) if relaunches else None
        ),
        "kills_after": sum(1 for item in later if item["action"] == "kill"),
        "kill_failures_after": sum(1 for item in later if item["action"] == "kill_failed"),
        "uncut_seconds": None,
    }

    rule_type = row.get("rule_type")
    if rule_type in _SUPPORTED_RULES:
        rule = _as_dict(loads_json(row.get("rule_value_json")))
        try:
            limit = int(rule.get("max", 1))
            if rule_type == "max_streams_per_user" and row.get("max_streams_override"):
                limit = int(row["max_streams_override"])
        except (TypeError, ValueError):
            limit = None
        if row.get("policy_server_id"):
            sessions = [s for s in sessions if str(s.get("server_id")) == str(row["policy_server_id"])]
        if limit is not None and limit >= 0:
            result["uncut_seconds"] = _excess_seconds(
                sessions, rule_type, limit, bool(rule.get("allow_local_ip", False)),
                killed_at, observed_end,
            )
    return result
