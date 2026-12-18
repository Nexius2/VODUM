"""Viewer ranking shown as a star in the user portal header.

Members are ranked by time watched over the last 30 days. The ranking is a
background view (``monitoring_precomputed``): portal pages read one stored row
and never scan the history themselves.
"""

from __future__ import annotations

from core.error_reporting import log_handled_failure

# Periods offered to the admin, as in Monitoring (7 days to 12 months).
WINDOW_DAYS_CHOICES = (7, 30, 180, 365)
WINDOW_DAYS = 30
# Members shown their place: the first 3, the first 10, or everyone (0).
RANK_LIMITS = (3, 10, 0)
DEFAULT_RANK_LIMIT = 3
# Rows of the admin settings card table.
ADMIN_TOP_SIZE = 10
SNAPSHOT_KIND = "portal_viewer_rank"

# Play rules of the Monitoring totals: one play per server, member, media and
# start minute, counting its longest capped watch time.
_RANKING_SQL = """
WITH plays AS (
  SELECT mu.vodum_user_id AS user_id,
         MAX(MIN(COALESCE(h.watch_ms, 0), CASE WHEN COALESCE(h.duration_ms, 0) > 0
             THEN h.duration_ms ELSE COALESCE(h.watch_ms, 0) END)) AS watch_ms
  FROM media_session_history h
  JOIN media_users mu ON mu.id = h.media_user_id
  WHERE mu.vodum_user_id IS NOT NULL
    AND h.started_at >= datetime('now', ?)
  GROUP BY h.server_id, mu.vodum_user_id, COALESCE(NULLIF(TRIM(h.media_key), ''), 'no_media'),
           COALESCE(strftime('%Y-%m-%d %H:%M', h.started_at), '')
)
SELECT user_id, SUM(watch_ms) AS watch_ms
FROM plays
GROUP BY user_id
HAVING SUM(watch_ms) > 0
ORDER BY watch_ms DESC, user_id
"""


def normalize_rank_limit(value) -> int:
    try:
        limit = int(value)
    except (TypeError, ValueError):
        return DEFAULT_RANK_LIMIT
    return limit if limit in RANK_LIMITS else DEFAULT_RANK_LIMIT


def normalize_window_days(value) -> int:
    try:
        days = int(value)
    except (TypeError, ValueError):
        return WINDOW_DAYS
    return days if days in WINDOW_DAYS_CHOICES else WINDOW_DAYS


def compute_viewer_ranking(db, options=None) -> dict:
    """Competition ranking (1, 2, 2, 4) of members by time watched."""
    days = normalize_window_days((options or {}).get("days"))
    rows = db.query(_RANKING_SQL, (f"-{days} days",)) or []
    ranks = {}
    top = []
    previous = None
    for position, row in enumerate(rows, start=1):
        row = dict(row)
        watch_ms = int(row.get("watch_ms") or 0)
        if previous is None or watch_ms != previous[1]:
            previous = (position, watch_ms)
        ranks[str(int(row["user_id"]))] = previous[0]
        if len(top) < ADMIN_TOP_SIZE:
            top.append([int(row["user_id"]), previous[0], watch_ms])
    return {"window_days": days, "viewers": len(ranks), "ranks": ranks, "top": top}


def load_portal_viewer_rank(db, vodum_user_id: int, *, register: bool = True) -> dict | None:
    """Place shown to one member, or None when hidden, unranked or past the limit."""
    try:
        settings = dict(db.query_one(
            "SELECT portal_show_viewer_rank,portal_viewer_rank_limit,portal_viewer_rank_days FROM settings WHERE id=1") or {})
        if not int(settings.get("portal_show_viewer_rank") or 0):
            return None
        days = normalize_window_days(settings.get("portal_viewer_rank_days"))
        from core.monitoring.precomputed import load_snapshot
        # One prepared ranking per period; the previous period's is dropped after a week unused.
        payload, _metadata = load_snapshot(db, f"{SNAPSHOT_KIND}:{days}d", SNAPSHOT_KIND, {"days": days},
                                           register=register)
    except Exception:
        log_handled_failure("portal.load_viewer_rank")
        return None
    if not payload:
        return None
    rank = (payload.get("ranks") or {}).get(str(int(vodum_user_id)))
    limit = normalize_rank_limit(settings.get("portal_viewer_rank_limit"))
    if not rank or (limit and int(rank) > limit):
        return None
    return {"rank": int(rank), "viewers": int(payload.get("viewers") or 0),
            "days": int(payload.get("window_days") or days)}


def load_admin_viewer_top(db, days) -> dict:
    """First members of the prepared ranking, for the admin settings card."""
    days = normalize_window_days(days)
    try:
        from core.monitoring.precomputed import load_snapshot
        payload, _metadata = load_snapshot(db, f"{SNAPSHOT_KIND}:{days}d", SNAPSHOT_KIND, {"days": days})
    except Exception:
        log_handled_failure("portal.load_viewer_rank_admin")
        return {"ready": False, "rows": []}
    if payload is None or "top" not in payload:
        return {"ready": False, "rows": []}
    entries = [entry for entry in payload.get("top") or [] if len(entry) == 3]
    names = {}
    if entries:
        marks = ",".join("?" for _ in entries)
        for row in db.query(f"SELECT id,username,firstname,lastname FROM vodum_users WHERE id IN ({marks})",
                            tuple(int(entry[0]) for entry in entries)) or []:
            row = dict(row)
            full = " ".join(part for part in (row.get("firstname"), row.get("lastname")) if part)
            names[int(row["id"])] = row.get("username") or full or f"#{row['id']}"
    from core.monitoring.overview_libraries import format_played_duration
    leader_ms = max([int(entry[2]) for entry in entries] or [0])
    rows = [{"user_id": int(user_id), "rank": int(rank), "name": names.get(int(user_id), f"#{user_id}"),
             "watch": format_played_duration(int(watch_ms)),
             # Bar length, relative to the first member.
             "share": max(4, round(int(watch_ms) * 100 / leader_ms)) if leader_ms else 0}
            for user_id, rank, watch_ms in entries]
    return {"ready": True, "rows": rows}
