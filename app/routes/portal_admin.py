from core.error_reporting import log_handled_failure
from core.portal_media_requests import media_requests_backend_ready
from mailing_utils import build_portal_login_url
from flask import abort, current_app, flash, redirect, render_template, request, url_for, jsonify

from core.i18n import get_translator
from core.auth_principal import admin_required
from core.portal_settings import normalize_portal_settings
from core.portal_local_auth import create_local_invitation, revoke_invitation
from core.portal_audit import record_portal_event
from core.portal_readiness import evaluate_portal_readiness
from core.portal_admin_data import apply_portal_admin_action
from core.portal_email import portal_email_payload
from core.portal_privacy import erase_portal_user_data, export_portal_user_data
from core.portal_system_status import load_portal_system_status
from core.portal_page_data import (
    load_portal_home, load_portal_media_access, load_portal_monitoring,
    load_portal_profile, load_portal_subscription, load_portal_support,
)
from core.portal_auth_methods import list_auth_methods
from core.portal_messages import add_message, list_messages, mark_read, notify_user_of_admin_reply
from core.payment_links import load_payment_links_admin, save_payment_links
from core.portal_banners import (
    banner_exists, delete_banner, load_banner_servers, load_banners_admin,
    local_timezone, normalize_banner_form, save_banner,
)
from core.i18n import get_available_languages
from web.helpers import add_log, get_db, send_email_via_settings


PORTAL_SETTINGS_COLUMNS = """
    portal_enabled,
    portal_local_test_enabled,
    portal_public_url,
    portal_allowed_hostname,
    portal_show_invitations,portal_show_subscription,portal_show_media_access,portal_show_media_requests,portal_show_monitoring,portal_show_support,portal_show_payment,
    portal_show_viewer_rank,portal_viewer_rank_limit,portal_viewer_rank_days,
    portal_request_backend,portal_request_recent_limit,
    portal_request_quota_enabled,portal_request_quota_count,portal_request_quota_days,
    portal_support_content,portal_show_support_email,portal_quick_messages_enabled,
    portal_payment_url,portal_payment_label,
    portal_local_auth_enabled,
    portal_plex_auth_enabled,
    portal_jellyfin_auth_enabled
"""
PORTAL_READINESS_COLUMNS = """
    portal_enabled,portal_public_url,portal_allowed_hostname,brand_name,contact_email,debug_mode,
    portal_show_invitations,portal_show_subscription,portal_show_media_access,portal_show_media_requests,portal_show_monitoring,portal_show_support,portal_show_payment,
    portal_show_viewer_rank,portal_viewer_rank_limit,portal_viewer_rank_days,
    portal_request_backend,portal_request_recent_limit,
    portal_request_quota_enabled,portal_request_quota_count,portal_request_quota_days,
    portal_support_content,portal_show_support_email,portal_quick_messages_enabled,
    portal_payment_url,portal_payment_label,
    portal_local_auth_enabled,portal_plex_auth_enabled,portal_jellyfin_auth_enabled,
    portal_password_min_length,portal_password_require_upper,portal_password_require_lower,
    portal_password_require_digit,portal_password_require_symbol,
    mailing_enabled,smtp_host,smtp_user,mail_from,web_secure_cookies,web_trust_proxy
"""


from core.portal_viewer_rank import load_admin_viewer_top

# Settings that save on their own as soon as they change (switches, choices,
# numbers). Free text (public address, help text) keeps the Save button.
PORTAL_AUTOSAVE_CHECKBOXES = frozenset({
    "portal_enabled",
    "portal_local_auth_enabled", "portal_plex_auth_enabled", "portal_jellyfin_auth_enabled",
    "portal_password_require_upper", "portal_password_require_lower",
    "portal_password_require_digit", "portal_password_require_symbol",
    "portal_show_invitations", "portal_show_subscription", "portal_show_media_access",
    "portal_show_media_requests", "portal_show_monitoring", "portal_show_support",
    "portal_show_payment", "portal_show_viewer_rank",
    "portal_show_support_email", "portal_quick_messages_enabled",
    "portal_request_quota_enabled",
})
PORTAL_AUTOSAVE_VALUES = frozenset({
    "portal_password_min_length",
    "portal_request_backend", "portal_request_recent_limit",
    "portal_request_quota_count", "portal_request_quota_days",
    "portal_viewer_rank_limit", "portal_viewer_rank_days",
})
PORTAL_FORM_TEXT_FIELDS = ("portal_public_url", "portal_support_content")


def portal_form_from_settings(row) -> dict:
    """The settings page form as it would be posted with the stored values."""
    row = dict(row or {})
    form = {}
    for name in PORTAL_AUTOSAVE_CHECKBOXES:
        if int(row.get(name) or 0) == 1:
            form[name] = "1"
    for name in PORTAL_AUTOSAVE_VALUES:
        if row.get(name) is not None:
            form[name] = str(row[name])
    for name in PORTAL_FORM_TEXT_FIELDS:
        form[name] = str(row.get(name) or "")
    return form


def register(app):
    def portal_is_enabled(db) -> bool:
        row = db.query_one("SELECT portal_enabled FROM settings WHERE id=1")
        return bool(row and int(row["portal_enabled"] or 0) == 1)

    @app.context_processor
    def portal_message_badge_context():
        if not request.path.startswith("/communications"):
            return {}
        try:
            db = get_db()
            enabled = portal_is_enabled(db)
            row = db.query_one(
                "SELECT COUNT(*) AS cnt FROM portal_messages WHERE sender_type='user' AND read_by_admin=0"
            ) if enabled else None
        except Exception:
            log_handled_failure("portal.load_unread_count")
            return {"portal_enabled": False, "unread_total": 0}
        return {
            "portal_enabled": enabled,
            "unread_total": int(row["cnt"] or 0) if row else 0,
        }

    @app.get("/communications/messages")
    @admin_required
    def portal_messages_admin_page():
        db = get_db()
        if not portal_is_enabled(db):
            return redirect(url_for("communications_campaigns_page"))
        conversations = [dict(row) for row in (db.query(
            """SELECT c.id,c.status,c.updated_at,vu.id AS vodum_user_id,vu.username,vu.email,
                      SUM(CASE WHEN m.sender_type='user' AND m.read_by_admin=0 THEN 1 ELSE 0 END) AS unread,
                      MAX(m.created_at) AS last_message_at
               FROM portal_conversations c JOIN portal_accounts pa ON pa.id=c.portal_account_id
               JOIN vodum_users vu ON vu.id=pa.vodum_user_id LEFT JOIN portal_messages m ON m.conversation_id=c.id
               GROUP BY c.id ORDER BY COALESCE(MAX(m.created_at),c.updated_at) DESC"""
        ) or [])]
        selected_id = request.args.get("conversation", type=int)
        selected = next((row for row in conversations if row["id"] == selected_id), None)
        if selected is None and conversations:
            selected = conversations[0]
        messages = []
        if selected:
            messages = list_messages(db, selected["id"])
            mark_read(db, selected["id"], "admin")
            selected["unread"] = 0
        unread_total = sum(int(row.get("unread") or 0) for row in conversations)
        return render_template("communications/communications_messages.html", conversations=conversations,
            selected=selected, messages=messages, unread_total=unread_total, current_subpage="messages")

    @app.post("/communications/messages/<int:conversation_id>/reply")
    @admin_required
    def portal_messages_admin_reply(conversation_id):
        db = get_db()
        if not portal_is_enabled(db):
            return redirect(url_for("communications_campaigns_page"))
        if not db.query_one("SELECT id FROM portal_conversations WHERE id=?", (conversation_id,)):
            flash("portal_message_conversation_missing", "error")
            return redirect(url_for("portal_messages_admin_page"))
        try:
            add_message(db, conversation_id, "admin", request.form.get("body"))
        except ValueError as exc:
            flash(str(exc), "error")
        else:
            try:
                notify_user_of_admin_reply(db, conversation_id)
            except Exception:
                current_app.logger.exception("Unable to notify portal user for conversation %s", conversation_id)
            flash("portal_message_sent", "success")
        return redirect(url_for("portal_messages_admin_page", conversation=conversation_id))

    @app.get("/users/<int:user_id>/portal/export")
    @admin_required
    def portal_user_export(user_id):
        payload = export_portal_user_data(get_db(), user_id)
        if not payload:
            return jsonify({"error": "user_not_found"}), 404
        response = jsonify(payload)
        response.headers["Content-Disposition"] = f'attachment; filename="vodum-portal-user-{user_id}.json"'
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/users/<int:user_id>/portal/erase")
    @admin_required
    def portal_user_erase(user_id):
        erased = erase_portal_user_data(get_db(), user_id)
        flash("portal_data_erased" if erased else "portal_not_invited", "success" if erased else "error")
        return redirect(url_for("user_detail", user_id=user_id))

    @app.post("/users/<int:user_id>/portal/action")
    @admin_required
    def portal_user_action(user_id):
        action = str(request.form.get("action") or "")
        event_names = {
            "revoke_invitation": "admin_invitation_revoked", "suspend": "admin_account_suspended",
            "reactivate": "admin_account_reactivated", "force_logout": "admin_forced_logout",
            "reset_auth": "admin_auth_reset",
        }
        try:
            account_id = apply_portal_admin_action(get_db(), user_id, action)
            record_portal_event(get_db(), event_names[action], "success", portal_account_id=account_id)
            if action in {"suspend", "reactivate", "reset_auth"}:
                mail_event = {"suspend": "suspended", "reactivate": "reactivated", "reset_auth": "authentication_changed"}[action]
                payload = portal_email_payload(get_db(), user_id, mail_event)
                if payload:
                    send_email_via_settings(payload["to"], payload["subject"], payload["body"])
            flash("portal_admin_action_done", "success")
        except (ValueError, KeyError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("user_detail", user_id=user_id))

    @app.post("/users/<int:user_id>/portal/invite")
    @admin_required
    def portal_user_invite(user_id):
        db = get_db()
        from core.user_profile_context import has_user_playback
        if has_user_playback(db,user_id):
            flash('activation_already_used','warning')
            return redirect(url_for('user_detail',user_id=user_id))
        from core.user_activation import send_activation
        guided = db.query_one('SELECT id FROM user_activations WHERE vodum_user_id=?', (user_id,))
        if guided:
            try:
                send_activation(db, user_id)
                flash('activation_email_queued', 'success')
            except ValueError as exc:
                flash(str(exc), 'error')
            except Exception:
                log_handled_failure("portal.queue_activation_email")
                flash('portal_invite_send_failed', 'error')
            return redirect(url_for('user_detail', user_id=user_id))
        user = db.query_one("SELECT id,email,username FROM vodum_users WHERE id=?", (user_id,))
        settings = db.query_one(
            "SELECT portal_public_url,portal_local_auth_enabled FROM settings WHERE id=1"
        )
        if not user or not (user["email"] or "").strip():
            flash("portal_invite_email_required", "error")
            return redirect(url_for("user_detail", user_id=user_id))
        if not settings or int(settings["portal_local_auth_enabled"] or 0) != 1:
            flash("portal_local_auth_disabled", "error")
            return redirect(url_for("user_detail", user_id=user_id))
        public_url = (settings["portal_public_url"] or "").strip().rstrip("/")
        if not public_url:
            flash("portal_public_url_required", "error")
            return redirect(url_for("user_detail", user_id=user_id))
        try:
            invitation = create_local_invitation(db, user_id, user["email"])
        except ValueError as exc:
            flash(str(exc), "error")
            return redirect(url_for("user_detail", user_id=user_id))
        activation_url = f"{public_url}/portal/activate?token={invitation['token']}"
        payload = portal_email_payload(db, user_id, "invitation", {"url": activation_url})
        if not payload or not send_email_via_settings(payload["to"], payload["subject"], payload["body"]):
            revoke_invitation(db, invitation["token"])
            flash("portal_invite_send_failed", "error")
            return redirect(url_for("user_detail", user_id=user_id))
        add_log("info", "portal", f"Portal invitation sent for user #{user_id}")
        record_portal_event(db, "invitation_sent", "success", portal_account_id=invitation["portal_account_id"])
        flash("portal_invite_sent", "success")
        return redirect(url_for("user_detail", user_id=user_id))

    @app.get("/settings/portal")
    @admin_required
    def portal_settings_page():
        db = get_db()
        settings = db.query_one(
            f"SELECT {PORTAL_READINESS_COLUMNS} FROM settings WHERE id = 1"
        )
        if not settings:
            flash(get_translator()("flash.settings_row_missing"), "error")
            return redirect(url_for("settings_page"))
        # Help and support needs its portal section; banners need the portal enabled.
        banners_enabled = bool(int(settings["portal_enabled"] or 0))
        tab = request.args.get("tab")
        arr_ready = media_requests_backend_ready(db, 'any')
        # A section's tab opens only while its option is on.
        if not ((tab == "support" and int(settings["portal_show_support"] or 0))
                or (tab == "requests" and int(settings["portal_show_media_requests"] or 0) and arr_ready)
                or (tab == "ranking" and int(settings["portal_show_viewer_rank"] or 0))
                or (tab == "banners" and banners_enabled)):
            tab = "settings"
        readiness = evaluate_portal_readiness(dict(settings), trusted_proxy_networks=current_app.config.get("TRUSTED_PROXY_NETS", ""))
        public_url = str(settings["portal_public_url"] or "").strip().rstrip("/")
        return render_template(
            "settings/portal.html",
            settings=dict(settings),
            portal_arr_ready=arr_ready,
            portal_seerr_ready=media_requests_backend_ready(db, 'seerr'),
            portal_vodum_ready=media_requests_backend_ready(db, 'arr'),
            active_page="portal_settings",
            portal_runtime_ready=readiness["ready"],
            portal_readiness=readiness,
            portal_login_url=build_portal_login_url(public_url),
            payment_links=load_payment_links_admin(db),
            portal_tab=tab,
            # Prepared only while the option is on.
            viewer_rank_top=(load_admin_viewer_top(db, settings["portal_viewer_rank_days"])
                             if int(settings["portal_show_viewer_rank"] or 0) else None),
            portal_banners_enabled=banners_enabled,
            portal_banners_admin=load_banners_admin(db) if banners_enabled else [],
            portal_banner_servers=load_banner_servers(db) if banners_enabled else [],
            portal_banner_timezone=str(local_timezone(db)) if banners_enabled else "",
        )

    def _save_portal_banner(banner_id=None):
        db = get_db()
        if banner_id is not None and not banner_exists(db, banner_id):
            flash("portal_banner_not_found", "error")
            return redirect(url_for("portal_settings_page", tab="banners"))
        valid_servers = {int(server["id"]) for server in load_banner_servers(db)}
        values, server_ids, errors = normalize_banner_form(request.form, valid_server_ids=valid_servers, tz=local_timezone(db))
        if errors:
            translator = get_translator()
            for error in errors:
                flash(translator(error), "error")
            return redirect(url_for("portal_settings_page", tab="banners"))
        saved_id = save_banner(db, banner_id, values, server_ids)
        add_log("info", "settings", "Portal banner saved", {
            "banner_id": saved_id, "level": values["level"], "enabled": bool(values["enabled"]),
            "target_all": bool(values["target_all"]), "servers": len(server_ids),
        })
        flash("portal_banner_saved", "success")
        return redirect(url_for("portal_settings_page", tab="banners"))

    @app.post("/settings/portal/banners")
    @admin_required
    def portal_banner_create():
        return _save_portal_banner()

    @app.post("/settings/portal/banners/<int:banner_id>")
    @admin_required
    def portal_banner_update(banner_id):
        return _save_portal_banner(banner_id)

    @app.post("/settings/portal/banners/<int:banner_id>/delete")
    @admin_required
    def portal_banner_delete(banner_id):
        db = get_db()
        if banner_exists(db, banner_id):
            delete_banner(db, banner_id)
            add_log("info", "settings", "Portal banner deleted", {"banner_id": int(banner_id)})
            flash("portal_banner_deleted", "success")
        else:
            flash("portal_banner_not_found", "error")
        return redirect(url_for("portal_settings_page", tab="banners"))

    @app.post("/settings/portal/payments")
    @admin_required
    def portal_payment_settings_save():
        db = get_db()
        experimental = db.query_one(
            "SELECT debug_mode,portal_show_payment FROM settings WHERE id=1"
        )
        if not experimental or not int(experimental["debug_mode"] or 0) or not int(experimental["portal_show_payment"] or 0):
            flash("payment_experimental_unavailable", "error")
            return redirect(url_for("portal_settings_page"))
        errors = save_payment_links(db, request.form)
        if errors:
            translator = get_translator()
            for error in errors:
                if error == "portal_requests_arr_required":
                    error = "portal_requests_seerr_required" if request.form.get("portal_request_backend") == "seerr" else "portal_requests_vodum_required"
                flash(translator(error), "error")
            return redirect(url_for("portal_settings_page") + "#portal-payments")
        add_log("info", "settings", "Portal external renewal links updated")
        flash("payment_settings_saved", "success")
        return redirect(url_for("portal_settings_page") + "#portal-payments")

    @app.get("/settings/portal/users/search")
    @admin_required
    def portal_admin_user_search():
        db = get_db()
        term = str(request.args.get("q") or "").strip()[:100]
        if len(term) < 2:
            return jsonify({"users": []})
        pattern = f"%{term}%"
        rows = db.query(
            "SELECT id,username,email,firstname,lastname,phone FROM vodum_users "
            "WHERE username LIKE ? OR email LIKE ? OR firstname LIKE ? OR lastname LIKE ? OR phone LIKE ? "
            "ORDER BY LOWER(COALESCE(username,email,firstname,'')),id LIMIT 20",
            (pattern, pattern, pattern, pattern, pattern),
        ) or []
        return jsonify({"users": [dict(row) for row in rows]})

    @app.get("/settings/portal/preview/<int:user_id>/<page>")
    @admin_required
    def portal_admin_user_preview(user_id, page="home"):
        db = get_db()
        home = load_portal_home(db, int(user_id), register=False)
        profile = load_portal_profile(db, int(user_id))
        if not home or not profile:
            flash("portal_admin_user_invalid", "error")
            return redirect(url_for("portal_settings_page"))
        settings = dict(db.query_one(
            "SELECT brand_name,portal_logo_url,portal_show_invitations,portal_show_subscription,portal_show_media_access,portal_show_media_requests,"
            "portal_show_monitoring,portal_show_support,user_notifications_can_override,"
            "discord_enabled,discord_bot_id,discord_bot_token,mailing_enabled,mail_from,smtp_host,"
            "smtp_port,smtp_user,smtp_pass,smtp_auth_method,smtp_oauth_access_token "
            "FROM settings WHERE id=1"
        ) or {})
        features = {
            "subscription": bool(settings.get("portal_show_subscription")),
            "media": bool(settings.get("portal_show_media_access")),
            "requests": bool(settings.get("portal_show_media_requests")),
            "monitoring": bool(settings.get("portal_show_monitoring")),
            "support": bool(settings.get("portal_show_support")),
        }
        common = dict(
            portal_brand_name=settings.get("brand_name"), portal_logo_url=settings.get("portal_logo_url"),
            portal_terms_url=None, portal_privacy_url=None,
            admin_preview=True, preview_user_id=int(user_id), portal_features=features,
            portal_invitations_enabled=bool(settings.get("portal_show_invitations")),
        )
        if page in {"media","system-status"} and not features["media"]:
            abort(404)
        if page in {'media','system-status'}:
            return render_template('portal/system_status.html',accounts=load_portal_media_access(db,user_id),
                health=load_portal_system_status(db,user_id),**common,active_portal_page='system-status')
        if page == "requests" and features["requests"]:
            from core.portal_media_requests import request_libraries, search_media, MediaRequestError
            term = (request.args.get('q') or '').strip()
            results = []
            if term:
                try: results = search_media(db,user_id,'all',term)
                except MediaRequestError as exc: flash(str(exc),'error')
            return render_template('portal/requests.html',libraries=request_libraries(db,user_id),
                results=results,query=term,**common,active_portal_page='requests')
        if page == "home":
            from routes.portal import load_portal_dashboard
            dashboard = load_portal_dashboard(db, int(user_id), {"portal_features": features}, home)
            return render_template("portal/home.html", **dashboard, **common, portal_unread_messages=0, active_portal_page="home")
        if page == "profile":
            from routes.portal import _profile_communication_state
            notifications_can_override, discord_enabled = _profile_communication_state(db, settings)
            account = db.query_one("SELECT id FROM portal_accounts WHERE vodum_user_id=?", (int(user_id),))
            auth_methods = list_auth_methods(db, int(account["id"])) if account else []
            servers = [dict(row) for row in (db.query("SELECT id,name FROM servers WHERE LOWER(type)='jellyfin' ORDER BY name,id") or [])]
            return render_template("portal/profile.html", profile=profile, auth_methods=auth_methods,
                jellyfin_servers=servers, recently_reauthenticated=False, languages=get_available_languages(),
                notifications_can_override=notifications_can_override,
                discord_enabled=discord_enabled,
                **home, accounts=[],
                **common, active_portal_page="profile")
        if page == "subscription" and features["subscription"]:
            return render_template("portal/subscription.html", subscription=load_portal_subscription(db, user_id), referral=profile, **common, active_portal_page="subscription")
        if page == "monitoring" and features["monitoring"]:
            return render_template("portal/monitoring.html", monitoring=load_portal_monitoring(db, user_id, register=False), **common, active_portal_page="monitoring")
        if page == "support" and features["support"]:
            support = load_portal_support(db, user_id)
            if support:
                return render_template("portal/support.html", support=support, **common, active_portal_page="support")
        flash("portal_preview_page_unavailable", "error")
        return redirect(url_for("portal_admin_user_preview", user_id=user_id, page="home"))

    def _validate_portal_form(form, current):
        arr_ready = media_requests_backend_ready(get_db(), form.get('portal_request_backend') or 'arr')
        debug_mode = bool(current and int(current["debug_mode"] or 0) == 1)
        preview = normalize_portal_settings(
            form, activation_ready=True, debug_mode=debug_mode, arr_ready=arr_ready
        )
        candidate = dict(current or {})
        candidate.update(preview.values)
        readiness = evaluate_portal_readiness(candidate, trusted_proxy_networks=current_app.config.get("TRUSTED_PROXY_NETS", ""))
        result = normalize_portal_settings(
            form, activation_ready=readiness["ready"], debug_mode=debug_mode, arr_ready=arr_ready
        )
        translator = get_translator()
        messages = []
        for error in result.errors:
            if error == "portal_requests_arr_required":
                error = "portal_requests_seerr_required" if form.get("portal_request_backend") == "seerr" else "portal_requests_vodum_required"
            messages.append(translator(error))
        return result, messages

    def _write_portal_settings(values):
        get_db().execute(
            """
            UPDATE settings SET
                portal_enabled = :portal_enabled,
                portal_local_test_enabled = :portal_local_test_enabled,
                portal_public_url = :portal_public_url,
                portal_allowed_hostname = :portal_allowed_hostname,
                portal_show_invitations = :portal_show_invitations,
                portal_show_subscription = :portal_show_subscription,
                portal_show_media_access = :portal_show_media_access,
                portal_show_media_requests = :portal_show_media_requests,
                portal_request_backend = :portal_request_backend,
                portal_request_recent_limit = :portal_request_recent_limit,
                portal_request_quota_enabled = :portal_request_quota_enabled,
                portal_request_quota_count = :portal_request_quota_count,
                portal_request_quota_days = :portal_request_quota_days,
                portal_show_monitoring = :portal_show_monitoring,
                portal_show_support = :portal_show_support,
                portal_show_viewer_rank = :portal_show_viewer_rank,
                portal_viewer_rank_limit = :portal_viewer_rank_limit,
                portal_viewer_rank_days = :portal_viewer_rank_days,
                portal_support_content = :portal_support_content,
                portal_show_support_email = :portal_show_support_email,
                portal_quick_messages_enabled = :portal_quick_messages_enabled,
                portal_show_payment = :portal_show_payment,
                portal_payment_url = :portal_payment_url,
                portal_payment_label = :portal_payment_label,
                portal_local_auth_enabled = :portal_local_auth_enabled,
                portal_plex_auth_enabled = :portal_plex_auth_enabled,
                portal_jellyfin_auth_enabled = :portal_jellyfin_auth_enabled
                ,portal_password_min_length = :portal_password_min_length
                ,portal_password_require_upper = :portal_password_require_upper
                ,portal_password_require_lower = :portal_password_require_lower
                ,portal_password_require_digit = :portal_password_require_digit
                ,portal_password_require_symbol = :portal_password_require_symbol
            WHERE id = 1
            """,
            values,
        )

    def _log_portal_settings(values, field=None):
        details = {
            "enabled": bool(values["portal_enabled"]),
            "local_test": bool(values["portal_local_test_enabled"]),
            "local_auth": bool(values["portal_local_auth_enabled"]),
            "plex_auth": bool(values["portal_plex_auth_enabled"]),
            "jellyfin_auth": bool(values["portal_jellyfin_auth_enabled"]),
        }
        if field:
            details["field"] = field
        add_log("info", "settings", "User portal settings updated", details)

    @app.post("/settings/portal")
    @admin_required
    def portal_settings_save():
        saved_tab = request.form.get("portal_tab")
        settings_tab_url = (url_for("portal_settings_page", tab=saved_tab) if saved_tab in {"support", "requests", "ranking"}
                            else url_for("portal_settings_page"))
        current = get_db().query_one(
            f"SELECT {PORTAL_READINESS_COLUMNS} FROM settings WHERE id = 1"
        )
        result, messages = _validate_portal_form(request.form, current)
        if messages:
            for message in messages:
                flash(message, "error")
            return redirect(settings_tab_url)

        _write_portal_settings(result.values)
        _log_portal_settings(result.values)
        flash("portal_settings_saved", "success")
        return redirect(settings_tab_url)

    @app.post("/settings/portal/autosave")
    @admin_required
    def portal_settings_autosave():
        """Save one switch, choice or number from the settings page.

        The other fields keep their stored values, so text typed elsewhere on
        the page and not yet saved is never written by a click."""
        field = str(request.form.get("field") or "")
        if field not in PORTAL_AUTOSAVE_CHECKBOXES and field not in PORTAL_AUTOSAVE_VALUES:
            return jsonify({"ok": False, "errors": [get_translator()("portal_requests_options_invalid")]}), 400
        current = get_db().query_one(
            f"SELECT {PORTAL_READINESS_COLUMNS} FROM settings WHERE id = 1"
        )
        form = portal_form_from_settings(current)
        if not media_requests_backend_ready(get_db(), 'any'):
            # Same as the page: the media requests switch is disabled, so not posted.
            form.pop("portal_show_media_requests", None)
        value = str(request.form.get("value") or "")
        if field in PORTAL_AUTOSAVE_CHECKBOXES:
            if value == "1":
                form[field] = "1"
            else:
                form.pop(field, None)
        else:
            form[field] = value
        result, messages = _validate_portal_form(form, current)
        if messages:
            return jsonify({"ok": False, "errors": messages}), 400
        _write_portal_settings(result.values)
        _log_portal_settings(result.values, field)
        return jsonify({"ok": True, "field": field, "value": result.values.get(field),
                        "enabled": bool(result.values["portal_enabled"])})
