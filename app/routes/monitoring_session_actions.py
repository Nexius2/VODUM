"""Monitoring > Now playing: admin actions on one live playback."""

from __future__ import annotations

import json
import time

from flask import jsonify, request

from core import media_curation_actions as curation
from core.auth_principal import admin_required
from core.error_reporting import log_handled_failure
from core.i18n import get_translator
from core.stream_enforcer_repository import load_server
from core.stream_provider_actions import kill_session, warn_session
from web.helpers import get_db

STOP_REASON_MAX = 120
# Jellyfin ignores the stop reason: the message is shown first, then playback stops.
JELLYFIN_MESSAGE_TIMEOUT_MS = 10000
JELLYFIN_MESSAGE_READ_SECONDS = 5
STREAM_TYPES = {1: "video", 2: "audio", 3: "subtitle"}


def _failure(code, status=400):
    return jsonify(ok=False, error=code, message=get_translator()(code)), status


def _session(db, session_row_id):
    row = db.query_one(
        """SELECT ms.id, ms.server_id, ms.session_key, ms.media_key, ms.library_section_id,
                  ms.raw_json, LOWER(TRIM(s.type)) AS provider
           FROM media_sessions ms JOIN servers s ON s.id = ms.server_id
           WHERE ms.id = ?""",
        (int(session_row_id),),
    )
    return dict(row) if row else None


def _jellyfin_message_key(session):
    try:
        session_id = (json.loads(session.get("raw_json") or "{}") or {}).get("Id")
    except (TypeError, ValueError):
        session_id = None
    return str(session_id or session["session_key"]).split(":", 1)[0]


def library_for_session(db, session):
    """VODUM library id of a live playback, or None when it is not known."""
    section_id = str(session.get("library_section_id") or "").strip()
    if not section_id:
        return None
    row = db.query_one(
        "SELECT id FROM libraries WHERE server_id = ? AND section_id = ? LIMIT 1",
        (session["server_id"], section_id),
    )
    return int(row["id"]) if row else None


def _clean(value):
    value = str(value or "").strip()
    return value or None


def _plex_details(item):
    files = []
    for media in getattr(item, "media", None) or []:
        for part in getattr(media, "parts", None) or []:
            entry = {"file": _clean(getattr(part, "file", None)), "container": _clean(getattr(part, "container", None) or getattr(media, "container", None)),
                     "size": getattr(part, "size", None), "video": [], "audio": [], "subtitle": []}
            for stream in getattr(part, "streams", None) or []:
                kind = STREAM_TYPES.get(getattr(stream, "streamType", None))
                if not kind:
                    continue
                entry[kind].append({
                    "codec": _clean(getattr(stream, "codec", None)),
                    "language": _clean(getattr(stream, "language", None) or getattr(stream, "languageCode", None)),
                    "title": _clean(getattr(stream, "extendedDisplayTitle", None) or getattr(stream, "displayTitle", None)),
                    "forced": bool(getattr(stream, "forced", False)),
                })
            files.append(entry)
    return files


def _jellyfin_details(data, media_id):
    rows = [row for row in (data or {}).get("Items") or [] if str(row.get("Id")) == str(media_id)]
    files = []
    for source in (rows[0].get("MediaSources") or []) if rows else []:
        entry = {"file": _clean(source.get("Path")), "container": _clean(source.get("Container")),
                 "size": source.get("Size"), "video": [], "audio": [], "subtitle": []}
        for stream in source.get("MediaStreams") or []:
            kind = {"Video": "video", "Audio": "audio", "Subtitle": "subtitle"}.get(stream.get("Type"))
            if not kind:
                continue
            entry[kind].append({
                "codec": _clean(stream.get("Codec")),
                "language": _clean(stream.get("Language")),
                "title": _clean(stream.get("DisplayTitle") or stream.get("Title")),
                "forced": bool(stream.get("IsForced")),
            })
        files.append(entry)
    return files


def _with_media(db, session_row_id, work, failure_code):
    session = _session(db, session_row_id)
    if not session or not str(session.get("media_key") or "").strip():
        return _failure("monitoring.session_action.not_found", 404)
    library_id = library_for_session(db, session)
    if library_id is None:
        return _failure("monitoring.session_action.library_unknown")
    try:
        with curation.MediaContext(db, library_id, str(session["media_key"]).strip()) as ctx:
            return work(ctx)
    except curation.CurationError as exc:
        code = str(exc)
        if code == "media_curation.unsupported_library":
            return _failure("monitoring.session_action.unsupported")
        return _failure(code if code.startswith("media_curation.") else failure_code, 502)
    except Exception:
        log_handled_failure("monitoring.session_action", level="error",
                            server_id=session["server_id"], session_row_id=session["id"])
        return _failure(failure_code, 502)


def register(app):
    @app.post("/api/monitoring/sessions/<int:session_row_id>/stop")
    @admin_required
    def monitoring_session_stop_api(session_row_id):
        db = get_db()
        session = _session(db, session_row_id)
        if not session:
            return _failure("monitoring.session_action.not_found", 404)
        server = load_server(db, session["server_id"])
        if not server:
            return _failure("monitoring.session_action.not_found", 404)
        data = request.get_json(silent=True)
        reason = str((data or {}).get("reason") or "").strip()[:STOP_REASON_MAX] if isinstance(data, dict) else ""
        try:
            if reason and session["provider"] == "jellyfin":
                try:
                    if warn_session(server, _jellyfin_message_key(session), "VODUM", reason,
                                    timeout_ms=JELLYFIN_MESSAGE_TIMEOUT_MS):
                        time.sleep(JELLYFIN_MESSAGE_READ_SECONDS)
                except Exception:
                    log_handled_failure("monitoring.session_stop_message",
                                        server_id=session["server_id"], session_row_id=session["id"])
            stopped = kill_session(server, str(session["session_key"]), reason)
        except Exception:
            log_handled_failure("monitoring.session_stop", level="error",
                                server_id=session["server_id"], session_row_id=session["id"])
            return _failure("monitoring.session_action.stop_failed", 502)
        if not stopped:
            return _failure("monitoring.session_action.stop_failed", 502)
        return jsonify(ok=True)

    @app.post("/api/monitoring/sessions/<int:session_row_id>/refresh")
    @admin_required
    def monitoring_session_refresh_api(session_row_id):
        # Same refresh as Media > Curation, without storing the media there:
        # a playback can be an episode, which the curation does not track.
        def work(ctx):
            curation.refresh_metadata(ctx)
            return jsonify(ok=True)
        return _with_media(get_db(), session_row_id, work, "monitoring.session_action.refresh_failed")

    @app.post("/api/monitoring/sessions/<int:session_row_id>/analyze")
    @admin_required
    def monitoring_session_analyze_api(session_row_id):
        def work(ctx):
            if ctx.provider != "plex":
                return _failure("monitoring.session_action.unsupported")
            try:
                ctx.plex_item().analyze()
            except curation.CurationError:
                raise
            except Exception as exc:
                raise curation.CurationError("media_curation.server_refused") from exc
            return jsonify(ok=True)
        return _with_media(get_db(), session_row_id, work, "monitoring.session_action.analyze_failed")

    @app.get("/api/monitoring/sessions/<int:session_row_id>/details")
    @admin_required
    def monitoring_session_details_api(session_row_id):
        def work(ctx):
            if ctx.provider == "plex":
                files = _plex_details(ctx.plex_item())
            else:
                data = ctx.adapter.request("GET", "/Items", params={"Ids": ctx.media_id, "Fields": "MediaSources,Path"})
                files = _jellyfin_details(data, ctx.media_id)
            if not files:
                return _failure("media_curation.media_not_found", 404)
            return jsonify(ok=True, files=files)
        return _with_media(get_db(), session_row_id, work, "monitoring.session_action.details_failed")
