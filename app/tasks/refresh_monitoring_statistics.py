"""Refresh persisted historical Monitoring views without blocking HTTP reads."""

from core.monitoring import play_totals
from core.monitoring.precomputed import refresh_snapshots


def run(task_id, db):
    from tasks_engine import task_logs

    # Totals first: the Users and Libraries views read them once built.
    ready = play_totals.refresh(db, log=lambda level, message: task_logs(task_id, level, message))
    result = refresh_snapshots(db, waiting_kinds=() if ready else play_totals.VIEW_KINDS)
    if not ready:
        result["play_totals"] = "building"
    if result["errors"]:
        failures = '; '.join(f"{view['key']} ({view['cause']}/{view['error_type']})"
                             for view in result.get('failed_views', []))
        result.update(status="error", message=f"{result['errors']} Monitoring snapshot(s) failed: {failures}; previous data retained")
    return result
