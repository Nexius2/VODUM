"""Media quality analysis: posters, content ratings, matches and duplicates.

Reads every Plex and Jellyfin movie/series library once and stores the media
that need care for the Curation page. Nothing is written to a server, except
the automatic corrections the administrator enabled on the Curation page.
"""

import time

import requests

from core import media_curation as store
from core.error_reporting import log_handled_failure
from core.media_curation_actions import CurationError, MediaContext, TMDb, auto_fix, tmdb_key
from core.server_cooldown import should_skip_unreachable_server
from tasks_engine import task_logs

LIBRARY_BUDGET_SECONDS = 30 * 60
AUTO_FIX_BUDGET_SECONDS = 20 * 60


def failure_reason(exc):
    """A translation key for the Curation page; never the raw message (it may hold an address)."""
    text = str(exc)
    if text.startswith("media_curation."):
        return text
    if isinstance(exc, (requests.ConnectionError, requests.Timeout)):
        return "media_curation.error.unreachable"
    status = getattr(getattr(exc, "response", None), "status_code", None)
    name = type(exc).__name__
    if status in (401, 403) or name == "Unauthorized":
        return "media_curation.error.unauthorized"
    if status == 404 or name == "NotFound":
        return "media_curation.error.not_found"
    return f"media_curation.error.unexpected:{name}"


def _libraries(db, library_id=None):
    rows = [dict(row) for row in db.query(store.LIBRARIES_SQL)]
    return [row for row in rows if library_id is None or row["id"] == int(library_id)]


def analyze(task_id, db, library_id=None):
    analyzed, failures, skipped = [], 0, 0
    servers, unavailable = {}, set()
    for library in _libraries(db, library_id):
        server_id = library["server_id"]
        if server_id not in servers:
            servers[server_id] = db.query_one("SELECT * FROM servers WHERE id = ?", (server_id,))
        server = dict(servers[server_id]) if servers[server_id] else None
        if not server or should_skip_unreachable_server(server) or server_id in unavailable:
            skipped += 1
            task_logs(task_id, "warning", f"Media quality analysis skipped for {library['server_name']} / {library['name']}: server unavailable")
            continue
        deadline = time.monotonic() + LIBRARY_BUDGET_SECONDS

        def heartbeat():
            if time.monotonic() >= deadline:
                raise TimeoutError("media_curation.read_timeout")

        try:
            summary = store.analyze_library(db, server, library, heartbeat=heartbeat)
            analyzed.append(summary)
            task_logs(task_id, "info", f"Media quality analysis completed for {library['server_name']} / {library['name']}",
                      details=summary)
            if summary.get("episodes_incomplete"):
                task_logs(task_id, "warning",
                          f"Media quality analysis for {library['server_name']} / {library['name']}: episodes with several "
                          "files not checked in time, the previous results are kept",
                          details={"library_id": library["id"], "server_id": server_id})
        except Exception as exc:
            failures += 1
            reason = failure_reason(exc)
            store.mark_library_failed(db, library["id"], reason)
            if isinstance(exc, (requests.ConnectionError, requests.Timeout)):
                unavailable.add(server_id)
            log_handled_failure("media_curation.analyze_library", level="error",
                                context={"library_name": str(library["name"]), "server_name": str(library["server_name"])},
                                library_id=int(library["id"]), server_id=int(server_id))
            task_logs(task_id, "error", f"Media quality analysis failed for {library['server_name']} / {library['name']}",
                      details={"reason": reason, "error": type(exc).__name__, "library_id": library["id"], "server_id": server_id})
    return analyzed, failures, skipped


def auto_correct(task_id, db, library_ids):
    """Fix up to the chosen number of media; a media tried in vain waits store.AUTO_RETRY_DAYS days, so
    each run moves on to other media instead of trying the same ones again."""
    settings = store.get_settings(db)
    fixes = tuple(issue for issue in store.AUTO_FIXES if settings.get(f"auto_{issue}"))
    key = tmdb_key(db)
    if not key:
        # Without a TMDb key no rating can be found: those media must not wait once a key is added.
        fixes = tuple(issue for issue in fixes if issue != "rating")
    if not fixes or not library_ids:
        return {"corrected": 0, "attempted": 0, "nothing_found": 0, "waiting": 0}
    rows = store.auto_candidates(db, fixes, library_ids, settings["auto_limit"])
    tmdb = TMDb(key) if key else None
    deadline = time.monotonic() + AUTO_FIX_BUDGET_SECONDS
    attempted = corrected = nothing_found = 0
    try:
        for row in rows:
            if time.monotonic() >= deadline:
                break
            try:
                with MediaContext(db, row["library_id"], row["media_id"]) as ctx:
                    issues = {r["issue"] for r in db.query(
                        "SELECT issue FROM media_quality_issues WHERE library_id=? AND media_id=?",
                        (row["library_id"], row["media_id"]))}
                    issues -= store.recently_tried_issues(db, row["library_id"], row["media_id"])
                    outcomes = auto_fix(ctx, issues, tmdb=tmdb, fixes=fixes, origin="automatic")
                    attempted += 1
                    store.record_auto_attempts(db, row["library_id"], row["media_id"], outcomes)
                    if any(outcome["state"] == "done" for outcome in outcomes.values()):
                        corrected += 1
                        ctx.recheck()
                    else:
                        nothing_found += 1
            except CurationError as exc:
                # The media itself could not be read (gone, server refused): it waits like the others.
                store.record_auto_attempts(db, row["library_id"], row["media_id"],
                                           {issue: {"state": "error"} for issue in fixes})
                task_logs(task_id, "warning", "Automatic media correction failed",
                          details={"reason": str(exc), "library_id": row["library_id"], "media_id": row["media_id"]})
    finally:
        if tmdb is not None:
            tmdb.close()
    waiting = sum(count for issue, count in store.auto_waiting_counts(db).items() if issue in fixes)
    return {"corrected": corrected, "attempted": attempted, "nothing_found": nothing_found, "waiting": waiting}


def run(task_id, db):
    started = time.monotonic()
    analyzed, failures, skipped = analyze(task_id, db)
    auto = auto_correct(task_id, db, [summary["library_id"] for summary in analyzed])
    duration = round(time.monotonic() - started, 3)
    issues = sum(summary["issues"] for summary in analyzed)
    if failures and not analyzed:
        message = f"Media quality analysis failed for every library ({failures} failures, {skipped} skipped)"
        return {"status": "error", "message": message, "failures": failures, "skipped": skipped}
    task_logs(task_id, "warning" if failures or skipped else "success",
              f"Media quality analysis finished: {len(analyzed)} libraries, {issues} media to review, "
              f"{auto['corrected']} corrected automatically ({auto['attempted']} tried, {auto['nothing_found']} without "
              f"a reliable proposal, {auto['waiting']} waiting {store.AUTO_RETRY_DAYS} days before a new try), "
              f"{failures} failures, {skipped} skipped ({duration}s)")
    return {"status": "warning" if failures or skipped else "ok", "libraries": len(analyzed),
            "issues": issues, "failures": failures, "skipped": skipped, **auto, "duration_seconds": duration}
