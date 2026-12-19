"""ARR availability, API latency, download queue and health history."""
from core.error_reporting import log_handled_failure
import time
from datetime import date, datetime, timedelta, timezone
from db_manager import isolated_read_operation
from core.monitoring.periods import PERIOD_SQL, normalize_period
from core.http_security import server_http_session

SCHEMA = 'CREATE TABLE IF NOT EXISTS arr_monitoring_samples (\n id INTEGER PRIMARY KEY AUTOINCREMENT,\n server_id INTEGER NOT NULL REFERENCES servers(id) ON DELETE CASCADE,\n checked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,\n online INTEGER NOT NULL,\n latency_ms INTEGER,\n queue_count INTEGER,\n health_count INTEGER\n);\nCREATE INDEX IF NOT EXISTS idx_arr_monitoring_server_time ON arr_monitoring_samples(server_id, checked_at);\n'


def collect_arr_sample(db, server, base_url, online):
    queue = health = latency = None
    if online:
        http = server_http_session(server)
        try:
            headers = {"X-Api-Key": server.get("token"), "Accept": "application/json"}
            started = time.monotonic()
            response = http.get(base_url.rstrip("/") + "/api/v3/queue?page=1&pageSize=1",
                                headers=headers, timeout=5, allow_redirects=False)
            latency = round((time.monotonic() - started) * 1000)
            if response.status_code == 200:
                data = response.json()
                if isinstance(data, dict) and type(data.get("totalRecords")) is int:
                    queue = max(0, data["totalRecords"])
            response = http.get(base_url.rstrip("/") + "/api/v3/health", headers=headers,
                                timeout=5, allow_redirects=False)
            if response.status_code == 200:
                data = response.json()
                if isinstance(data, list):
                    health = len(data)
        except Exception:
            log_handled_failure("arr.collect_metrics", server_id=server.get("id"))
            pass  # Missing metrics remain null, never a fabricated zero.
        finally:
            http.close()
    db.execute("""INSERT INTO arr_monitoring_samples
        (server_id, online, latency_ms, queue_count, health_count) VALUES (?,?,?,?,?)""",
        (server["id"], int(online), latency, queue, health))
    db.execute("DELETE FROM arr_monitoring_samples WHERE checked_at < datetime('now', '-366 days')")


def load_arr_monitoring(db, servers, requested_range):
    if not servers:
        return {"servers": [], "days": []}
    return _load_arr_monitoring(db, servers, requested_range)


@isolated_read_operation
def _load_arr_monitoring(db, servers, requested_range):
    delta = {**PERIOD_SQL, "all": "-366 days"}.get(normalize_period(requested_range), "-30 days")
    summaries = [dict(row) for row in (db.query("""SELECT a.server_id,
        COUNT(*) AS checks, ROUND(100.0 * AVG(a.online), 1) AS availability,
        ROUND(AVG(a.latency_ms)) AS latency_ms
        FROM arr_monitoring_samples a JOIN servers s ON s.id=a.server_id
        WHERE s.type IN ('sonarr','radarr') AND a.checked_at >= datetime('now', ?)
        GROUP BY a.server_id""", (delta,)) or [])]
    by_id = {r["server_id"]:r for r in summaries}
    result = []
    for server in servers:
        row = dict(server)
        row.update(by_id.get(server["id"], {}))
        latest = db.query_one("""SELECT queue_count,health_count FROM arr_monitoring_samples
            WHERE server_id=? ORDER BY checked_at DESC,id DESC LIMIT 1""", (server["id"],))
        row.update(dict(latest) if latest else {})
        result.append(row)
    days = [dict(r) for r in (db.query("""SELECT a.server_id,date(a.checked_at) AS day,
        ROUND(100.0*AVG(a.online),1) AS availability, ROUND(AVG(a.latency_ms)) AS latency_ms,
        COUNT(*) AS checks, ROUND(AVG(a.queue_count),1) AS queue_count, MAX(a.health_count) AS health_count
        FROM arr_monitoring_samples a JOIN servers s ON s.id=a.server_id
        WHERE s.type IN ('sonarr','radarr') AND a.checked_at >= datetime('now', ?)
        GROUP BY a.server_id,date(a.checked_at) ORDER BY day""", (delta,)) or [])]
    today = datetime.now(timezone.utc).date()
    for row in result:
        row["uptime_bars"] = availability_bars(days, row["id"], requested_range, today)
    return {"servers":result,"days":days}


def ensure_uptime_bars(arr_monitoring, requested_range):
    """Add uptime bars to a cached snapshot computed before they existed."""
    if not isinstance(arr_monitoring, dict):
        return arr_monitoring
    today = datetime.now(timezone.utc).date()
    days = arr_monitoring.get("days") or []
    for row in arr_monitoring.get("servers") or []:
        if isinstance(row, dict) and "uptime_bars" not in row and row.get("id") is not None:
            row["uptime_bars"] = availability_bars(days, row["id"], requested_range, today)
    return arr_monitoring


RANGE_DAYS = {"7d": 7, "30d": 30, "1m": 30, "6m": 182, "12m": 365, "all": 365}
WEEKLY_AFTER_DAYS = 31


def availability_bars(days, server_id, requested_range, today):
    """Uptime strip: one bucket per day, per week beyond a month; None = no check."""
    span = RANGE_DAYS.get(requested_range, 7)
    per_day = {}
    for row in days:
        if str(row.get("server_id")) != str(server_id) or not row.get("day"):
            continue
        try:
            day = date.fromisoformat(str(row["day"])[:10])
        except ValueError:
            continue
        per_day[day] = (row.get("availability"), int(row.get("checks") or 1))
    start = today - timedelta(days=span)
    if requested_range == "all" and per_day:
        start = max(start, min(per_day))
    step = 7 if span > WEEKLY_AFTER_DAYS else 1
    buckets = []
    bucket_end = today
    while bucket_end >= start:
        buckets.append((max(start, bucket_end - timedelta(days=step - 1)), bucket_end))
        bucket_end -= timedelta(days=step)
    bars = []
    for bucket_start, bucket_end in reversed(buckets):
        total = weight = 0.0
        current = bucket_start
        while current <= bucket_end:
            value, checks = per_day.get(current, (None, 0))
            if value is not None:
                total += float(value) * checks
                weight += checks
            current += timedelta(days=1)
        availability = round(total / weight, 1) if weight else None
        if availability is None:
            level = "none"
        elif availability >= 99.5:
            level = "up"
        elif availability >= 95:
            level = "degraded"
        else:
            level = "down"
        bars.append({"start": bucket_start.isoformat(), "end": bucket_end.isoformat(),
                     "availability": availability, "level": level})
    return bars
