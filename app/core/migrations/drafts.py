"""Persistence helpers for migration drafts. No provider action is executed."""

from __future__ import annotations
from core.error_reporting import log_handled_failure

import json
from datetime import datetime, timezone

from core.migrations.analysis import analyze_migration
from secret_store import encrypt_secret


JELLYFIN_PASSWORD_STRATEGIES = {"generated", "admin_defined", "preserve_existing"}


def _clean_jellyfin_password_options(
    *,
    strategy: str = "generated",
    temp_password: str = "",
    auto_deliver_credentials: bool = False,
    existing_options: dict | None = None,
) -> dict:
    existing_options = existing_options or {}
    clean_strategy = str(strategy or "generated").strip().lower()
    if clean_strategy not in JELLYFIN_PASSWORD_STRATEGIES:
        clean_strategy = "generated"

    options = {
        "jellyfin_password_strategy": clean_strategy,
        "jellyfin_auto_deliver_credentials": 1 if auto_deliver_credentials else 0,
    }
    clean_password = str(temp_password or "").strip()
    if clean_strategy == "admin_defined":
        if clean_password:
            options["jellyfin_temp_password"] = encrypt_secret(clean_password)
        elif existing_options.get("jellyfin_temp_password"):
            options["jellyfin_temp_password"] = existing_options.get("jellyfin_temp_password")
        else:
            raise ValueError("A temporary Jellyfin password is required for this strategy.")
    return options


MIGRATION_INTENTS = {"copy", "move"}
_STORAGE_FORMAT = "%Y-%m-%d %H:%M:%S"
_INPUT_FORMAT = "%Y-%m-%dT%H:%M"


def migration_timezone(db):
    """VODUM's configured time zone (UTC when unknown)."""
    from zoneinfo import ZoneInfo

    try:
        row = db.query_one("SELECT timezone FROM settings WHERE id=1")
        return ZoneInfo((dict(row).get("timezone") if row else None) or "UTC")
    except Exception:
        return ZoneInfo("UTC")


def scheduled_input_to_utc(value: str, tz) -> str | None:
    """Convert a datetime-local value typed in VODUM's time zone to stored UTC."""
    text = str(value or "").strip()
    if not text:
        return None
    if "T" not in text:
        # Already a stored "YYYY-MM-DD HH:MM:SS" UTC value.
        return text[:19]
    try:
        local = datetime.strptime(text[:16], _INPUT_FORMAT)
    except ValueError:
        raise ValueError("Invalid start date.") from None
    if tz is not None:
        local = local.replace(tzinfo=tz)
        return local.astimezone(timezone.utc).strftime(_STORAGE_FORMAT)
    return local.strftime(_STORAGE_FORMAT)


def scheduled_utc_to_input(value: str, tz) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        moment = datetime.strptime(text[:19].replace("T", " "), _STORAGE_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return text[:16]
    if tz is not None:
        moment = moment.astimezone(tz)
    return moment.strftime(_INPUT_FORMAT)


def normalize_intent(intent: str) -> str:
    clean_intent = str(intent or "copy").strip().lower()
    if clean_intent == "progressive":
        # Kept for old plans and forms: it always behaved like "move".
        clean_intent = "move"
    if clean_intent not in MIGRATION_INTENTS:
        raise ValueError("Unsupported migration intent.")
    return clean_intent


def _clean_draft_values(
    analysis: dict,
    *,
    name: str,
    safety_delay_days: int,
    scheduled_at: str,
    batch_size: int,
    intent: str,
    jellyfin_password_strategy: str = "generated",
    jellyfin_temp_password: str = "",
    jellyfin_auto_deliver_credentials: bool = False,
    existing_options: dict | None = None,
    tz=None,
) -> dict:
    clean_intent = normalize_intent(intent)
    options = {"safety_delay_days": max(0, min(int(safety_delay_days), 365))}
    if str((analysis.get("destination") or {}).get("type") or "").lower() == "jellyfin":
        options.update(_clean_jellyfin_password_options(
            strategy=jellyfin_password_strategy,
            temp_password=jellyfin_temp_password,
            auto_deliver_credentials=jellyfin_auto_deliver_credentials,
            existing_options=existing_options,
        ))
    return {
        "name": str(name or "").strip() or f"{analysis['source']['name']} to {analysis['destination']['name']}",
        "intent": clean_intent,
        "options_json": json.dumps(options, sort_keys=True),
        "scheduled_at": scheduled_input_to_utc(scheduled_at, tz),
        "batch_size": max(1, min(int(batch_size), 100)),
    }


def _json_dict(raw) -> dict:
    try:
        value = json.loads(raw or "{}")
    except Exception:
        log_handled_failure("migrations.decode_draft_user_options")
        value = {}
    return value if isinstance(value, dict) else {}


def _previous_user_settings(db, campaign_id: int) -> dict[int, dict]:
    """Per-user choices made on a draft, kept when the draft is analysed again."""
    settings = {}
    for row in db.query(
        "SELECT vodum_user_id, status, options_json FROM migration_users WHERE campaign_id=?",
        (int(campaign_id),),
    ):
        options = _json_dict(row["options_json"])
        settings[int(row["vodum_user_id"])] = {
            "options": options,
            "excluded": str(row["status"] or "") == "excluded"
            and "eligibility_before_exclusion" in options,
            "auto": bool(options.get("auto_excluded")),
        }
    return settings


def _overrides_from_settings(settings: dict[int, dict]) -> dict[int, dict]:
    overrides = {}
    for user_id, item in settings.items():
        options = item.get("options") or {}
        values = {
            "email": str(options.get("email_override") or "").strip(),
            "username": str(options.get("username_override") or "").strip(),
        }
        if values["email"] or values["username"]:
            overrides[int(user_id)] = values
    return overrides


def _merge_user_overrides(base: dict[int, dict], extra: dict[int, dict] | None) -> dict[int, dict]:
    merged = {int(key): dict(value) for key, value in (base or {}).items()}
    for user_id, values in (extra or {}).items():
        current = merged.setdefault(int(user_id), {})
        for field in ("email", "username"):
            if field in values:
                current[field] = str(values.get(field) or "").strip()
    return merged


def _replace_draft_snapshot(
    db,
    campaign_id: int,
    analysis: dict,
    source_server_id: int,
    *,
    previous_settings: dict[int, dict] | None = None,
    excluded_user_ids: set[int] | None = None,
) -> None:
    previous_settings = previous_settings or {}
    excluded_user_ids = {int(value) for value in (excluded_user_ids or ())}
    for user_id, item in previous_settings.items():
        if item.get("excluded"):
            excluded_user_ids.add(int(user_id))
    db.execute("DELETE FROM migration_library_mappings WHERE campaign_id=?", (campaign_id,), commit=False)
    db.execute("DELETE FROM migration_steps WHERE migration_user_id IN (SELECT id FROM migration_users WHERE campaign_id=?)", (campaign_id,), commit=False)
    db.execute("DELETE FROM migration_users WHERE campaign_id=?", (campaign_id,), commit=False)
    for item in analysis["library_mappings"]:
        destinations = item.get("suggested_destinations") or []
        if not destinations:
            db.execute(
                """
                INSERT INTO migration_library_mappings(
                  campaign_id, source_library_id, destination_library_id, mapping_status
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    campaign_id,
                    int(item["source"]["id"]),
                    None,
                    str(item.get("status") or "unmapped"),
                ),
                commit=False,
            )
            continue
        for destination in destinations:
            db.execute(
                """
                INSERT INTO migration_library_mappings(
                  campaign_id, source_library_id, destination_library_id, mapping_status
                ) VALUES (?, ?, ?, 'mapped')
                """,
                (campaign_id, int(item["source"]["id"]), int(destination["id"])),
                commit=False,
            )

    for user in analysis["users"]:
        user_id = int(user["vodum_user_id"])
        source_access_rows = db.query(
            """
            SELECT mu.id AS media_user_id, mul.library_id
            FROM media_users mu
            JOIN media_user_libraries mul ON mul.media_user_id=mu.id
            JOIN libraries l ON l.id=mul.library_id AND l.server_id=?
            WHERE mu.server_id=? AND mu.vodum_user_id=?
            ORDER BY mu.id, mul.library_id
            """,
            (int(source_server_id), int(source_server_id), user_id),
        )
        source_access = {}
        for row in source_access_rows:
            source_access.setdefault(str(row["media_user_id"]), []).append(int(row["library_id"]))

        previous = previous_settings.get(user_id) or {}
        options = dict(previous.get("options") or {})
        options.pop("eligibility_before_exclusion", None)
        options.pop("status_before_exclusion", None)
        options.pop("auto_excluded", None)
        if previous.get("excluded") and previous.get("auto") and classification != "blocked":
            # Left out only because something was missing, and it is fixed now.
            excluded_user_ids.discard(user_id)
        for field in ("email", "username"):
            value = str(user.get(f"{field}_override") or "").strip()
            if value:
                options[f"{field}_override"] = value
            else:
                options.pop(f"{field}_override", None)

        classification = user["classification"]
        status = "excluded" if classification == "excluded" else "pending"
        eligibility = classification
        is_new_user = user_id not in previous_settings
        auto_excluded = (is_new_user or (previous.get("excluded") and previous.get("auto"))) and classification == "blocked"
        if auto_excluded:
            # A user who needs something (e-mail, name…) starts unticked, so the
            # others can go; they are ticked again once completed.
            excluded_user_ids.add(user_id)
            options["auto_excluded"] = True
        if user_id in excluded_user_ids and classification != "excluded":
            options["eligibility_before_exclusion"] = classification
            options["status_before_exclusion"] = "pending"
            status = "excluded"
            eligibility = "excluded"
        db.execute(
            """
            INSERT INTO migration_users(
              campaign_id, vodum_user_id, source_media_user_id, status,
              eligibility, blockers_json, options_json, source_snapshot_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                campaign_id,
                user_id,
                int(user["source_media_user_id"]) if user.get("source_media_user_id") else None,
                status,
                eligibility,
                json.dumps(user["reasons"], sort_keys=True),
                json.dumps(options, sort_keys=True) if options else None,
                json.dumps(
                    {
                        "username": user["username"],
                        "email": user["email"],
                        "source_library_count": user["source_library_count"],
                        "source_access": source_access,
                    },
                    sort_keys=True,
                ),
            ),
            commit=False,
        )


def _mapping_snapshot(analysis: dict) -> dict:
    return {
        str(item["source"]["id"]): [
            int(destination["id"])
            for destination in (item.get("suggested_destinations") or [])
        ]
        for item in analysis["library_mappings"]
    }


def _analysis_summary(analysis: dict) -> dict:
    return {
        "counts": analysis["counts"],
        "migration_type": analysis["migration_type"],
        "mode": analysis["mode"],
        "requires_email": analysis["requires_email"],
    }


def saved_mapping_choices(db, campaign_id: int) -> tuple[dict[int, list[int]], set[int]]:
    """Library choices stored on a draft: (mapped overrides, skipped sources)."""
    overrides: dict[int, list[int]] = {}
    skipped: set[int] = set()
    for row in db.query(
        """
        SELECT source_library_id, destination_library_id, mapping_status
        FROM migration_library_mappings
        WHERE campaign_id=?
        ORDER BY id
        """,
        (int(campaign_id),),
    ):
        source_id = int(row["source_library_id"])
        status = str(row["mapping_status"] or "")
        if status == "skipped":
            skipped.add(source_id)
        elif status == "mapped" and row["destination_library_id"]:
            destinations = overrides.setdefault(source_id, [])
            if int(row["destination_library_id"]) not in destinations:
                destinations.append(int(row["destination_library_id"]))
    return overrides, skipped


def create_migration_draft(
    db,
    *,
    name: str,
    source_server_id: int,
    destination_server_id: int,
    mapping_overrides: dict[int, list[int]],
    skipped_library_ids: set[int] | None = None,
    user_overrides: dict[int, dict] | None = None,
    excluded_user_ids: set[int] | None = None,
    safety_delay_days: int = 7,
    scheduled_at: str = "",
    batch_size: int = 10,
    intent: str = "copy",
    jellyfin_password_strategy: str = "generated",
    jellyfin_temp_password: str = "",
    jellyfin_auto_deliver_credentials: bool = False,
) -> int:
    analysis = analyze_migration(
        db,
        source_server_id,
        destination_server_id,
        mapping_overrides=mapping_overrides,
        skipped_library_ids=skipped_library_ids,
        user_overrides=user_overrides,
    )
    if analysis.get("same_plex_owner"):
        raise ValueError("These Plex servers already share their users.")
    values = _clean_draft_values(
        analysis,
        name=name,
        safety_delay_days=safety_delay_days,
        scheduled_at=scheduled_at,
        batch_size=batch_size,
        intent=intent,
        jellyfin_password_strategy=jellyfin_password_strategy,
        jellyfin_temp_password=jellyfin_temp_password,
        jellyfin_auto_deliver_credentials=jellyfin_auto_deliver_credentials,
        tz=migration_timezone(db),
    )
    cursor = db.execute(
        """
        INSERT INTO migration_campaigns(
          name, source_server_id, destination_server_id, migration_type,
          migration_mode, intent, status, options_json, library_mapping_json, analysis_json,
          scheduled_at, batch_size
        ) VALUES (?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?)
        """,
        (
            values["name"],
            int(source_server_id),
            int(destination_server_id),
            analysis["migration_type"],
            analysis["mode"],
            values["intent"],
            values["options_json"],
            json.dumps(_mapping_snapshot(analysis), sort_keys=True),
            json.dumps(_analysis_summary(analysis), sort_keys=True),
            values["scheduled_at"],
            values["batch_size"],
        ),
        commit=False,
    )
    campaign_id = int(cursor.lastrowid)

    _replace_draft_snapshot(
        db,
        campaign_id,
        analysis,
        source_server_id,
        excluded_user_ids=excluded_user_ids,
    )

    db.execute("COMMIT", commit=False)
    return campaign_id


def refresh_draft_analysis(
    db,
    campaign_id: int,
    *,
    mapping_overrides: dict[int, list[int]] | None = None,
    skipped_library_ids: set[int] | None = None,
    user_overrides: dict[int, dict] | None = None,
    listed_user_ids: set[int] | None = None,
    excluded_user_ids: set[int] | None = None,
) -> dict:
    """Analyse a draft again, keeping its saved choices.

    Users added on the source since the draft was saved are picked up, and
    blockers fixed elsewhere (an e-mail added, a server back online) go away.
    New library choices, e-mails/names and exclusions replace the saved ones
    when given; for users not listed in the form the saved exclusion stays.
    Returns the new counts.
    """
    campaign = db.query_one(
        "SELECT id,status,source_server_id,destination_server_id FROM migration_campaigns WHERE id=?",
        (int(campaign_id),),
    )
    if not campaign:
        raise ValueError("Migration campaign not found.")
    if str(campaign["status"] or "") != "draft":
        raise ValueError("Only draft migration campaigns can be edited.")
    previous_settings = _previous_user_settings(db, int(campaign_id))
    if listed_user_ids is not None:
        listed = {int(value) for value in listed_user_ids}
        chosen = {int(value) for value in (excluded_user_ids or ())}
        for user_id in listed:
            item = previous_settings.setdefault(user_id, {"options": {}, "excluded": False})
            item["excluded"] = user_id in chosen
            item["auto"] = False
    saved_overrides, saved_skipped = saved_mapping_choices(db, int(campaign_id))
    analysis = analyze_migration(
        db,
        int(campaign["source_server_id"]),
        int(campaign["destination_server_id"]),
        mapping_overrides=saved_overrides if mapping_overrides is None else mapping_overrides,
        skipped_library_ids=saved_skipped if skipped_library_ids is None else skipped_library_ids,
        user_overrides=_merge_user_overrides(_overrides_from_settings(previous_settings), user_overrides),
    )
    db.execute(
        """
        UPDATE migration_campaigns
        SET library_mapping_json=?, analysis_json=?, updated_at=CURRENT_TIMESTAMP
        WHERE id=? AND status='draft'
        """,
        (
            json.dumps(_mapping_snapshot(analysis), sort_keys=True),
            json.dumps(_analysis_summary(analysis), sort_keys=True),
            int(campaign_id),
        ),
        commit=False,
    )
    _replace_draft_snapshot(
        db,
        int(campaign_id),
        analysis,
        int(campaign["source_server_id"]),
        previous_settings=previous_settings,
    )
    db.execute("COMMIT", commit=False)
    return analysis["counts"]


def save_draft_settings(
    db,
    campaign_id: int,
    *,
    name: str,
    intent: str,
    safety_delay_days: int,
    scheduled_at: str,
    batch_size: int,
    jellyfin_password_strategy: str = "generated",
    jellyfin_temp_password: str = "",
    jellyfin_auto_deliver_credentials: bool = False,
) -> None:
    """Save the campaign options of a draft (step 3), without touching its users."""
    campaign = db.query_one(
        """
        SELECT mc.id, mc.status, mc.options_json, source.name AS source_name,
               destination.name AS destination_name, destination.type AS destination_type
        FROM migration_campaigns mc
        JOIN servers source ON source.id = mc.source_server_id
        JOIN servers destination ON destination.id = mc.destination_server_id
        WHERE mc.id=?
        """,
        (int(campaign_id),),
    )
    if not campaign:
        raise ValueError("Migration campaign not found.")
    if str(campaign["status"] or "") != "draft":
        raise ValueError("Only draft migration campaigns can be edited.")
    existing_options = _json_dict(campaign["options_json"])
    values = _clean_draft_values(
        {
            "source": {"name": campaign["source_name"]},
            "destination": {"name": campaign["destination_name"], "type": campaign["destination_type"]},
        },
        name=name,
        safety_delay_days=safety_delay_days,
        scheduled_at=scheduled_at,
        batch_size=batch_size,
        intent=intent,
        jellyfin_password_strategy=jellyfin_password_strategy,
        jellyfin_temp_password=jellyfin_temp_password,
        jellyfin_auto_deliver_credentials=jellyfin_auto_deliver_credentials,
        existing_options=existing_options,
        tz=migration_timezone(db),
    )
    db.execute(
        """
        UPDATE migration_campaigns
        SET name=?, intent=?, options_json=?, scheduled_at=?, batch_size=?, updated_at=CURRENT_TIMESTAMP
        WHERE id=? AND status='draft'
        """,
        (
            values["name"],
            values["intent"],
            values["options_json"],
            values["scheduled_at"],
            values["batch_size"],
            int(campaign_id),
        ),
    )


def delete_migration_draft(db, campaign_id: int) -> None:
    campaign = db.query_one("SELECT status FROM migration_campaigns WHERE id=?", (int(campaign_id),))
    if not campaign:
        raise ValueError("Migration campaign not found.")
    if str(campaign["status"] or "") != "draft":
        raise ValueError("Only draft migration campaigns can be deleted.")
    db.execute("DELETE FROM migration_steps WHERE migration_user_id IN (SELECT id FROM migration_users WHERE campaign_id=?)", (int(campaign_id),), commit=False)
    db.execute("DELETE FROM migration_users WHERE campaign_id=?", (int(campaign_id),), commit=False)
    db.execute("DELETE FROM migration_library_mappings WHERE campaign_id=?", (int(campaign_id),), commit=False)
    db.execute("DELETE FROM migration_campaigns WHERE id=? AND status='draft'", (int(campaign_id),), commit=False)
    db.execute("COMMIT", commit=False)
