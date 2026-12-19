"""Background views read by the dashboard, user pages and portal.

Each builder runs only in the ``refresh_monitoring_statistics`` task. HTTP
handlers call the ``load_*`` readers, which read one stored row and never run
the builders.
"""

from core.monitoring.precomputed import load_snapshot


def _usage_risk_report(db, options):
    from core.usage_risk import build_usage_risk_report
    return build_usage_risk_report(db, {"period_days": int(options["period_days"])}, persist_history=False)


def _server_peaks(db, options):
    if not db.query_one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='media_session_history'"):
        return []
    return [dict(row) for row in (db.query(
        """
        WITH events AS (
            SELECT server_id, datetime(started_at) AS ts, 1 AS delta
            FROM media_session_history WHERE datetime(stopped_at) >= datetime('now', '-7 days')
            UNION ALL
            SELECT server_id, datetime(stopped_at) AS ts, -1 AS delta
            FROM media_session_history WHERE datetime(stopped_at) >= datetime('now', '-7 days')
        ), running AS (
            SELECT server_id, SUM(delta) OVER (
                PARTITION BY server_id ORDER BY ts
                ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
            ) AS active_count FROM events
        )
        SELECT server_id, MAX(active_count) AS peak FROM running GROUP BY server_id
        """
    ) or [])]


def _local_timezone(db):
    from zoneinfo import ZoneInfo
    row = db.query_one("SELECT timezone FROM settings WHERE id=1")
    try:
        return ZoneInfo((dict(row).get("timezone") if row else None) or "UTC")
    except Exception:
        return ZoneInfo("UTC")


SERIES_MEDIA_TYPES = ("episode", "show", "season", "series", "serie", "tv")


DASHBOARD_ACTIVITY_DAYS = 30


def _dashboard_activity(db, options, *, now=None):
    """Activity of the last 30 days (today included), in the VODUM time zone, counted like Monitoring.

    The ``*_month`` keys are kept for stored payloads; they hold the 30-day window.
    """
    from datetime import datetime, timedelta, timezone
    local_tz = _local_timezone(db)
    local_now = (now or datetime.now(timezone.utc)).astimezone(local_tz)
    day_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    days = DASHBOARD_ACTIVITY_DAYS
    # Calendar days, so the window start stays at local midnight across DST changes.
    window_start = datetime.combine(day_start.date() - timedelta(days=days - 1), datetime.min.time(), tzinfo=local_tz)
    utc = lambda value: value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    result = {"day": day_start.date().isoformat(), "window_days": days,
              "plays_today": 0, "plays_month": 0, "movies_watched_month": 0, "series_watched_month": 0,
              "watch_ms_month": 0, "viewers_month": 0, "top_movie": None, "top_series": None,
              "plays_by_day": [0] * days}
    if not db.query_one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='media_session_history'"):
        return result
    # Same play key as the Monitoring daily statistics: one play per server,
    # viewer, media and start minute, whatever the number of history rows.
    rows = db.query(
        """
        SELECT MAX(datetime(h.stopped_at)) AS stopped_at,
               COALESCE(CAST(mu.vodum_user_id AS TEXT), 'media:' || CAST(mu.id AS TEXT),
                        'external:' || NULLIF(TRIM(h.external_user_id), ''), 'unknown') AS viewer_id,
               MAX(LOWER(TRIM(COALESCE(h.media_type, '')))) AS media_type,
               MAX(TRIM(COALESCE(h.title, ''))) AS title,
               MAX(TRIM(COALESCE(h.grandparent_title, ''))) AS series_title,
               MAX(MIN(COALESCE(h.watch_ms, 0), CASE WHEN COALESCE(h.duration_ms, 0) > 0
                   THEN h.duration_ms ELSE COALESCE(h.watch_ms, 0) END)) AS watch_ms
        FROM media_session_history h
        LEFT JOIN media_users mu ON mu.id = h.media_user_id
        WHERE datetime(h.stopped_at) >= datetime(?)
        GROUP BY h.server_id, viewer_id,
          COALESCE(NULLIF(TRIM(h.media_key), ''), 'no_media'),
          strftime('%Y-%m-%d %H:%M', h.started_at)
        """,
        (utc(window_start),),
    ) or []
    viewers = set()
    titles = {"movie": {}, "series": {}}
    for row in rows:
        row = dict(row)
        stopped = datetime.strptime(row["stopped_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(local_tz)
        index = (stopped.date() - window_start.date()).days
        if 0 <= index < days:
            result["plays_by_day"][index] += 1
        result["plays_month"] += 1
        result["plays_today"] += int(stopped >= day_start)
        result["watch_ms_month"] += max(0, int(row["watch_ms"] or 0))
        viewers.add(row["viewer_id"])
        # Watched titles are counted once across servers (by title).
        if row["media_type"] == "movie":
            kind, title = "movie", row["title"]
        elif row["media_type"] in SERIES_MEDIA_TYPES:
            kind, title = "series", row["series_title"]
        else:
            continue
        if not title:
            continue
        item = titles[kind].setdefault(title.lower(), {"title": title, "viewers": set(), "plays": 0})
        item["viewers"].add(row["viewer_id"])
        item["plays"] += 1
    result["viewers_month"] = len(viewers)
    result["movies_watched_month"] = len(titles["movie"])
    result["series_watched_month"] = len(titles["series"])
    for kind, key in (("movie", "top_movie"), ("series", "top_series")):
        if titles[kind]:
            top = max(titles[kind].values(), key=lambda item: (len(item["viewers"]), item["plays"], item["title"].lower()))
            result[key] = {"title": top["title"], "viewers": len(top["viewers"]), "plays": top["plays"]}
    return result


def _monitoring_user(db, options):
    from core.monitoring.user_detail_stats import compute_monitoring_user_stats
    return compute_monitoring_user_stats(db, options)


def _portal_user(db, options):
    import json
    from core.portal_page_data import compute_portal_statistics
    vodum_user_id = int(options["vodum_user_id"])
    # IP locations of the previous refresh are reused, so new addresses only are looked up.
    previous = {}
    row = db.query_one("SELECT payload_json FROM monitoring_precomputed WHERE cache_key=?", (f"portal_user:{vodum_user_id}",))
    try:
        payload = json.loads(dict(row)["payload_json"] or "null") if row else None
        previous = {item["ip"]: item["ip_location"] for item in (payload or {}).get("ip_rows") or []
                    if item.get("ip") and item.get("ip_location")}
    except (TypeError, ValueError, KeyError, AttributeError):
        previous = {}
    return compute_portal_statistics(db, vodum_user_id, previous_locations=previous)


def _portal_viewer_rank(db, options):
    from core.portal_viewer_rank import compute_viewer_ranking
    return compute_viewer_ranking(db, options)


def _merge_suggestions(db, options):
    from core.user_merge_suggestions import get_merge_suggestions
    # Only the ranking is stored; the picker reads the current accounts.
    return [[int(row["id"]), int(row["merge_score"])]
            for row in get_merge_suggestions(db, int(options["vodum_user_id"]), limit=None)
            if int(row.get("merge_score") or 0) > 0]


BUILDERS = {
    "usage_risk_report": _usage_risk_report,
    "server_peaks": _server_peaks,
    "monitoring_user": _monitoring_user,
    "portal_user": _portal_user,
    "portal_viewer_rank": _portal_viewer_rank,
    "merge_suggestions": _merge_suggestions,
    "dashboard_activity": _dashboard_activity,
}


def load_usage_risk_report(db, period_days):
    return load_snapshot(db, f"usage_risk:{int(period_days)}d", "usage_risk_report", {"period_days": int(period_days)})


def load_server_peaks(db):
    rows, metadata = load_snapshot(db, "server_peaks:7d", "server_peaks", {})
    return None if rows is None else {int(row["server_id"]): int(row["peak"] or 0) for row in rows if row.get("server_id") is not None}, metadata


def load_dashboard_activity(db, *, now=None):
    """Prepared plays of the last 30 days; bars from an earlier day slide to today's window."""
    from datetime import date, datetime, timezone
    payload, metadata = load_snapshot(db, "dashboard_activity", "dashboard_activity", {})
    if payload is None:
        return None, metadata
    days = DASHBOARD_ACTIVITY_DAYS
    if payload.get("window_days") != days:
        # Payload stored before the 30-day window (calendar month): wait for the next refresh.
        return None, metadata
    today = (now or datetime.now(timezone.utc)).astimezone(_local_timezone(db)).date()
    try:
        elapsed = max(0, (today - date.fromisoformat(payload.get("day") or "")).days)
    except ValueError:
        elapsed = days
    if elapsed:
        payload["plays_today"] = 0
    if elapsed >= days:
        payload.update(plays_month=0, movies_watched_month=0, series_watched_month=0, watch_ms_month=0,
                       viewers_month=0, top_movie=None, top_series=None)
    # Days elapsed since the last calculation are shown as empty, not missing.
    by_day = list(payload.get("plays_by_day") or [])[-days:]
    by_day = [0] * (days - len(by_day)) + by_day
    payload["plays_by_day"] = (by_day + [0] * min(elapsed, days))[-days:]
    payload["first_day"] = date.fromordinal(today.toordinal() - days + 1).isoformat()
    return payload, metadata


def load_monitoring_user_stats(db, media_user_id):
    return load_snapshot(db, f"monitoring_user:{int(media_user_id)}", "monitoring_user", {"media_user_id": int(media_user_id)})


def load_portal_statistics(db, vodum_user_id, register=True):
    return load_snapshot(db, f"portal_user:{int(vodum_user_id)}", "portal_user", {"vodum_user_id": int(vodum_user_id)},
                         register=register)


def load_merge_scores(db, vodum_user_id):
    rows, metadata = load_snapshot(db, f"merge_suggestions:{int(vodum_user_id)}", "merge_suggestions", {"vodum_user_id": int(vodum_user_id)})
    return None if rows is None else {int(identifier): int(score) for identifier, score in rows}, metadata
