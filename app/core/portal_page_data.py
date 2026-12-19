from __future__ import annotations

import json
from datetime import date, datetime
from urllib.parse import urlsplit
from db_manager import isolated_read_operation

from core.monitoring.ip_location import is_public_ip, load_ip_locations, parse_stream_ip, peek_ip_locations
from core.subscription_value_format import format_subscription_value


_PORTAL_POLICY_RULES = {
    "max_streams_per_user": "portal_limit_streams_user",
    "max_streams_per_ip": "portal_limit_streams_ip",
    "max_ips_per_user": "portal_limit_ips_user",
    "max_bitrate_kbps": "portal_limit_bitrate",
    "max_transcodes_global": "portal_limit_transcodes",
    "device_allowlist": "portal_limit_devices",
}


def _json_object(raw) -> dict:
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


def _subscription_limits(raw) -> list[dict]:
    try:
        policies = json.loads(raw or "[]")
    except (TypeError, ValueError):
        policies = []
    limits = []
    for policy in policies if isinstance(policies, list) else []:
        if not isinstance(policy, dict) or str(policy.get("is_enabled", "1")) != "1":
            continue
        rule_type = str(policy.get("rule_type") or "")
        label = _PORTAL_POLICY_RULES.get(rule_type)
        rule = policy.get("rule") if isinstance(policy.get("rule"), dict) else {}
        if not label:
            continue
        value = rule.get("max")
        if rule_type == "max_bitrate_kbps":
            value = rule.get("max_kbps", value)
        if rule_type == "device_allowlist":
            devices = rule.get("allowed_devices") or rule.get("devices") or []
            value = len(devices) if isinstance(devices, list) else None
        if value is not None:
            limits.append({"label": label, "value": value})
    return limits


def load_portal_home(db, vodum_user_id: int, register: bool = True) -> dict | None:
    user = db.query_one(
        """
        SELECT vu.id,vu.username,vu.firstname,vu.lastname,vu.email,vu.status,
               vu.expiration_date,vu.renewal_date,st.name AS subscription_name
        FROM vodum_users vu
        LEFT JOIN subscription_templates st ON st.id=vu.subscription_template_id
        WHERE vu.id=?
        """,
        (int(vodum_user_id),),
    )
    if not user:
        return None
    stats = db.query_one(
        """
        SELECT COUNT(DISTINCT mu.server_id) AS server_count,
               COUNT(DISTINCT mul.library_id) AS library_count
        FROM media_users mu
        LEFT JOIN media_user_libraries mul ON mul.media_user_id=mu.id
        WHERE mu.vodum_user_id=?
        """,
        (int(vodum_user_id),),
    )
    from core.monitoring.precomputed_views import load_portal_statistics
    prepared, _ = load_portal_statistics(db, vodum_user_id, register=register)
    playback = None
    if prepared is not None:
        all_time = prepared["periods"]["all_time"]
        playback = {"session_count": all_time["plays"], "watch_ms": all_time["watch_ms"]}
    provider_rows = db.query(
        "SELECT mu.type,mu.details_json,s.status AS server_status FROM media_users mu "
        "JOIN servers s ON s.id=mu.server_id WHERE mu.vodum_user_id=?",
        (int(vodum_user_id),),
    ) or []
    alerts = []
    status = str(user["status"] or "").lower()
    if status in {"pre_expired", "reminder", "expired", "suspended"}:
        alerts.append({"level": "warning", "message": f"portal_alert_status_{status}", "target": "subscription"})
    if any(str(row["server_status"] or "").lower() == "down" for row in provider_rows):
        alerts.append({"level": "warning", "message": "portal_alert_server_unavailable", "target": "media"})
    if any(str(_json_object(row["details_json"]).get("provider_presence") or "").lower() in {"removed", "disabled"} for row in provider_rows):
        alerts.append({"level": "warning", "message": "portal_alert_provider_access", "target": "media"})
    user = dict(user)
    expiration = None
    raw_expiration = str(user.get("expiration_date") or "").strip()
    if raw_expiration:
        try:
            expiration = datetime.fromisoformat(raw_expiration.replace("Z", "+00:00")).date()
        except ValueError:
            try:
                expiration = date.fromisoformat(raw_expiration[:10])
            except ValueError:
                expiration = None
    user["expiration_display"] = expiration.strftime("%d/%m/%Y") if expiration else None
    user["days_remaining"] = max(0, (expiration - date.today()).days) if expiration else None
    user["subscription_expired"] = bool(expiration and expiration < date.today())
    user["subscription_inactive"] = status in {"inactive", "disabled", "suspended", "deleted"}
    session_count = int(playback["session_count"] or 0) if playback else 0
    watch_ms = int(playback["watch_ms"] or 0) if playback else 0
    return {
        "user": user,
        "server_count": int(stats["server_count"] or 0) if stats else 0,
        "library_count": int(stats["library_count"] or 0) if stats else 0,
        "session_count": session_count,
        "session_count_display": f"{session_count:,}".replace(",", " "),
        "watch_ms": watch_ms,
        "watch_hours": watch_ms // 3600000,
        "watch_minutes": (watch_ms % 3600000) // 60000,
        "alerts": alerts,
        "stats_pending": prepared is None,
    }


def load_portal_profile(db, vodum_user_id: int) -> dict | None:
    row = db.query_one(
        """
        SELECT id,username,firstname,lastname,email,second_email,phone,status,created_at,
               preferred_language,notifications_order_override,discord_user_id,discord_name
        FROM vodum_users WHERE id=?
        """,
        (int(vodum_user_id),),
    )
    if not row:
        return None
    profile = dict(row)
    # Only expose usernames of directly related users, never their contact details.
    referrer = db.query_one(
        """SELECT sponsor.username FROM vodum_users owner
           JOIN vodum_users sponsor ON sponsor.id = owner.referrer_user_id
           WHERE owner.id = ?""",
        (int(vodum_user_id),),
    )
    profile["referrer"] = dict(referrer) if referrer else None
    profile["referred_users"] = [dict(item) for item in (db.query(
        """SELECT username FROM vodum_users WHERE referrer_user_id = ?
           ORDER BY username COLLATE NOCASE, id""",
        (int(vodum_user_id),),
    ) or [])]
    return profile


def normalize_portal_profile(form) -> tuple[dict, tuple[str, ...]]:
    from core.user_phone import normalize_phone

    phone_error = None
    try:
        phone = normalize_phone(form.get("phone"))
    except ValueError as exc:
        phone = None
        phone_error = str(exc)
    values = {
        "firstname": str(form.get("firstname") or "").strip()[:100] or None,
        "lastname": str(form.get("lastname") or "").strip()[:100] or None,
        "second_email": str(form.get("second_email") or "").strip().lower()[:254] or None,
        "phone": phone,
        "preferred_language": str(form.get("preferred_language") or "").strip().lower()[:10] or None,
        "notifications_order_override": str(form.get("notifications_order_override") or "").strip().lower() or None,
        "discord_user_id": str(form.get("discord_user_id") or "").strip()[:64] or None,
        "discord_name": str(form.get("discord_name") or "").strip()[:100] or None,
    }
    errors = []
    if phone_error:
        errors.append(phone_error)
    email = values["second_email"]
    if email and (" " in email or email.count("@") != 1 or "." not in email.rsplit("@", 1)[1]):
        errors.append("portal_profile_email_invalid")
    if values["preferred_language"] not in {None, "en", "fr", "de", "es", "it"}:
        errors.append("portal_profile_language_invalid")
    if values["notifications_order_override"] not in {None, "email", "discord", "email,discord", "discord,email"}:
        errors.append("portal_profile_notifications_invalid")
    return values, tuple(errors)


def update_portal_profile(db, vodum_user_id: int, values: dict, *, notifications_can_override=True, discord_enabled=False) -> None:
    db.execute(
        "UPDATE vodum_users SET firstname=?,lastname=?,second_email=?,phone=?,preferred_language=?,"
        "notifications_order_override=CASE WHEN ?=1 THEN ? ELSE notifications_order_override END,"
        "discord_user_id=CASE WHEN ?=1 THEN ? ELSE discord_user_id END,"
        "discord_name=CASE WHEN ?=1 THEN ? ELSE discord_name END WHERE id=?",
        (
            values.get("firstname"), values.get("lastname"),
            values.get("second_email"), values.get("phone"), values.get("preferred_language"),
            int(bool(notifications_can_override)), values.get("notifications_order_override"),
            int(bool(discord_enabled)), values.get("discord_user_id"),
            int(bool(discord_enabled)), values.get("discord_name"), int(vodum_user_id),
        ),
    )


def load_portal_subscription(
    db, vodum_user_id: int, *, include_available_plans: bool = False
) -> dict | None:
    row = db.query_one(
        """
        SELECT vu.id,vu.status,vu.created_at,vu.expiration_date,vu.renewal_date,
               vu.username,vu.renewal_method,vu.max_streams_override,vu.subscription_template_id,
               st.name AS subscription_name,st.notes AS subscription_notes,
               st.duration_days,st.subscription_value,st.is_lifetime,st.policies_json,
               (SELECT portal_payment_url FROM settings WHERE id=1) AS portal_payment_url,
               (SELECT portal_payment_label FROM settings WHERE id=1) AS portal_payment_label,
               0 AS portal_show_payment,
               (SELECT subscription_currency FROM settings WHERE id=1) AS subscription_currency
        FROM vodum_users vu
        LEFT JOIN subscription_templates st ON st.id=vu.subscription_template_id
        WHERE vu.id=?
        """,
        (int(vodum_user_id),),
    )
    if not row:
        return None
    subscription = dict(row)
    from core.payment_links import load_applicable_payment_links
    subscription["subscription_value"] = format_subscription_value(
        subscription.get("subscription_value")
    )
    subscription["payment_links"] = load_applicable_payment_links(db, subscription.get("subscription_template_id"), {
        "username": subscription.get("username"), "user_id": subscription.get("id"),
        "plan": subscription.get("subscription_name"), "amount": subscription.get("subscription_value"),
        "currency": subscription.get("subscription_currency"),
    })
    subscription["days_remaining"] = None
    if not subscription.get("is_lifetime"):
        try:
            expiration = date.fromisoformat(
                str(subscription.get("expiration_date") or "")[:10]
            )
            subscription["days_remaining"] = max(0, (expiration - date.today()).days)
        except ValueError:
            pass
    subscription["limits"] = _subscription_limits(subscription.pop("policies_json", "[]"))
    if subscription.get("max_streams_override") is not None:
        subscription["limits"] = [
            limit for limit in subscription["limits"]
            if limit["label"] != "portal_limit_streams_user"
        ]
        subscription["limits"].insert(0, {
            "label": "portal_limit_streams_user",
            "value": subscription["max_streams_override"],
        })
    renewal = str(subscription.get("renewal_method") or "").strip()
    parsed = urlsplit(renewal)
    subscription["renewal_url"] = renewal if parsed.scheme == "https" and parsed.netloc else None
    plans = []
    if include_available_plans:
        plans = db.query(
            "SELECT id,name,notes,duration_days,subscription_value,is_lifetime "
            "FROM subscription_templates WHERE is_enabled=1 AND hide_from_portal=0 AND id<>COALESCE(?,0) "
            "ORDER BY subscription_value ASC,name ASC",
            (subscription.get("subscription_template_id"),),
        ) or []
    subscription["available_plans"] = []
    for source in plans:
        plan = dict(source)
        plan["subscription_value"] = format_subscription_value(plan.get("subscription_value"))
        subscription["available_plans"].append(plan)
    return subscription


def load_portal_media_access(db, vodum_user_id: int) -> list[dict]:
    rows = db.query(
        """
        SELECT mu.id,mu.type,mu.username,mu.accepted_at,mu.joined_at,
               mu.details_json,mu.raw_json,
               s.id AS server_id,s.name AS server_name,s.type AS server_type,s.status AS server_status,
               l.id AS library_id,l.name AS library_name,l.type AS library_type
        FROM media_users mu
        JOIN servers s ON s.id=mu.server_id
        LEFT JOIN media_user_libraries mul ON mul.media_user_id=mu.id
        LEFT JOIN libraries l ON l.id=mul.library_id AND l.server_id=mu.server_id
        WHERE mu.vodum_user_id=?
        ORDER BY LOWER(COALESCE(s.name,'')),mu.id,LOWER(COALESCE(l.name,''))
        """,
        (int(vodum_user_id),),
    ) or []
    accounts = {}
    for source in rows:
        row = dict(source)
        account = accounts.setdefault(row["id"], {
            "id": row["id"], "type": (row.get("type") or row.get("server_type") or "").lower(),
            "username": row.get("username"), "server_name": row.get("server_name"), "server_id":row.get("server_id"),
            "server_status": row.get("server_status"), "accepted_at": row.get("accepted_at"),
            "joined_at": row.get("joined_at"), "libraries": [], "invitation_status": "active",
        })
        state = {**_json_object(row.get("raw_json")), **_json_object(row.get("details_json"))}
        if account["type"] == "plex" and (state.get("is_pending") or (not row.get("accepted_at") and state.get("is_friend") is False)):
            account["invitation_status"] = "pending"
        if row.get("library_id") is not None:
            account["libraries"].append({"name": row.get("library_name"), "type": row.get("library_type")})
    return list(accounts.values())


def _masked_ip(value):
    address = parse_stream_ip(value)
    if address is None:
        return "•••"
    if address.version == 6:
        prefix = address.packed[:6].hex()
        return ":".join(prefix[index:index + 4] for index in (0, 4, 8)) + ":…"
    return ".".join(str(address).split(".")[:2] + ["×", "×"])


def _empty_portal_statistics() -> dict:
    period = {"plays": 0, "watch_ms": 0}
    return {"periods": {key: dict(period) for key in ("last_24h", "last_7d", "last_30d", "all_time")},
            "media_types": [], "servers": [], "libraries": [], "daily": [], "top_players": [], "ip_rows": [],
            "highlights": _empty_portal_highlights()}


def _empty_portal_highlights() -> dict:
    return {"top_series": [], "top_movies": [], "quality": {"direct": 0, "transcode": 0},
            "heatmap": [[0] * 24 for _ in range(7)], "first_play": None}


def load_portal_monitoring(db, vodum_user_id: int, register: bool = True) -> dict:
    """Aggregates come from the background task; the recent list stays live."""
    from core.monitoring.precomputed_views import load_portal_statistics
    stats, snapshot = load_portal_statistics(db, vodum_user_id, register=register)
    monitoring = _empty_portal_statistics() if stats is None else stats
    # Views stored before these cards show them empty until the next refresh.
    monitoring.setdefault("highlights", _empty_portal_highlights())
    monitoring["stats_pending"] = stats is None
    monitoring["stats_failed"] = bool(snapshot.get("failed"))
    monitoring["recent"] = _load_portal_recent(db, vodum_user_id)
    rows = monitoring["ip_rows"]
    # Locations are resolved by the refresh task. Views stored before that only
    # read the in-memory cache: the page never waits for the geolocation service.
    missing = [row.get("ip") for row in rows if "ip_location" not in row]
    locations = peek_ip_locations(missing) if missing else {}
    for row in rows:
        address = row.get("ip")
        if "ip_location" not in row:
            row["ip_is_local"], row["ip_location"] = locations[address]
        row["ip"] = _masked_ip(address)
    return monitoring


@isolated_read_operation
def _load_portal_recent(db, vodum_user_id: int) -> list[dict]:
    rows = [dict(row) for row in (db.query(
        """
        WITH recent AS (
          -- Pick the 20 rows from the index first: sorting whole history rows
          -- (raw provider JSON included) took about a second for heavy viewers.
          SELECT h.id FROM media_session_history h
          WHERE h.media_user_id IN (SELECT id FROM media_users WHERE vodum_user_id=?)
          ORDER BY h.started_at DESC,h.id DESC LIMIT 20
        )
        SELECT h.id AS history_id,h.poster_ref_json,h.started_at,h.stopped_at,h.media_type,h.title,h.grandparent_title,h.parent_title,
               h.client_name,h.client_product,h.device,h.watch_ms,h.duration_ms,s.name AS server_name,
               LOWER(COALESCE(s.type,'')) AS provider
        FROM recent r
        JOIN media_session_history h ON h.id=r.id
        LEFT JOIN servers s ON s.id=h.server_id
        ORDER BY h.started_at DESC,h.id DESC
        """,
        (int(vodum_user_id),),
    ) or [])]
    for row in rows:
        row["kind"] = _media_kind(row.get("media_type"), row.get("grandparent_title"))
        watch, duration = int(row.get("watch_ms") or 0), int(row.get("duration_ms") or 0)
        row["progress"] = min(100, round(watch * 100 / duration)) if duration > 0 else None
        # Only say whether a poster exists; the reference itself stays server side.
        row["has_poster"] = portal_poster_query(row.pop("poster_ref_json", None), row.get("provider")) is not None
    return rows


def portal_poster_query(raw_ref, provider) -> dict | None:
    """Artwork proxy query for a history poster (the show's for an episode, the movie's otherwise)."""
    ref = _json_object(raw_ref)
    provider = str(provider or ref.get("provider") or "").strip().lower()
    if provider == "plex" and str(ref.get("path") or "").strip():
        return {"path": str(ref["path"]).strip()}
    if provider == "jellyfin" and ref.get("item_id"):
        return {"item_id": str(ref["item_id"]), "image_type": str(ref.get("image_type") or "Primary")}
    return None


_SERIES_TYPES = {"serie", "series", "episode", "show", "season"}
_MOVIE_TYPES = {"movie", "film", "video"}
_MUSIC_TYPES = {"music", "audio", "song", "track", "tracks"}
_PHOTO_TYPES = {"photo", "photos", "image", "picture", "pictures"}


def _media_kind(media_type, series_title=None) -> str:
    """Media type chart classification, but a track (whose artist is in grandparent_title) stays music."""
    value = str(media_type or "").strip().lower()
    if value in _MUSIC_TYPES:
        return "music"
    if value in _PHOTO_TYPES:
        return "photo"
    if str(series_title or "").strip() or value in _SERIES_TYPES:
        return "serie"
    if value in _MOVIE_TYPES:
        return "movie"
    return "other"


def _portal_timezone(db):
    from zoneinfo import ZoneInfo
    try:
        row = db.query_one("SELECT timezone FROM settings WHERE id=1")
        return ZoneInfo((dict(row).get("timezone") if row else None) or "UTC")
    except Exception:
        return ZoneInfo("UTC")


def _portal_highlights(db, vodum_user_id: int) -> dict:
    """Top titles, playback quality and viewing hours of the last 30 days (one row per play)."""
    from datetime import timezone
    highlights = _empty_portal_highlights()
    rows = db.query(
        """
        SELECT MIN(h.started_at) AS started_at,
               MAX(LOWER(TRIM(COALESCE(h.media_type,'')))) AS media_type,
               MAX(TRIM(COALESCE(h.grandparent_title,''))) AS series_title,
               MAX(TRIM(COALESCE(h.title,''))) AS title,
               MAX(MIN(COALESCE(h.watch_ms,0),CASE WHEN COALESCE(h.duration_ms,0)>0 THEN h.duration_ms ELSE COALESCE(h.watch_ms,0) END)) AS watch_ms,
               MAX(COALESCE(h.was_transcode,0)) AS transcode
        FROM media_session_history h JOIN media_users mu ON mu.id=h.media_user_id
        WHERE mu.vodum_user_id=? AND h.stopped_at>=datetime('now','-30 days')
        GROUP BY h.server_id,h.media_user_id,COALESCE(NULLIF(TRIM(h.media_key),''),'no_media'),
                 strftime('%Y-%m-%d %H:%M',h.started_at)
        """,
        (int(vodum_user_id),),
    ) or []
    local_tz = _portal_timezone(db)
    titles = {"serie": {}, "movie": {}}
    for source in rows:
        row = dict(source)
        watch_ms = max(0, int(row.get("watch_ms") or 0))
        highlights["quality"]["transcode" if int(row.get("transcode") or 0) else "direct"] += 1
        try:
            started = datetime.strptime(str(row.get("started_at") or "")[:19], "%Y-%m-%d %H:%M:%S")
            local = started.replace(tzinfo=timezone.utc).astimezone(local_tz)
            highlights["heatmap"][local.weekday()][local.hour] += 1
        except ValueError:
            pass
        kind = _media_kind(row.get("media_type"), row.get("series_title"))
        title = row.get("series_title") if kind == "serie" else row.get("title")
        if kind not in titles or not title:
            continue
        item = titles[kind].setdefault(title.lower(), {"title": title, "plays": 0, "watch_ms": 0})
        item["plays"] += 1
        item["watch_ms"] += watch_ms
    for kind, key in (("serie", "top_series"), ("movie", "top_movies")):
        ranked = sorted(titles[kind].values(), key=lambda item: (-item["plays"], -item["watch_ms"], item["title"].lower()))
        highlights[key] = ranked[:5]
    first = db.query_one(
        """SELECT MIN(h.started_at) AS first_play FROM media_session_history h
           WHERE h.media_user_id IN (SELECT id FROM media_users WHERE vodum_user_id=?)""",
        (int(vodum_user_id),),
    )
    highlights["first_play"] = (dict(first).get("first_play") if first else None) or None
    return highlights


def _locate_ip_rows(rows, previous=None) -> None:
    """Store an approximate location per IP in the prepared view.

    A label already stored by the previous refresh is kept, so the geolocation
    service is only asked for new addresses (at most one batch per refresh).
    """
    previous = previous or {}
    lookup = []
    for row in rows:
        address = parse_stream_ip(row.get("ip"))
        if address is None or not is_public_ip(address):
            row["ip_is_local"], row["ip_location"] = address is not None, ""
        elif previous.get(row.get("ip")):
            row["ip_is_local"], row["ip_location"] = False, previous[row.get("ip")]
        else:
            lookup.append(row)
    if lookup:
        locations = load_ip_locations([row.get("ip") for row in lookup])
        for row in lookup:
            row["ip_is_local"], row["ip_location"] = locations[row.get("ip")]


def compute_portal_statistics(db, vodum_user_id: int, previous_locations: dict | None = None) -> dict:
    """Portal activity aggregates; run only by refresh_monitoring_statistics."""
    periods = {}
    for key, modifier in (("last_24h", "-24 hours"), ("last_7d", "-7 days"), ("last_30d", "-30 days")):
        row = db.query_one(
            """
            WITH base AS (
              SELECT (CAST(h.server_id AS TEXT)||'|'||CAST(h.media_user_id AS TEXT)||'|'||
                       COALESCE(NULLIF(TRIM(h.media_key),''),'no_media')||'|'||strftime('%Y-%m-%d %H:%M',h.started_at)) AS play_key,
                     MIN(COALESCE(h.watch_ms,0),CASE WHEN COALESCE(h.duration_ms,0)>0 THEN h.duration_ms ELSE COALESCE(h.watch_ms,0) END) AS watch_ms
              FROM media_session_history h JOIN media_users mu ON mu.id=h.media_user_id
              WHERE mu.vodum_user_id=? AND h.stopped_at>=datetime('now',?)
            ), plays AS (SELECT play_key,MAX(watch_ms) AS watch_ms FROM base GROUP BY play_key)
            SELECT COUNT(*) AS plays,COALESCE(SUM(watch_ms),0) AS watch_ms FROM plays
            """,
            (int(vodum_user_id), modifier),
        )
        row = dict(row) if row else {}
        periods[key] = {"plays": int(row.get("plays") or 0), "watch_ms": int(row.get("watch_ms") or 0)}
    # Same count over the period just before, for the trend of each card.
    for key, start, end in (("last_24h", "-48 hours", "-24 hours"), ("last_7d", "-14 days", "-7 days"),
                            ("last_30d", "-60 days", "-30 days")):
        row = db.query_one(
            """
            WITH base AS (
              SELECT (CAST(h.server_id AS TEXT)||'|'||CAST(h.media_user_id AS TEXT)||'|'||
                       COALESCE(NULLIF(TRIM(h.media_key),''),'no_media')||'|'||strftime('%Y-%m-%d %H:%M',h.started_at)) AS play_key
              FROM media_session_history h JOIN media_users mu ON mu.id=h.media_user_id
              WHERE mu.vodum_user_id=? AND h.stopped_at>=datetime('now',?) AND h.stopped_at<datetime('now',?)
            )
            SELECT COUNT(DISTINCT play_key) AS plays FROM base
            """,
            (int(vodum_user_id), start, end),
        )
        periods[key]["previous_plays"] = int((dict(row) if row else {}).get("plays") or 0)
    row = db.query_one(
        """WITH base AS (
             SELECT (CAST(h.server_id AS TEXT)||'|'||CAST(h.media_user_id AS TEXT)||'|'||COALESCE(NULLIF(TRIM(h.media_key),''),'no_media')||'|'||strftime('%Y-%m-%d %H:%M',h.started_at)) AS play_key,
                    MIN(COALESCE(h.watch_ms,0),CASE WHEN COALESCE(h.duration_ms,0)>0 THEN h.duration_ms ELSE COALESCE(h.watch_ms,0) END) AS watch_ms
             FROM media_session_history h JOIN media_users mu ON mu.id=h.media_user_id WHERE mu.vodum_user_id=?
           ), plays AS (SELECT play_key,MAX(watch_ms) AS watch_ms FROM base GROUP BY play_key)
           SELECT COUNT(*) AS plays,COALESCE(SUM(watch_ms),0) AS watch_ms FROM plays""",
        (int(vodum_user_id),),
    )
    row = dict(row) if row else {}
    periods["all_time"] = {"plays": int(row.get("plays") or 0), "watch_ms": int(row.get("watch_ms") or 0)}
    media_types = db.query(
        """
        WITH base AS (
          SELECT (CAST(h.server_id AS TEXT)||'|'||CAST(h.media_user_id AS TEXT)||'|'||COALESCE(NULLIF(TRIM(h.media_key),''),'no_media')||'|'||strftime('%Y-%m-%d %H:%M',h.started_at)) AS play_key,
                 CASE WHEN TRIM(COALESCE(h.grandparent_title,''))<>'' OR LOWER(TRIM(COALESCE(h.media_type,''))) IN ('serie','series','episode','show','season') THEN 'serie'
                      WHEN LOWER(TRIM(COALESCE(h.media_type,''))) IN ('movie','film','video') THEN 'movie'
                      WHEN LOWER(TRIM(COALESCE(h.media_type,''))) IN ('music','audio','song','track','tracks') THEN 'music'
                      WHEN LOWER(TRIM(COALESCE(h.media_type,''))) IN ('photo','photos','image','picture','pictures') THEN 'photo' ELSE 'other' END AS label,
                 CASE WHEN TRIM(COALESCE(h.grandparent_title,''))<>'' OR LOWER(TRIM(COALESCE(h.media_type,''))) IN ('serie','series','episode','show','season') THEN 400
                      WHEN LOWER(TRIM(COALESCE(h.media_type,''))) IN ('movie','film','video') THEN 300
                      WHEN LOWER(TRIM(COALESCE(h.media_type,''))) IN ('music','audio','song','track','tracks') THEN 200
                      WHEN LOWER(TRIM(COALESCE(h.media_type,''))) IN ('photo','photos','image','picture','pictures') THEN 100 ELSE 0 END AS kind_rank,
                 MIN(COALESCE(h.watch_ms,0),CASE WHEN COALESCE(h.duration_ms,0)>0 THEN h.duration_ms ELSE COALESCE(h.watch_ms,0) END) AS watch_ms
          FROM media_session_history h JOIN media_users mu ON mu.id=h.media_user_id
          WHERE mu.vodum_user_id=? AND h.stopped_at>=datetime('now','-30 days')
        ), plays AS (
          SELECT play_key,CASE MAX(kind_rank) WHEN 400 THEN 'serie' WHEN 300 THEN 'movie' WHEN 200 THEN 'music' WHEN 100 THEN 'photo' ELSE 'other' END AS label,MAX(watch_ms) AS watch_ms
          FROM base GROUP BY play_key
        )
        SELECT label,COUNT(*) AS plays,COALESCE(SUM(watch_ms),0) AS watch_ms FROM plays GROUP BY label
        ORDER BY plays DESC
        """,
        (int(vodum_user_id),),
    ) or []
    servers = db.query(
        """
        WITH base AS (
          SELECT h.server_id,(CAST(h.server_id AS TEXT)||'|'||CAST(h.media_user_id AS TEXT)||'|'||COALESCE(NULLIF(TRIM(h.media_key),''),'no_media')||'|'||strftime('%Y-%m-%d %H:%M',h.started_at)) AS play_key,
                 MIN(COALESCE(h.watch_ms,0),CASE WHEN COALESCE(h.duration_ms,0)>0 THEN h.duration_ms ELSE COALESCE(h.watch_ms,0) END) AS watch_ms
          FROM media_session_history h JOIN media_users mu ON mu.id=h.media_user_id
          WHERE mu.vodum_user_id=? AND h.stopped_at>=datetime('now','-30 days')
        ), plays AS (SELECT server_id,play_key,MAX(watch_ms) AS watch_ms FROM base GROUP BY server_id,play_key)
        SELECT COALESCE(NULLIF(s.name,''),'—') AS label,LOWER(COALESCE(s.type,'')) AS provider,COUNT(*) AS plays,COALESCE(SUM(p.watch_ms),0) AS watch_ms
        FROM plays p LEFT JOIN servers s ON s.id=p.server_id
        GROUP BY p.server_id,s.name,s.type
        ORDER BY plays DESC
        """,
        (int(vodum_user_id),),
    ) or []
    # Same plays and period as the server card, so both cards add up the same.
    libraries = db.query(
        """
        WITH base AS (
          SELECT h.server_id,NULLIF(TRIM(CAST(h.library_section_id AS TEXT)),'') AS section_id,
                 (CAST(h.server_id AS TEXT)||'|'||CAST(h.media_user_id AS TEXT)||'|'||COALESCE(NULLIF(TRIM(h.media_key),''),'no_media')||'|'||strftime('%Y-%m-%d %H:%M',h.started_at)) AS play_key
          FROM media_session_history h JOIN media_users mu ON mu.id=h.media_user_id
          WHERE mu.vodum_user_id=? AND h.stopped_at>=datetime('now','-30 days')
        ), plays AS (SELECT server_id,play_key,MAX(section_id) AS section_id FROM base GROUP BY server_id,play_key)
        SELECT NULLIF(l.name,'') AS label,LOWER(COALESCE(l.type,'')) AS media_type,
               COALESCE(NULLIF(s.name,''),'—') AS server_name,COUNT(*) AS plays
        FROM plays p
        LEFT JOIN libraries l ON l.server_id=p.server_id AND CAST(l.section_id AS TEXT)=p.section_id
        LEFT JOIN servers s ON s.id=p.server_id
        GROUP BY p.server_id,p.section_id,l.name,l.type,s.name
        ORDER BY plays DESC LIMIT 12
        """,
        (int(vodum_user_id),),
    ) or []
    daily = db.query(
        """
        WITH base AS (
          SELECT DATE(h.stopped_at) AS day,(CAST(h.server_id AS TEXT)||'|'||CAST(h.media_user_id AS TEXT)||'|'||COALESCE(NULLIF(TRIM(h.media_key),''),'no_media')||'|'||strftime('%Y-%m-%d %H:%M',h.started_at)) AS play_key,
                 MIN(COALESCE(h.watch_ms,0),CASE WHEN COALESCE(h.duration_ms,0)>0 THEN h.duration_ms ELSE COALESCE(h.watch_ms,0) END) AS watch_ms
          FROM media_session_history h JOIN media_users mu ON mu.id=h.media_user_id
          WHERE mu.vodum_user_id=? AND h.stopped_at>=datetime('now','-30 days')
        ), plays AS (SELECT day,play_key,MAX(watch_ms) AS watch_ms FROM base GROUP BY day,play_key)
        SELECT day,COUNT(*) AS plays,COALESCE(SUM(watch_ms),0) AS watch_ms FROM plays GROUP BY day ORDER BY day
        """,
        (int(vodum_user_id),),
    ) or []
    top_players = db.query(
        """
        WITH base AS (
          SELECT COALESCE(NULLIF(h.client_name,''),NULLIF(h.client_product,''),NULLIF(h.device,''),'Unknown') AS label,
                 (CAST(h.server_id AS TEXT)||'|'||CAST(h.media_user_id AS TEXT)||'|'||COALESCE(NULLIF(TRIM(h.media_key),''),'no_media')||'|'||strftime('%Y-%m-%d %H:%M',h.started_at)) AS play_key
          FROM media_session_history h JOIN media_users mu ON mu.id=h.media_user_id WHERE mu.vodum_user_id=?
        ), plays AS (SELECT play_key,MAX(label) AS label FROM base GROUP BY play_key)
        SELECT label,COUNT(*) AS plays FROM plays GROUP BY label ORDER BY plays DESC LIMIT 12
        """,
        (int(vodum_user_id),),
    ) or []
    ip_rows = db.query(
        """
        SELECT h.ip,MAX(h.stopped_at) AS last_seen,MIN(h.started_at) AS first_seen,
               COUNT(*) AS plays,COALESCE(SUM(MIN(COALESCE(h.watch_ms,0),
                 CASE WHEN COALESCE(h.duration_ms,0)>0 THEN h.duration_ms ELSE COALESCE(h.watch_ms,0) END)),0) AS watch_ms,
               MAX(COALESCE(NULLIF(h.client_name,''),NULLIF(h.client_product,''),NULLIF(h.device,''),'—')) AS player
        FROM media_session_history h
        JOIN media_users mu ON mu.id=h.media_user_id
        WHERE mu.vodum_user_id=? AND COALESCE(NULLIF(TRIM(h.ip),''),'')<>''
        GROUP BY h.ip ORDER BY last_seen DESC LIMIT 30
        """,
        (int(vodum_user_id),),
    ) or []

    def normalized(rows):
        return [dict(row) for row in rows]

    media_types = normalized(media_types)
    servers = normalized(servers)
    libraries = normalized(libraries)
    daily = normalized(daily)
    top_players = normalized(top_players)
    ip_rows = normalized(ip_rows)
    _locate_ip_rows(ip_rows, previous_locations)

    max_daily = max((int(row.get("plays") or 0) for row in daily), default=0)
    max_server = max((int(row.get("plays") or 0) for row in servers), default=0)
    media_total = sum(int(row.get("plays") or 0) for row in media_types)
    for row in media_types:
        row["percent"] = round((int(row.get("plays") or 0) * 100 / media_total), 1) if media_total else 0
    for row in daily:
        row["percent"] = round((int(row.get("plays") or 0) * 100 / max_daily), 1) if max_daily else 0
    for row in servers:
        row["percent"] = round((int(row.get("plays") or 0) * 100 / max_server), 1) if max_server else 0
    return {
        "periods": periods,
        "media_types": media_types,
        "servers": servers,
        "libraries": libraries,
        "daily": daily,
        "top_players": top_players,
        "ip_rows": ip_rows,
        "highlights": _portal_highlights(db, vodum_user_id),
    }


def load_portal_support(db, vodum_user_id: int) -> dict | None:
    row = db.query_one(
        """
        SELECT vu.status AS user_status,pa.status AS portal_status,
               (SELECT contact_email FROM settings WHERE id=1) AS support_email,
               (SELECT portal_show_support_email FROM settings WHERE id=1) AS show_support_email,
               (SELECT portal_support_content FROM settings WHERE id=1) AS support_content,
               (SELECT portal_quick_messages_enabled FROM settings WHERE id=1) AS quick_messages_enabled,
               COUNT(DISTINCT mu.server_id) AS linked_servers
        FROM vodum_users vu
        JOIN portal_accounts pa ON pa.vodum_user_id=vu.id
        LEFT JOIN media_users mu ON mu.vodum_user_id=vu.id
        WHERE vu.id=?
        GROUP BY vu.id,vu.status,pa.status
        """,
        (int(vodum_user_id),),
    )
    return dict(row) if row else None


_IDENTITY_PROVIDERS = ("plex", "jellyfin")


def load_portal_account_menu(db, vodum_user_id: int, include_identities: bool = True) -> dict:
    """Header profile bubble: who is signed in and the usernames to type in Plex/Jellyfin.

    Accounts sharing a provider and a username are shown once with all their servers
    (a Plex account is the same everywhere); a second account gets its own line.
    """
    user = db.query_one(
        "SELECT firstname,lastname,username,email,status FROM vodum_users WHERE id=?",
        (int(vodum_user_id),),
    )
    user = dict(user) if user else {}
    first = str(user.get("firstname") or "").strip()
    last = str(user.get("lastname") or "").strip()
    username = str(user.get("username") or "").strip()
    full_name = " ".join(part for part in (first, last) if part) or username
    if first and last:
        initials = first[0] + last[0]
    else:
        initials = (first or last or username or "?")[:2]
    # Same choice as the admin user list: the Plex avatar first, then the oldest one.
    avatar = db.query_one(
        "SELECT mu.id FROM media_users mu JOIN servers s ON s.id=mu.server_id "
        "WHERE mu.vodum_user_id=? AND TRIM(COALESCE(mu.avatar,''))<>'' "
        "ORDER BY CASE WHEN LOWER(TRIM(COALESCE(s.type,'')))='plex' THEN 0 ELSE 1 END,mu.id LIMIT 1",
        (int(vodum_user_id),),
    )
    identities = []
    if include_identities:
        rows = db.query(
            "SELECT mu.type,mu.username,s.name AS server_name FROM media_users mu "
            "JOIN servers s ON s.id=mu.server_id WHERE mu.vodum_user_id=? "
            "ORDER BY LOWER(COALESCE(s.name,'')),mu.id",
            (int(vodum_user_id),),
        ) or []
        groups = {}
        for source in rows:
            row = dict(source)
            provider = str(row.get("type") or "").strip().lower()
            login = str(row.get("username") or "").strip()
            if provider not in _IDENTITY_PROVIDERS or not login:
                continue
            item = groups.setdefault((provider, login.casefold()), {
                "provider": provider, "username": login, "servers": [],
            })
            server = row.get("server_name")
            if server and server not in item["servers"]:
                item["servers"].append(server)
        identities = sorted(groups.values(), key=lambda item: _IDENTITY_PROVIDERS.index(item["provider"]))
    return {
        "first_name": first or username,
        "full_name": full_name,
        "initials": initials.upper(),
        "email": user.get("email"),
        "status": str(user.get("status") or "").strip().lower() or None,
        "identities": identities,
        "avatar_account_id": dict(avatar).get("id") if avatar else None,
    }
