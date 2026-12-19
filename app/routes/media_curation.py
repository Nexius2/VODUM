"""Media > Curation: films and series without poster, rating or match, and duplicates."""

from __future__ import annotations

from contextlib import nullcontext

from flask import Response, abort, jsonify, render_template, request

from core import media_curation as store
from core import media_curation_actions as actions
from core import media_curation_editor as editor
from core.auth_principal import admin_required
from core.error_reporting import log_handled_failure
from core.i18n import get_translator, load_language_dict
from core.library_language import LANGUAGE_NAMES
from logging_utils import is_debug_mode_enabled
from web.helpers import get_db

TASK_NAME = "analyze_media_quality"
JOB_TASK_NAME = "apply_media_curation"


def _failure(code, status=400, reason=None):
    code = str(code or "media_curation.request_failed")
    if not code.startswith("media_curation.") and not code.startswith("server_config") and not code.startswith("config_deploy"):
        code = "media_curation.request_failed"
    message = get_translator()(code) + (f" ({reason})" if reason else "")
    return jsonify(ok=False, error=code, message=message), status


def _task(db):
    row = db.query_one("SELECT id, enabled, status, queued_count, last_run, next_run FROM tasks WHERE name = ?",
                       (TASK_NAME,))
    return dict(row) if row else None


def _job_status(db):
    """The bulk job shown on the page; a job left behind by a restart is queued again."""
    job = store.current_job(db)
    if not job:
        return None
    task = db.query_one("SELECT id, enabled, status, queued_count FROM tasks WHERE name = ?", (JOB_TASK_NAME,))
    job["waiting"] = False
    if job["state"] in store.JOB_ACTIVE_STATES and task:
        busy = task["status"] in ("running", "queued") or task["queued_count"]
        if not busy:
            from tasks_engine import enqueue_task
            enqueue_task(task["id"])
        job["waiting"] = task["status"] != "running"
    job["queue"] = store.queued_jobs(db, job["id"]) if job["state"] in store.JOB_ACTIVE_STATES else []
    # After an automatic correction, the media whose match was uncertain: their proposals open at once.
    job["unmatched"] = store.job_unmatched(db, job["id"]) if job["action"] == "auto" and job["state"] == "done" else []
    return job


def _reading(db):
    """List reads use their own read-only snapshot: a running task never holds them up."""
    snapshot = getattr(db, "readonly_snapshot", None)
    return snapshot() if snapshot else nullcontext(db)


def _json():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def register(app):
    @app.get("/media/curation")
    @admin_required
    def media_curation_page():
        db = get_db()
        libraries = store.curation_libraries(db)
        translate = get_translator()
        i18n = {key: translate(key) for key in load_language_dict("en") if key.startswith("media_curation.")}
        return render_template(
            "media_curation/curation.html",
            active_page="media_curation",
            libraries=libraries,
            issues=store.ISSUES,
            auto_fixes=store.AUTO_FIXES,
            settings=store.get_settings(db),
            auto_limit_max=store.AUTO_LIMIT_MAX,
            auto_retry_days=store.AUTO_RETRY_DAYS,
            auto_waiting=[(issue, count) for issue, count in store.auto_waiting_counts(db).items() if count],
            task=_task(db),
            has_tmdb=bool(actions.tmdb_key(db)),
            optional_keys_missing=_optional_keys_missing(db),
            language_names=LANGUAGE_NAMES,
            debug_mode=is_debug_mode_enabled(),
            i18n=i18n,
        )

    def _optional_keys_missing(db):
        """The optional sources (External services) without a key, by name: OMDb, fanart.tv."""
        try:
            from core.external_services import services_status
            status = services_status(db)
        except Exception:
            log_handled_failure("curation.external_services_status", level="warning")
            return []
        return [name for service, name in (("omdb", "OMDb"), ("fanart", "fanart.tv"))
                if not status.get(service, {}).get("configured")]

    @app.get("/api/media-curation/items")
    @admin_required
    def media_curation_items_api():
        library_id = request.args.get("library", type=int)
        query = str(request.args.get("q") or "").strip()[:100] or None
        issue = str(request.args.get("issue") or "").strip() or None
        versions = request.args.get("versions") == "1"
        with _reading(get_db()) as db:
            data = store.list_items(db, issue=issue, library_id=library_id, query=query,
                                    page=request.args.get("page", 1, type=int), versions=versions)
            counts = store.issue_counts(db, library_id, query, versions=versions)
        return jsonify(ok=True, counts=counts, **data)

    @app.get("/api/media-curation/status")
    @admin_required
    def media_curation_status_api():
        db = get_db()
        translate = get_translator()
        with _reading(db) as reader:
            libraries = store.curation_libraries(reader)
        for row in libraries:
            error = str(row.get("last_error") or "")
            key, _, kind = error.partition(":")
            if not key.startswith("media_curation."):
                key, kind = "media_curation.error.unexpected", error
            row["error_text"] = translate(key).replace("{error}", kind or "?") if error else ""
        return jsonify(ok=True, task=_task(db), libraries=libraries, job=_job_status(db))

    @app.get("/api/media-curation/ignored")
    @admin_required
    def media_curation_ignored_api():
        with _reading(get_db()) as db:
            items = store.list_ignored(db, request.args.get("library", type=int))
        return jsonify(ok=True, items=items)

    @app.post("/api/media-curation/settings")
    @admin_required
    def media_curation_settings_api():
        payload = _json()
        values = {key: bool(value) for key, value in payload.items() if key in ("auto_poster", "auto_rating", "auto_match")}
        if "auto_limit" in payload:
            values["auto_limit"] = payload["auto_limit"]
        try:
            return jsonify(ok=True, settings=store.save_settings(get_db(), values))
        except ValueError as exc:
            return _failure(str(exc))

    @app.post("/api/media-curation/analyze")
    @admin_required
    def media_curation_analyze_api():
        from tasks_engine import enqueue_task

        db = get_db()
        task = _task(db)
        if not task or not task["enabled"]:
            return _failure("media_curation.task_disabled")
        if task["status"] not in ("running", "queued") and not task["queued_count"]:
            if not enqueue_task(task["id"]):
                return _failure("media_curation.task_disabled")
        return jsonify(ok=True, task=_task(db))

    @app.post("/api/media-curation/jobs")
    @admin_required
    def media_curation_job_create_api():
        from tasks_engine import enqueue_task

        db = get_db()
        payload = _json()
        task = db.query_one("SELECT id, enabled FROM tasks WHERE name = ?", (JOB_TASK_NAME,))
        if not task or not task["enabled"]:
            return _failure("media_curation.job_task_disabled")
        items = payload.get("items") if isinstance(payload.get("items"), list) else []
        try:
            job = store.create_job(db, str(payload.get("action") or ""), items)
        except ValueError as exc:
            busy = ("media_curation.job_queue_full", "media_curation.job_already_queued")
            return _failure(str(exc), 409 if str(exc) in busy else 400)
        if not enqueue_task(task["id"]):
            store.finish_job(db, job["id"], "cancelled")
            store.dismiss_job(db, job["id"])
            return _failure("media_curation.job_task_disabled")
        return jsonify(ok=True, job=_job_status(db), position=job.get("position", 0))

    @app.get("/api/media-curation/selection")
    @admin_required
    def media_curation_selection_api():
        issue = str(request.args.get("issue") or "").strip() or None
        query = str(request.args.get("q") or "").strip()[:100] or None
        with _reading(get_db()) as db:
            items = store.select_all(db, issue=issue, library_id=request.args.get("library", type=int), query=query,
                                     versions=request.args.get("versions") == "1")
        return jsonify(ok=True, items=items, limit=store.SELECT_ALL_MAX)

    @app.post("/api/media-curation/ignore")
    @admin_required
    def media_curation_ignore_many_api():
        items = _json().get("items")
        done = store.ignore_many(get_db(), items if isinstance(items, list) else [])
        return jsonify(ok=True, ignored=done)

    @app.post("/api/media-curation/jobs/<int:job_id>/cancel")
    @admin_required
    def media_curation_job_cancel_api(job_id):
        db = get_db()
        store.cancel_job(db, job_id)
        return jsonify(ok=True, job=_job_status(db))

    @app.post("/api/media-curation/jobs/<int:job_id>/dismiss")
    @admin_required
    def media_curation_job_dismiss_api(job_id):
        db = get_db()
        store.dismiss_job(db, job_id)
        return jsonify(ok=True, job=_job_status(db))

    @app.get("/api/media-curation/preview")
    @admin_required
    def media_curation_preview_api():
        try:
            content, content_type = actions.fetch_preview(request.args.get("url"))
        except actions.CurationError:
            abort(404)
        return Response(content, mimetype=content_type, headers={"Cache-Control": "private, max-age=86400"})

    # ---------------------------------------------------------------- one media
    def _with_media(library_id, media_id, work):
        db = get_db()
        try:
            with actions.MediaContext(db, library_id, media_id) as ctx:
                return work(db, ctx)
        except actions.CurationError as exc:
            return _failure(str(exc), reason=getattr(exc, "reason", None))
        except Exception:
            log_handled_failure("media_curation.action", level="error", library_id=library_id)
            return _failure("media_curation.request_failed", 500)

    def _tmdb(db):
        key = actions.tmdb_key(db)
        return actions.TMDb(key) if key else None

    def _close(tmdb):
        if tmdb is not None:
            tmdb.close()

    @app.get("/api/media-curation/items/<int:library_id>/<media_id>")
    @admin_required
    def media_curation_item_api(library_id, media_id):
        db = get_db()
        item = store.get_item(db, library_id, media_id)
        if not item:
            return _failure("media_curation.media_not_found", 404)
        library = next((row for row in store.curation_libraries(db) if row["id"] == library_id), None)
        return jsonify(ok=True, item=item, library=library, has_tmdb=bool(actions.tmdb_key(db)))

    @app.get("/api/media-curation/items/<int:library_id>/<media_id>/posters")
    @admin_required
    def media_curation_posters_api(library_id, media_id):
        def work(db, ctx):
            tmdb = _tmdb(db)
            try:
                candidates = actions.poster_candidates(ctx, tmdb)
            finally:
                _close(tmdb)
            return jsonify(ok=True, candidates=candidates, language=ctx.language, language_set=ctx.language_set)
        return _with_media(library_id, media_id, work)

    @app.post("/api/media-curation/items/<int:library_id>/<media_id>/posters")
    @admin_required
    def media_curation_apply_poster_api(library_id, media_id):
        wanted = str(_json().get("id") or "")

        def work(db, ctx):
            tmdb = _tmdb(db)
            try:
                candidate = next((c for c in actions.poster_candidates(ctx, tmdb) if c["id"] == wanted), None)
            finally:
                _close(tmdb)
            if candidate is None:
                return _failure("media_curation.candidate_unavailable")
            actions.apply_poster(ctx, candidate)
            store.record_action(db, library_id, media_id, ctx.title, "poster", "manual", "done", candidate["source"])
            return jsonify(ok=True, result=ctx.recheck())
        return _with_media(library_id, media_id, work)

    @app.get("/api/media-curation/items/<int:library_id>/<media_id>/matches")
    @admin_required
    def media_curation_matches_api(library_id, media_id):
        def work(db, ctx):
            candidates = actions.match_candidates(ctx, request.args.get("title"), request.args.get("year"))
            # best: the proposal the automatic correction would apply (the window applies it at once).
            best = actions.best_match(ctx, candidates)
            return jsonify(ok=True, candidates=[{k: v for k, v in c.items() if k != "_match"} for c in candidates],
                           defaults=ctx.search_defaults(), best=best["id"] if best else None)
        return _with_media(library_id, media_id, work)

    @app.post("/api/media-curation/items/<int:library_id>/<media_id>/matches")
    @admin_required
    def media_curation_apply_match_api(library_id, media_id):
        data = _json()

        def work(db, ctx):
            candidates = actions.match_candidates(ctx, data.get("title"), data.get("year"))
            candidate = next((c for c in candidates if c["id"] == str(data.get("id") or "")), None)
            if candidate is None:
                return _failure("media_curation.candidate_unavailable")
            applied = actions.apply_match(ctx, candidate)
            ctx._item = None
            store.record_action(db, library_id, media_id, ctx.title, "match", "manual", "done", candidate["name"])
            return jsonify(ok=True, result=ctx.recheck(), locked=bool(applied.get("locked")))
        return _with_media(library_id, media_id, work)

    @app.get("/api/media-curation/items/<int:library_id>/<media_id>/rating")
    @admin_required
    def media_curation_rating_api(library_id, media_id):
        def work(db, ctx):
            tmdb = _tmdb(db)
            try:
                suggestions = actions.rating_suggestions(ctx, tmdb) if tmdb else []
            finally:
                _close(tmdb)
            return jsonify(ok=True, suggestions=suggestions, has_tmdb=tmdb is not None,
                           country=ctx.country, language_set=ctx.language_set,
                           links=[] if suggestions else actions.rating_links(ctx))
        return _with_media(library_id, media_id, work)

    @app.post("/api/media-curation/items/<int:library_id>/<media_id>/rating")
    @admin_required
    def media_curation_apply_rating_api(library_id, media_id):
        value = str(_json().get("value") or "").strip()

        def work(db, ctx):
            actions.apply_rating(ctx, value)
            store.record_action(db, library_id, media_id, ctx.title, "rating", "manual", "done", value)
            return jsonify(ok=True, result=ctx.recheck())
        return _with_media(library_id, media_id, work)

    @app.get("/api/media-curation/items/<int:library_id>/<media_id>/metadata")
    @admin_required
    def media_curation_metadata_api(library_id, media_id):
        return _with_media(library_id, media_id, lambda db, ctx: jsonify(ok=True, **editor.read_metadata(ctx)))

    @app.post("/api/media-curation/items/<int:library_id>/<media_id>/metadata")
    @admin_required
    def media_curation_save_metadata_api(library_id, media_id):
        values = _json().get("values")

        def work(db, ctx):
            changed = editor.save_metadata(ctx, values)
            if changed:
                store.record_action(db, library_id, media_id, ctx.title, "edit", "manual", "done", ", ".join(changed))
            return jsonify(ok=True, changed=changed, result=ctx.recheck())
        return _with_media(library_id, media_id, work)

    @app.get("/api/media-curation/items/<int:library_id>/<media_id>/delete")
    @admin_required
    def media_curation_can_delete_api(library_id, media_id):
        return _with_media(library_id, media_id,
                           lambda db, ctx: jsonify(ok=True, can_delete=editor.plex_can_delete(ctx) if ctx.provider == "plex" else True))

    @app.post("/api/media-curation/items/<int:library_id>/<media_id>/delete")
    @admin_required
    def media_curation_delete_api(library_id, media_id):
        # One media at a time, and only with an explicit confirmation: the files are deleted too.
        if _json().get("confirm") is not True:
            return _failure("media_curation.delete_unconfirmed")

        def work(db, ctx):
            title = ctx.title
            editor.delete_media(ctx)
            store.record_action(db, library_id, media_id, title, "delete", "manual", "done")
            return jsonify(ok=True)
        return _with_media(library_id, media_id, work)

    @app.post("/api/media-curation/items/<int:library_id>/<media_id>/delete-file")
    @admin_required
    def media_curation_delete_file_api(library_id, media_id):
        # One file of a media with several, with an explicit confirmation naming it.
        data = _json()
        file = str(data.get("file") or "")
        if data.get("confirm") is not True or not file:
            return _failure("media_curation.delete_unconfirmed")

        def work(db, ctx):
            title = ctx.title
            result = editor.delete_file(ctx, file, episode=str(data.get("episode") or "") or None)
            store.record_action(db, library_id, media_id, title, "delete_file", "manual", "done", file)
            return jsonify(ok=True, result=result)
        return _with_media(library_id, media_id, work)

    @app.post("/api/media-curation/items/<int:library_id>/<media_id>/refresh")
    @admin_required
    def media_curation_refresh_api(library_id, media_id):
        def work(db, ctx):
            actions.refresh_metadata(ctx)
            store.record_action(db, library_id, media_id, ctx.title, "refresh", "manual", "done")
            return jsonify(ok=True, result=ctx.recheck())
        return _with_media(library_id, media_id, work)

    @app.post("/api/media-curation/items/<int:library_id>/<media_id>/auto")
    @admin_required
    def media_curation_auto_api(library_id, media_id):
        def work(db, ctx):
            issues = set(store.get_item(db, library_id, media_id)["issues"]) if ctx.stored else set()
            tmdb = _tmdb(db)
            try:
                outcomes = actions.auto_fix(ctx, issues, tmdb=tmdb)
            finally:
                _close(tmdb)
            return jsonify(ok=True, outcomes=outcomes, result=ctx.recheck())
        return _with_media(library_id, media_id, work)

    @app.post("/api/media-curation/items/<int:library_id>/<media_id>/ignore")
    @admin_required
    def media_curation_ignore_api(library_id, media_id):
        try:
            store.ignore_media(get_db(), library_id, media_id)
        except ValueError as exc:
            return _failure(str(exc), 404)
        return jsonify(ok=True)

    @app.post("/api/media-curation/items/<int:library_id>/<media_id>/restore")
    @admin_required
    def media_curation_restore_api(library_id, media_id):
        store.restore_media(get_db(), library_id, media_id)
        return jsonify(ok=True)
