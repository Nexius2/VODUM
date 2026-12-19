"""Bulk corrections started from the Curation page.

The page only queues the selected media; this task applies the corrections so
they keep running when the administrator leaves the page. One job at a time.
"""

import time

from core import media_curation as store
from core.error_reporting import log_handled_failure
from core.media_curation_actions import CurationError, MediaContext, TMDb, auto_fix, refresh_metadata, tmdb_key
from tasks_engine import task_logs


def _apply(db, action, item, tmdb):
    """Returns corrected, done (nothing applied) or failed."""
    library_id, media_id = item["library_id"], item["media_id"]
    try:
        with MediaContext(db, library_id, media_id) as ctx:
            if action == "refresh":
                refresh_metadata(ctx)
                store.record_action(db, library_id, media_id, ctx.title, "refresh", "manual", "done")
                ctx.recheck()
                return "corrected"
            stored = store.get_item(db, library_id, media_id) if ctx.stored else None
            issues = set(stored["issues"]) if stored else set()
            outcomes = auto_fix(ctx, issues, tmdb=tmdb)
            # The scheduled correction does not try again for a while what this one could not fix.
            store.record_auto_attempts(db, library_id, media_id, {
                issue: outcome for issue, outcome in outcomes.items() if tmdb is not None or issue != "rating"})
            if any(outcome["state"] == "done" for outcome in outcomes.values()):
                ctx.recheck()
                return "corrected"
            if any(outcome["state"] == "error" for outcome in outcomes.values()):
                return "failed"
            return "done"
    except CurationError:
        return "failed"
    except Exception:
        log_handled_failure("media_curation.bulk_item", level="error", library_id=int(library_id))
        return "failed"


RUN_BUDGET_SECONDS = 5 * 60 * 60  # below the 6 h task limit; a longer job goes on in the next run


def process_job(db, job, task_id=None, deadline=None):
    store.start_job(db, job["id"])
    key = tmdb_key(db) if job["action"] == "auto" else None
    tmdb = TMDb(key) if key else None
    state = "done"
    try:
        for item in store.pending_job_items(db, job["id"]):
            if store.job_state(db, job["id"]) not in ("queued", "running"):
                state = "cancelled"
                break
            if deadline is not None and time.monotonic() >= deadline:
                state = None
                break
            store.finish_job_item(db, job["id"], item["position"], _apply(db, job["action"], item, tmdb))
    finally:
        if tmdb is not None:
            tmdb.close()
        if state is not None:
            store.finish_job(db, job["id"], state)
    result = store.current_job(db) or job
    if state is None:
        if task_id is not None:
            task_logs(task_id, "info", f"Curation bulk job {job['id']} paused after {result['done']} of "
                                       f"{result['total']} media; it goes on in the next run")
        return result
    if task_id is not None:
        task_logs(task_id, "success" if state == "done" else "warning",
                  f"Curation bulk job {job['id']} ({job['action']}) {state}: {result['corrected']} corrected, "
                  f"{result['failed']} failed, {result['done']} of {result['total']} processed")
    return result


def run(task_id, db):
    jobs = 0
    deadline = time.monotonic() + RUN_BUDGET_SECONDS
    while time.monotonic() < deadline:
        job = store.active_job(db)
        if not job:
            break
        if job["state"] == "cancelling" and not store.pending_job_items(db, job["id"]):
            store.finish_job(db, job["id"], "cancelled")
            continue
        process_job(db, job, task_id, deadline=deadline)
        jobs += 1
    return {"status": "ok", "jobs": jobs}
