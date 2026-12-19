"""Reliable dashboard preview for live media sessions."""

import hashlib
import json
from db_manager import isolated_read_operation

def build_now_playing_fragment_key(
    sessions,
    *,
    total_live: int,
    total_transcode: int,
    stale_fallback: bool,
) -> str:
    """Return a stable key for fields that are actually rendered by the widget."""
    visible_sessions = []
    for session in sessions or []:
        visible_sessions.append({
            "id": session.get("id"),
            "server_id": session.get("server_id"),
            "session_key": session.get("session_key"),
            "media_key": session.get("media_key"),
            "media_type": session.get("media_type"),
            "title": session.get("title"),
            "media_year": session.get("media_year"),
            "series_year": session.get("series_year"),
            "grandparent_title": session.get("grandparent_title"),
            "episode_code": session.get("episode_code"),
            "state": session.get("state"),
            "is_transcode": session.get("is_transcode"),
            "client_name": session.get("client_name"),
            "server_name": session.get("server_name"),
            "username": session.get("username"),
            "poster_url": session.get("poster_url"),
            "backdrop_url": session.get("backdrop_url"),
        })

    payload = {
        "total_live": int(total_live or 0),
        "total_transcode": int(total_transcode or 0),
        "stale_fallback": bool(stale_fallback),
        "sessions": visible_sessions,
    }
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:16]


def _task_queue_busy(db) -> bool:
    from web.helpers import table_exists

    if not table_exists(db, "tasks"):
        return False

    row = db.query_one(
        """
        SELECT COUNT(*) AS total
        FROM tasks
        WHERE status IN ('running', 'queued')
           OR COALESCE(queued_count, 0) > 0
        """
    )
    return int(row["total"] or 0) > 0 if row else False


def _totals(db, window_sql: str) -> dict:
    row = db.query_one(
        """
        SELECT
          COUNT(*) AS total_live,
          COALESCE(SUM(CASE WHEN ms.is_transcode = 1 THEN 1 ELSE 0 END), 0) AS total_transcode
        FROM media_sessions ms
        JOIN servers s ON s.id = ms.server_id
        WHERE LOWER(TRIM(s.type)) IN ('plex', 'jellyfin')
          AND datetime(ms.last_seen_at) >= datetime('now', ?)
          AND COALESCE(ms.missing_count, 0) = 0
        """,
        (window_sql,),
    )

    return {
        "total_live": int(row["total_live"] or 0) if row else 0,
        "total_transcode": int(row["total_transcode"] or 0) if row else 0,
    }


def _sessions(db, window_sql: str, limit: int = 6) -> list[dict]:
    rows = db.query(
        """
        SELECT
          ms.id,
          ms.server_id,
          ms.provider,
          ms.session_key,
          ms.media_user_id,
          ms.external_user_id,
          ms.media_key,
          ms.media_type,
          ms.title,
          ms.grandparent_title,
          ms.parent_title,
          ms.state,
          ms.progress_ms,
          ms.duration_ms,
          ms.is_transcode,
          ms.bitrate,
          ms.video_codec,
          ms.audio_codec,
          ms.client_name,
          ms.client_product,
          ms.device,
          ms.ip,
          ms.started_at,
          ms.last_seen_at,
          ms.raw_json,
          ms.poster_ref_json,
          ms.backdrop_ref_json,
          ms.library_section_id,
          ms.missing_count,
          s.name AS server_name,
          s.type AS provider,
          COALESCE(NULLIF(TRIM(vu.username), ''), mu.username) AS username
        FROM media_sessions ms
        JOIN servers s ON s.id = ms.server_id
        LEFT JOIN media_users mu ON mu.id = ms.media_user_id
        LEFT JOIN vodum_users vu ON vu.id = mu.vodum_user_id
        WHERE LOWER(TRIM(s.type)) IN ('plex', 'jellyfin')
          AND datetime(ms.last_seen_at) >= datetime('now', ?)
          AND COALESCE(ms.missing_count, 0) = 0
        ORDER BY
          datetime(COALESCE(ms.started_at, '1970-01-01')) DESC,
          ms.id ASC
        LIMIT ?
        """,
        (window_sql, int(limit)),
    ) or []
    from core.monitoring.mappers import apply_playback_username
    sessions = [dict(row) for row in rows]
    for session in sessions:
        apply_playback_username(session)
    return sessions


@isolated_read_operation
def load_dashboard_now_playing(db, *, live_window_seconds: int = 300) -> dict:
    live_window_sql = f"-{int(live_window_seconds)} seconds"

    sessions = _sessions(db, live_window_sql, limit=6)
    totals = _totals(db, live_window_sql)
    stale_fallback = False

    # The task engine is deliberately sequential. A long-running task can delay
    # collection without ending playback, so retain unconfirmed DB sessions for
    # a bounded period while the queue is genuinely busy.
    if totals["total_live"] <= 0 and _task_queue_busy(db):
        fallback_window_sql = "-30 minutes"
        sessions = _sessions(db, fallback_window_sql, limit=6)
        totals = _totals(db, fallback_window_sql)
        stale_fallback = totals["total_live"] > 0

    return {
        "sessions": sessions,
        "total_live": totals["total_live"],
        "total_transcode": totals["total_transcode"],
        "stale_fallback": stale_fallback,
    }
