from __future__ import annotations

import math

from db_manager import isolated_read_operation


DASHBOARD_SERVER_LIMIT = 6
# Remembered per browser, like the Monitoring table sorts.
DASHBOARD_SERVER_ORDER_COOKIE = "dashboard_servers_order"
DASHBOARD_SERVER_ORDERS = ("online_first", "offline_first")


def dashboard_server_order(value) -> str:
    value = str(value or "").strip().lower()
    return value if value in DASHBOARD_SERVER_ORDERS else "online_first"


def _status_rank(server, order):
    status = str(server.get("status") or "").strip().lower()
    if order == "offline_first":
        return 0 if status == "down" else 2 if status == "up" else 1
    return 0 if status == "up" else 1


@isolated_read_operation
def load_dashboard_server_resources(db, servers):
    """Reuse recent monitoring measurements for the displayed cards only."""
    from core.monitoring.resource_stats import load_server_resource_stats
    from web.helpers import table_exists

    rows = [dict(server) for server in servers]
    if not table_exists(db, 'monitoring_server_resources'):
        return rows
    online = [row['id'] for row in rows if row.get('status') == 'up']
    resources = load_server_resource_stats(db, online, max_age_seconds=600)
    for row in rows:
        resource = resources.get(int(row['id']), {}) if row.get('status') == 'up' else {}
        for key in ('server_cpu_pct', 'server_ram_pct'):
            row[key] = None
            if not resource.get('server_resource_available') or resource.get(key) is None:
                continue
            try:
                value = float(resource[key])
                if math.isfinite(value) and value >= 0:
                    row[key] = min(100, value)
            except (TypeError, ValueError):
                pass
    return rows


def dashboard_server_preview(servers, limit: int = DASHBOARD_SERVER_LIMIT, order: str = "online_first") -> list[dict]:
    rows = [dict(server) for server in (servers or [])]
    order = dashboard_server_order(order)
    rows.sort(
        key=lambda server: (
            _status_rank(server, order),
            -int(server.get("peak_streams_7d") or 0),
            str(server.get("name") or "").casefold(),
        )
    )
    return rows[:max(0, int(limit))]


def dashboard_server_initial_preview(servers, db=None, order: str = "online_first"):
    """Render known server state from the prepared peaks, without computing them."""
    rows = [dict(server) for server in (servers or [])]
    peaks = {}
    if db is not None:
        from core.monitoring.precomputed_views import load_server_peaks
        peaks = load_server_peaks(db)[0] or {}
    for server in rows:
        server["peak_streams_7d"] = peaks.get(int(server["id"]))
    return dashboard_server_preview(rows, order=order)
