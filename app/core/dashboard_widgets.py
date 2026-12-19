"""Read-only data builders for dashboard widgets."""

from collections import Counter
import logging
from db_manager import isolated_read_operation

from core.error_reporting import request_phase
from core.monitoring.precomputed_views import load_dashboard_activity, load_server_peaks, load_usage_risk_report
from core.server_page_queries import LIBRARY_TYPE_SQL
from core.collection_sync_status import load_collection_sync_issues
from core.dashboard_servers import dashboard_server_preview, load_dashboard_server_resources
from core.dashboard_usage_risk import build_usage_risk_trend
from web.helpers import table_exists


@isolated_read_operation
def get_dashboard_collection_summary(db):
    status = load_collection_sync_issues(db)
    succeeded = sum(not issues for issues in status.values())
    # A configuration with at least one failed library counts as an error, not
    # as "needs review", so failures stay visible on the dashboard.
    errors = sum(any(issue["state"] == "error" for issue in issues) for issues in status.values())
    return {
        "configured": len(status),
        "succeeded": succeeded,
        "needs_review": len(status) - succeeded - errors,
        "errors": errors,
    }


def _bar_day(first_day, index):
    """Date of a bar of the 30-day chart (shown on hover)."""
    from datetime import date, timedelta
    try:
        return (date.fromisoformat(first_day) + timedelta(days=index)).isoformat()
    except (TypeError, ValueError):
        return index + 1


@isolated_read_operation
def get_dashboard_monitoring_summary(db):
    # Plays come from the background view; the request only reads stored counts.
    with request_phase("dashboard_activity_snapshot"):
        activity, _ = load_dashboard_activity(db)
    films = series = 0
    if table_exists(db, "libraries"):
        row = db.query_one(
            f"""
            SELECT
              COALESCE(SUM(CASE WHEN t = 'movie' THEN items ELSE 0 END), 0) AS films,
              COALESCE(SUM(CASE WHEN t = 'shows' THEN items ELSE 0 END), 0) AS series
            FROM (SELECT {LIBRARY_TYPE_SQL} AS t, COALESCE(l.item_count, 0) AS items FROM libraries l)
            """
        )
        films = int((row["films"] if row else 0) or 0)
        series = int((row["series"] if row else 0) or 0)
    pending = activity is None
    activity = activity or {}
    count = lambda key: None if pending else int(activity.get(key) or 0)
    by_day = [int(value or 0) for value in (activity.get("plays_by_day") or [])]
    peak = max(by_day, default=0)
    first_day = activity.get("first_day")
    return {
        # None while the first background calculation is pending: no fake zero.
        "plays_today": count("plays_today"),
        "plays_month": count("plays_month"),
        "movies_watched": count("movies_watched_month"),
        "series_watched": count("series_watched_month"),
        "watch_hours": None if pending else round(int(activity.get("watch_ms_month") or 0) / 3600000),
        "viewers": count("viewers_month"),
        "top_movie": activity.get("top_movie"),
        "top_series": activity.get("top_series"),
        "plays_by_day": [
            {"day": _bar_day(first_day, index), "plays": value, "height": round(value * 100 / peak) if peak else 0}
            for index, value in enumerate(by_day)
        ],
        "plays_peak": peak,
        "films": films,
        "series": series,
    }

@isolated_read_operation
def get_dashboard_subscription_summary(db):
    kills_7d = 0
    if table_exists(db, "stream_enforcements"):
        row = db.query_one(
            """
            SELECT COUNT(*) AS cnt
            FROM stream_enforcements
            WHERE action = 'kill'
              AND datetime(created_at) >= datetime('now', '-7 days')
            """
        )
        kills_7d = int(row["cnt"] or 0) if row else 0

    subscription_stats = []
    if table_exists(db, "subscription_templates"):
        subscription_stats = [dict(row) for row in (db.query(
            """
            SELECT st.id, st.name, COUNT(vu.id) AS user_count
            FROM subscription_templates st
            LEFT JOIN vodum_users vu ON vu.subscription_template_id = st.id
            WHERE COALESCE(st.is_enabled, 1) = 1
            GROUP BY st.id, st.name
            ORDER BY user_count DESC, LOWER(st.name) ASC
            """
        ) or [])]

    user_total = sum(int(item.get("user_count") or 0) for item in subscription_stats)
    colors = ["#8b5cf6", "#f97316", "#60a5fa", "#22c55e", "#f43f5e", "#eab308", "#14b8a6", "#a78bfa"]
    donut_parts = []
    cursor = 0.0

    for index, item in enumerate(subscription_stats):
        count = int(item.get("user_count") or 0)
        percent = round((count / user_total) * 100, 1) if user_total else 0.0
        item["percent"] = percent
        item["color"] = colors[index % len(colors)]
        if count > 0 and user_total > 0:
            donut_parts.append(f"{item['color']} {cursor:.2f}% {cursor + percent:.2f}%")
            cursor += percent

    return {
        "kills_7d": kills_7d,
        "subscription_stats": subscription_stats,
        "subscription_stats_more": len(subscription_stats) > 8,
        "subscription_plan_count": len(subscription_stats),
        "subscription_donut": ", ".join(donut_parts) if donut_parts else "var(--vc-334155,#334155) 0% 100%",
    }

def _build_usage_risk_dashboard(usage_risk_report, history_rows=None):
    rows = usage_risk_report.get("rows") or []

    reasons_counter = Counter()
    for row in rows:
        for reason in row.get("reasons") or []:
            reasons_counter[str(reason)] += 1

    total_reasons = sum(reasons_counter.values()) or 0
    top_reasons = []

    for label, count in reasons_counter.most_common(3):
        percent = round((count / total_reasons) * 100, 1) if total_reasons else 0
        top_reasons.append({
            "label": label,
            "count": count,
            "percent": percent,
        })

    result = {
        "top_reasons": top_reasons,
    }
    result.update(
        build_usage_risk_trend(
            history_rows or [],
            usage_risk_report.get("summary", {}).get("suggested", 0),
        )
    )
    return result

@isolated_read_operation
def get_dashboard_usage_risk(db):
    summary = {"high": 0, "medium": 0, "low": 0, "suggested": 0}
    dashboard = {"top_reasons": [], **build_usage_risk_trend([], 0)}
    try:
        # Prepared by refresh_monitoring_statistics; the card never builds the report.
        report, snapshot = load_usage_risk_report(db, 30)
        if report is None:
            dashboard["pending"] = True
            dashboard["failed"] = bool(snapshot.get("failed"))
            return summary, dashboard
        summary = report.get("summary") or summary
        history = []
        if table_exists(db, "usage_risk_recommendations"):
            history = db.query(
                """
                SELECT vodum_user_id, first_detected_at, last_detected_at
                FROM usage_risk_recommendations
                WHERE datetime(first_detected_at) <= datetime('now')
                  AND datetime(last_detected_at) >= datetime('now', '-13 days', 'start of day')
                """
            ) or []
        dashboard = _build_usage_risk_dashboard(report, history)
    except Exception:
        logging.getLogger(__name__).exception("Usage risk dashboard calculation failed")
        dashboard["error"] = True
    return summary, dashboard

@isolated_read_operation
def get_dashboard_servers(db, order="online_first"):
    servers = [dict(row) for row in (db.query(
        """
        SELECT s.id, s.name, s.type,
               COALESCE(s.url, s.local_url, s.public_url) AS url,
               s.status, s.last_checked, s.server_version
        FROM servers s
        ORDER BY s.type, s.name
        """
    ) or [])]
    for server in servers:
        server["peak_streams_7d"] = 0

    with request_phase("server_peaks_snapshot"):
        peaks, _ = load_server_peaks(db)
    for server in servers:
        # None while the first background calculation is pending: no fake zero.
        server["peak_streams_7d"] = None if peaks is None else peaks.get(int(server["id"]), 0)

    return servers, load_dashboard_server_resources(db, dashboard_server_preview(servers, order=order))
