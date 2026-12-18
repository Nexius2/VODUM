import time
from typing import Dict, List, Optional, Tuple

from core.policy_transition_grace import should_defer_stream_violation
from logging_utils import get_logger, is_debug_mode_enabled
from core.stream_policy_i18n import translate_policy
from core.error_reporting import log_handled_failure
from core.stream_policy_utils import (
    loads_json as _loads_json,
    is_strict_expired_subscription_policy as _is_strict_expired_subscription_policy,
    jellyfin_session_id_from_target as _jellyfin_session_id_from_target,
    actor_key as _actor_key,  # noqa: F401 - compatibility facade
    session_started_ts as _session_started_ts,  # noqa: F401 - compatibility facade
    pick_kill_target as _pick_kill_target,
    is_global_policy as _is_global_policy,
    normalize_user_key as _normalize_user_key,
    user_counting_key as _user_counting_key,
    is_local_ip as _is_local_ip,
    normalize_ip as _normalize_ip,
    is_ip_literal as _is_ip_literal,  # noqa: F401 - compatibility facade
    best_account_username as _best_account_username,  # noqa: F401 - compatibility facade
    same_actor_reference as _same_actor_reference,  # noqa: F401 - compatibility facade
)
from core.stream_enforcer_boost import refresh_boost_state, maybe_boost_after_expired_kill
from core.stream_enforcement_snapshot import build_enforcement_snapshot as _build_enforcement_snapshot
from core.stream_media_metadata import parse_media_height as _parse_media_height
from core.stream_enforcer_repository import (
    load_user_stream_overrides,
    load_enabled_policies,
    load_live_sessions,
    load_server,
)
from core.stream_enforcement_store import (
    log_enforcement,
    upsert_state,
    already_warned_recently,
    already_killed_recently,
)
from core.stream_notification_delivery import (
    media_title_from_session as _media_title_from_session,  # noqa: F401 - compatibility facade
    policy_display_name as _policy_display_name,  # noqa: F401 - compatibility facade
    queue_stream_blocked_notification,
)
from core.stream_notification_context import build_notification_policy_context
from core.stream_household_dedupe import (
    RECENT_SESSION_CACHE as _RECENT_SESSION_CACHE,  # noqa: F401 - compatibility facade
    deduplicate_household_sessions as _deduplicate_household_sessions,
)
from core.stream_provider_actions import (
    kill_session as _kill_session,
    warn_session as _warn_session,
)
from core.stream_policy_scope import has_vip_override, policy_applies as _policy_applies
from core.stream_policy_resolution import sessions_for_policy
from core.stream_violation_recheck import select_rechecked_violation
from core.stream_device_switch import find_device_switch, remember_device_switch
from core.stream_session_diagnostics import log_sessions as _debug_log_sessions
from core.stream_enforcer_config import (
    LIVE_WINDOW_SECONDS, LIVE_STABLE_SECONDS, RECHECK_DELAY_SECONDS,
    JELLYFIN_KILL_MESSAGE_SPAM_COUNT,  # noqa: F401 - compatibility facade
    JELLYFIN_KILL_MESSAGE_SPAM_SLEEP,  # noqa: F401 - compatibility facade
    JELLYFIN_KILL_MESSAGE_TIMEOUT_MS, JELLYFIN_PRE_KILL_DURATION_SECONDS,
    JELLYFIN_PRE_KILL_INTERVAL_SECONDS,
    HOUSEHOLD_MEMORY_SECONDS,  # noqa: F401 - compatibility facade
    HOUSEHOLD_MEDIA_GRACE_SECONDS,
)
from core.stream_session_identity import (
    extract_machine_identifier as _extract_machine_identifier,  # noqa: F401 - compatibility facade
    household_match_score as _household_match_score,  # noqa: F401 - compatibility facade
    is_probable_same_household as _is_probable_same_household,  # noqa: F401 - compatibility facade
)


logger = get_logger("stream_enforcer")

# DBManager injected by tasks_engine (do not instantiate DBManager in task modules)
_db = None
_USER_STREAM_OVERRIDES: Dict[int, int] = {}
_ENABLED_POLICIES: List[dict] = []

def _policy_t(key: str, **kwargs) -> str:
    return translate_policy(_db, key, **kwargs)

def _localize_violation_warning(violation: dict, vodum_user_id: Optional[int]) -> None:
    """Show bundled default stop messages in the user's language."""
    try:
        from core.communication_i18n import resolve_communication_language
        from core.default_data_i18n import localize_default_warning

        user = None
        if vodum_user_id is not None:
            user = _db.query_one(
                """
                SELECT preferred_language FROM media_users
                WHERE vodum_user_id = ? AND TRIM(COALESCE(preferred_language, '')) <> ''
                ORDER BY id LIMIT 1
                """,
                (int(vodum_user_id),),
            )
        settings = _db.query_one("SELECT communication_language FROM settings WHERE id = 1")
        language = resolve_communication_language(dict(settings) if settings else None, dict(user) if user else None)
        title, text = localize_default_warning(violation.get("warn_title"), violation.get("warn_text"), language)
        if title is not None:
            violation["warn_title"] = title
        if text is not None:
            violation["warn_text"] = text
    except Exception:
        log_handled_failure("stream_enforcer.localize_warning")


def _set_db(db):
    global _db
    _db = db



# Compatibility aliases: caches remain externally accessible while their
# implementation now lives outside the task module.
from core.stream_sync_dedupe import (
    STREAM_SYNC_GRACE_CACHE as _STREAM_SYNC_GRACE_CACHE,  # noqa: F401 - compatibility facade
    deduplicate_user_stream_sessions as _deduplicate_user_stream_sessions,
    plex_restart_overlap_count,
    collapse_same_playback_duplicates,
)
from core.stream_ip_transition_grace import (
    IP_GRACE_CACHE as _IP_GRACE_CACHE,  # noqa: F401 - compatibility facade
    should_grace_coherent_ip_switch as _should_grace_coherent_ip_switch,
)
from core.stream_same_device_ip_grace import should_grace_same_device_ips
from core.stream_ip_excess_confirmation import should_wait_ip_excess_confirmation
from core import stream_recidivism as _recidivism

# -------------------------
# Utils
# -------------------------

def _load_user_stream_overrides() -> Dict[int, int]:
    return load_user_stream_overrides(_db)

def _is_vip_override(vodum_user_id: Optional[int]) -> bool:
    return has_vip_override(vodum_user_id, _USER_STREAM_OVERRIDES)



# -------------------------
# Policy evaluation
# -------------------------

def _load_enabled_policies() -> List[dict]:
    return load_enabled_policies(_db)


def _load_live_sessions(stable_seconds: Optional[int] = None) -> List[dict]:
    if stable_seconds is None:
        stable_seconds = LIVE_STABLE_SECONDS
    return load_live_sessions(_db, LIVE_WINDOW_SECONDS, stable_seconds)


def _already_killed_recently(
    policy_id: int, server_id: int, vodum_user_id: Optional[int],
    external_user_id: str, minutes: int = 5,
) -> bool:
    return already_killed_recently(
        _db, policy_id, server_id, vodum_user_id, external_user_id, minutes
    )


def _evaluate_policy(policy: dict, sessions: List[dict]) -> List[dict]:
    rule_type = policy.get("rule_type")
    rule = _loads_json(policy.get("rule_value_json"))

    selector = rule.get("selector", "kill_newest")
    warn_title = rule.get("warn_title", "Stream limit")
    warn_text = rule.get(
        "warn_text",
        "You have reached your streaming limit. The most recent stream will be stopped if it continues."
    )

    violations: List[dict] = []

    # --------------------------------------------------
    # Fast pre-checks to avoid useless policy scans
    # --------------------------------------------------

    scope_type = policy.get("scope_type")
    scope_id = policy.get("scope_id")
    server_id = policy.get("server_id")
    provider = (policy.get("provider") or "").strip().lower()

    # Skip provider instantly
    if provider:
        has_provider_match = any(
            (s.get("provider") or "").strip().lower() == provider
            for s in sessions
        )

        if not has_provider_match:
            return violations

    # Skip server instantly
    if server_id:
        has_server_match = any(
            int(s.get("server_id", 0)) == int(server_id)
            for s in sessions
        )

        if not has_server_match:
            return violations

    # Skip user instantly
    if scope_type == "user" and scope_id:
        has_user_match = any(
            int(s.get("vodum_user_id") or 0) == int(scope_id)
            for s in sessions
        )

        if not has_user_match:
            return violations

    # Real scoped filtering only if needed
    scoped = [s for s in sessions if _policy_applies(policy, s)]

    # Nothing in scope
    if not scoped:
        return violations

    # Visibilité : combien de sessions sont réellement dans le scope de cette policy
    try:
        # Only log policies that actually match sessions
        if scoped:
            if is_debug_mode_enabled():
                logger.debug(
                    "[stream_enforcer] policy_scope_check "
                    f"id={policy.get('id')} "
                    f"rule={policy.get('rule_type')} "
                    f"scoped_sessions={len(scoped)}"
                )
    except Exception:
        pass


    # Helper: regrouper par serveur (évite de kill avec le mauvais token)
    def by_server(items: List[dict]) -> Dict[int, List[dict]]:
        out: Dict[int, List[dict]] = {}
        for x in items:
            out.setdefault(int(x["server_id"]), []).append(x)
        return out

    if rule_type == "max_streams_per_user":
        max_streams = int(rule.get("max", 1))

        # Group by user:
        # - If policy is explicitly global => count across all servers
        # - If policy forces a server context (server_id set OR scope_type='server') => count per server
        # - Otherwise (scope=user without server_id) => count across all servers (user-wide limit)
        per_server_counting = bool(policy.get("server_id")) or (policy.get("scope_type") == "server")

        by_key: Dict[Tuple[Optional[int], str, Optional[int]], List[dict]] = {}

        if _is_global_policy(policy) or not per_server_counting:
            # ✅ COMPTE SUR TOUS LES SERVEURS
            for s in scoped:
                vodum_user_id, ext = _user_counting_key(s)
                by_key.setdefault((vodum_user_id, ext, None), []).append(s)
        else:
            # ✅ COMPTE PAR SERVEUR
            for s in scoped:
                sid = int(s["server_id"])
                vodum_user_id, ext = _user_counting_key(s)
                by_key.setdefault((vodum_user_id, ext, sid), []).append(s)

        for user_key, user_sessions in by_key.items():
            # Per-user override (vodum_users.max_streams_override) supersedes policy max.
            vodum_user_id = user_key[0]
            eff_max = max_streams
            if vodum_user_id is not None:
                try:
                    eff_max = int(_USER_STREAM_OVERRIDES.get(int(vodum_user_id), eff_max))
                except Exception:
                    pass

            counted_sessions = collapse_same_playback_duplicates(_deduplicate_household_sessions(user_sessions))
            if len(counted_sessions) <= eff_max or (
                eff_max > 0 and len(counted_sessions) - plex_restart_overlap_count(counted_sessions) <= eff_max
            ):
                continue
            remaining = list(counted_sessions)
            kill_targets = []
            while len(remaining) > eff_max:
                excess = _pick_kill_target(remaining, selector)
                kill_targets.append(excess)
                remaining.remove(excess)

            # ✅ On choisit la session à tuer globalement (tous serveurs confondus)
            target = _pick_kill_target(counted_sessions, selector)
            if not target:
                continue

            # ✅ Violation mono-session + server_id DU TARGET (kill garanti sur le bon serveur)
            server_id = int(target["server_id"])
            provider = target["provider"]
            reason = f"max_streams_per_user: {len(counted_sessions)} > {eff_max}"

            target_user = _normalize_user_key(target)

            violations.append({
                "policy": policy,
                "kind": "ip_streams",
                "server_id": server_id,
                "provider": provider,
                "target_user": target_user,
                "sessions": counted_sessions,
                "kill_targets": kill_targets,
                "reason": reason,
                "selector": selector,
                "warn_title": warn_title,
                "warn_text": warn_text,
            })





    elif rule_type == "max_ips_per_user":
        max_ips = int(rule.get("max", 1))
        ignore_unknown = bool(rule.get("ignore_unknown", True))
        allow_local_ip = bool(rule.get("allow_local_ip", False))

        # Group by user across ALL servers if global policy
        by_user: Dict[Tuple[Optional[int], str], List[dict]] = {}

        for s in scoped:
            ukey = _user_counting_key(s)
            by_user.setdefault(ukey, []).append(s)

        for user_key, user_sessions in by_user.items():
            vodum_user_id = user_key[0]
            if _is_vip_override(vodum_user_id):
                # VIP: override must supersede stream limitation policies
                continue

            deduped_sessions = _deduplicate_household_sessions(user_sessions)

            if len(deduped_sessions) > 1:
                _debug_log_sessions(
                    str(user_key),
                    deduped_sessions,
                    "before_ip_count",
                )

            ips = set()
            counted_ip_sessions = []

            for s in deduped_sessions:
                ip = _normalize_ip(s.get("ip")) or "unknown"

                if ip == "unknown" and ignore_unknown:
                    continue

                if allow_local_ip and _is_local_ip(ip):
                    continue

                ips.add(ip)
                counted_ip_sessions.append((ip, s))

            # Same user + same client + same device ID on several IPs: wait a
            # few minutes before enforcing, so a quick media or network change
            # can end one stream on its own. Still enforced after the grace.
            same_device_grace = should_grace_same_device_ips(
                policy, user_key, counted_ip_sessions, len(ips), max_ips
            )
            # Any IP excess must still be there on a later read: a stream
            # briefly reporting another address of the same connection is
            # not a second place. The limit is the policy's own max.
            waiting_confirmation = should_wait_ip_excess_confirmation(
                policy, user_key, ips, max_ips
            )
            if same_device_grace or waiting_confirmation:
                continue

            if len(ips) <= max_ips:
                continue

            # An IP-limit violation must be resolved at IP level. Killing only
            # one stream is insufficient when the excess IP owns several
            # sessions: another stream on that IP immediately keeps 2 > 1 true.
            candidates = deduped_sessions
            if allow_local_ip:
                candidates = [s for s in deduped_sessions if not _is_local_ip(_normalize_ip(s.get('ip')))]

                if not candidates:
                    candidates = deduped_sessions

            sessions_by_ip: Dict[str, List[dict]] = {}
            for session in candidates:
                ip = _normalize_ip(session.get("ip")) or "unknown"
                if ip == "unknown" and ignore_unknown:
                    continue
                sessions_by_ip.setdefault(ip, []).append(session)

            excess_ip_count = max(0, len(sessions_by_ip) - max_ips)

            def ip_rank(item):
                ip_sessions = item[1]
                target = _pick_kill_target(ip_sessions, selector)
                return _session_started_ts(target or {})

            # Keep the oldest-established IP(s); remove the newest excess IPs.
            # kill_oldest explicitly reverses that choice.
            reverse = selector != "kill_oldest"
            ranked_ips = sorted(sessions_by_ip.items(), key=ip_rank, reverse=reverse)
            excess_ips = {ip for ip, _ in ranked_ips[:excess_ip_count]}
            # Counting is household-deduplicated, but enforcement must include
            # every currently live stream on an excess IP. Otherwise a second
            # stream on the same TV/IP survives and immediately recreates the
            # violation.
            kill_targets = [
                session for session in user_sessions
                if (_normalize_ip(session.get("ip")) or "unknown") in excess_ips
                and not (
                    allow_local_ip
                    and _is_local_ip(_normalize_ip(session.get("ip")))
                )
            ]

            target = _pick_kill_target(kill_targets, selector)
            if not target:
                continue

            server_id = int(target["server_id"])
            provider = target["provider"]
            reason = f"max_ips_per_user: {len(ips)} > {max_ips}"

            violations.append({
                "policy": policy,
                "kind": "user_ips",
                "server_id": server_id,
                "provider": provider,
                "target_user": _normalize_user_key(target),
                "sessions": deduped_sessions,
                "kill_targets": kill_targets,
                "excess_ips": sorted(excess_ips),
                "reason": reason,
                "selector": selector,
                "warn_title": warn_title,
                "warn_text": warn_text,
            })





    elif rule_type == "max_streams_per_ip":
        max_streams = int(rule.get("max", 2))
        ignore_unknown = bool(rule.get("ignore_unknown", True))
        per_server = bool(rule.get("per_server", True))
        allow_local_ip = bool(rule.get("allow_local_ip", False))

        by_key: Dict[str, List[dict]] = {}

        for s in scoped:
            # VIP users should not be limited by per-IP stream policies
            if _is_vip_override(s.get("vodum_user_id")):
                continue

            ip = (s.get("ip") or "").strip() or "unknown"

            if ip == "unknown" and ignore_unknown:
                continue

            if allow_local_ip and _is_local_ip(ip):
                continue

            key = f"{s['server_id']}|{ip}" if per_server else ip
            by_key.setdefault(key, []).append(s)

        for key, ip_sessions in by_key.items():
            counted_ip_sessions = collapse_same_playback_duplicates(_deduplicate_household_sessions(ip_sessions))

            if len(counted_ip_sessions) <= max_streams or (
                max_streams > 0 and len(counted_ip_sessions) - plex_restart_overlap_count(counted_ip_sessions) <= max_streams
            ):
                continue

            remaining = list(counted_ip_sessions)
            kill_targets = []
            while len(remaining) > max_streams:
                excess = _pick_kill_target(remaining, selector)
                kill_targets.append(excess)
                remaining.remove(excess)

            ip_value = key.split("|", 1)[1] if ("|" in key) else key
            reason = f"max_streams_per_ip({ip_value}): {len(counted_ip_sessions)} > {max_streams}"

            # IMPORTANT: choisir la cible ICI pour garantir server_id/provider cohérents
            target = _pick_kill_target(counted_ip_sessions, selector)
            if not target:
                continue

            server_id = int(target["server_id"])
            provider = target["provider"]



            violations.append({
                "policy": policy,
                "kind": "ip_streams",
                "server_id": server_id,
                "provider": provider,
                "target_user": _normalize_user_key(target),
                "sessions": counted_ip_sessions,
                "kill_targets": kill_targets,
                "reason": reason,
                "selector": selector,
                "warn_title": warn_title,
                "warn_text": warn_text,
            })






    elif rule_type == "max_transcodes_global":
        # En pratique ton UI dit "max_transcodes_server"
        # => on applique PAR SERVEUR pour éviter kill cross-server
        max_trans = int(rule.get("max", 1))

        trans = [s for s in scoped if int(s.get("is_transcode") or 0) == 1]
        grouped = by_server(trans)

        for server_id, trans_sessions in grouped.items():
            if len(trans_sessions) > max_trans:
                provider = trans_sessions[0]["provider"]
                reason = f"max_transcodes_server: {len(trans_sessions)} > {max_trans}"
                violations.append({
                    "policy": policy,
                    "kind": "server_transcodes",
                    "server_id": int(server_id),
                    "provider": provider,
                    "target_user": (None, "server"),
                    "sessions": trans_sessions,
                    "reason": reason,
                    "selector": selector,
                    "warn_title": warn_title,
                    "warn_text": warn_text,
                })

    elif rule_type == "ban_4k_transcode":
        viol = []
        for s in scoped:
            if int(s.get("is_transcode") or 0) != 1:
                continue
            h = _parse_media_height(s.get("provider"), s.get("raw_json"))
            if h and h >= 2160:
                viol.append(s)

        grouped = by_server(viol)
        for server_id, ss in grouped.items():
            provider = ss[0]["provider"]
            reason = "ban_4k_transcode: 4K transcode detected"
            violations.append({
                "policy": policy,
                "kind": "4k_transcode",
                "server_id": int(server_id),
                "provider": provider,
                "target_user": (None, "4k"),
                "sessions": ss,
                "reason": reason,
                "selector": selector,
                "warn_title": warn_title,
                "warn_text": warn_text,
            })

    elif rule_type == "max_bitrate_kbps":
        max_kbps = int(rule.get("max_kbps", 0))
        viol = []
        for s in scoped:
            try:
                b = int(s.get("bitrate") or 0)
            except Exception:
                b = 0
            if max_kbps > 0 and b > max_kbps:
                viol.append(s)

        grouped = by_server(viol)
        for server_id, ss in grouped.items():
            provider = ss[0]["provider"]
            reason = f"max_bitrate_kbps: {len(ss)} session(s) above {max_kbps} kbps"
            violations.append({
                "policy": policy,
                "kind": "bitrate",
                "server_id": int(server_id),
                "provider": provider,
                "target_user": (None, "bitrate"),
                "sessions": ss,
                "reason": reason,
                "selector": selector,
                "warn_title": warn_title,
                "warn_text": warn_text,
            })

    elif rule_type == "device_allowlist":
        # ✅ FIX: compat avec l’ancien format + ton format actuel
        allowed_list = rule.get("allowed")
        if isinstance(allowed_list, list):
            allowed = [str(x).strip().lower() for x in allowed_list if str(x).strip()]
        else:
            # fallback si ancienne policy stockée en string
            allowed_raw = rule.get("allowed_devices") or rule.get("allowed") or ""
            allowed = [x.strip().lower() for x in str(allowed_raw).split(",") if x.strip()]

        if not allowed:
            return []

        viol = []
        for s in scoped:
            dev = (s.get("device") or s.get("client_product") or "").strip().lower()
            if dev and dev not in allowed:
                viol.append(s)

        grouped = by_server(viol)
        for server_id, ss in grouped.items():
            provider = ss[0]["provider"]
            reason = "device_allowlist: device not allowed"
            violations.append({
                "policy": policy,
                "kind": "device",
                "server_id": int(server_id),
                "provider": provider,
                "target_user": (None, "device"),
                "sessions": ss,
                "reason": reason,
                "selector": selector,
                "warn_title": warn_title,
                "warn_text": warn_text,
            })

    return violations



# -------------------------
# Enforcement state + actions
# -------------------------

def _attempt_kill(server_row, session_key, reason):
    try:
        return _kill_session(server_row, session_key, reason=reason)
    except Exception as exc:
        # Persist provider exceptions through the normal kill_failed path.
        logger.error('Stream termination raised | server=%s session=%s error_type=%s',
                     server_row.get('id'), session_key, type(exc).__name__)
        return False


def _log_enforcement(policy_id: int, server_id: int, provider: str, session_key: str,
                     vodum_user_id: Optional[int], external_user_id: str,
                     action: str, reason: str,
                     account_username: Optional[str] = None,
                     ips_json: Optional[str] = None,
                     details_json: Optional[str] = None):
    if action in ('kill', 'kill_failed'):
        from core.stream_kill_diagnostics import merge
        details_json = merge(details_json, server_id, session_key)
    log_enforcement(
        _db, policy_id, server_id, provider, session_key, vodum_user_id,
        external_user_id, action, reason, account_username, ips_json, details_json,
    )


def _upsert_state(policy_id: int, server_id: int,
                  vodum_user_id: Optional[int], external_user_id: str,
                  warned: bool = False, killed: bool = False, reason: str = ""):
    upsert_state(
        _db, policy_id, server_id, vodum_user_id, external_user_id,
        warned=warned, killed=killed, reason=reason,
    )


def _already_warned_recently(policy_id: int, server_id: int,
                             vodum_user_id: Optional[int], external_user_id: str,
                             minutes: int = 5) -> bool:
    return already_warned_recently(
        _db, policy_id, server_id, vodum_user_id, external_user_id, minutes,
    )


def _notification_policy_context(policy: dict, target: dict, related_sessions: list[dict] | None) -> dict:
    return build_notification_policy_context(policy, target, related_sessions, _policy_t)




def _queue_stream_blocked_notification(
    *,
    task_id: int,
    policy: dict,
    server_row: dict,
    target: dict,
    reason: str,
    kill_reason_for_client: str,
    related_sessions: list[dict] | None = None,
) -> None:
    queue_stream_blocked_notification(
        _db,
        task_id=task_id,
        policy=policy,
        server_row=server_row,
        target=target,
        reason=reason,
        kill_reason_for_client=kill_reason_for_client,
        policy_context_builder=lambda: _notification_policy_context(policy, target, related_sessions),
    )




def _load_server(server_id: int) -> Optional[dict]:
    return load_server(_db, server_id)


def _recheck_violation(
    policy: dict, violation: dict, delay_seconds: float = RECHECK_DELAY_SECONDS
) -> Optional[dict]:
    if delay_seconds > 0:
        time.sleep(delay_seconds)

    sessions = _load_live_sessions()
    effective_sessions = sessions_for_policy(policy, _ENABLED_POLICIES, sessions)
    v2 = _evaluate_policy(policy, effective_sessions)

    return select_rechecked_violation(violation, v2)


def _notify_jellyfin_stop(task_id, server_row, target, session_key, violation) -> None:
    """Best effort: a refused message must never cancel the stop."""
    message_key = _jellyfin_session_id_from_target(target, session_key)
    try:
        _warn_session(
            server_row,
            message_key,
            violation.get("warn_title") or "Stream limit",
            violation.get("warn_text") or violation.get("reason") or "Limit reached.",
            timeout_ms=JELLYFIN_KILL_MESSAGE_TIMEOUT_MS,
        )
    except Exception as exc:
        logger.warning(
            "[TASK %s] stream_enforcer: jellyfin stop message failed session=%s error_type=%s",
            task_id, message_key, type(exc).__name__,
        )


def _kill_violation_targets(
    task_id: int,
    policy: dict,
    violation: dict,
    targets: List[dict],
    user_vodum_id: Optional[int],
    user_ext: str,
) -> None:
    """Terminate all excess sessions without a warning delay.

    Returns the sessions that were verifiably stopped.
    """
    stopped: List[dict] = []
    policy_id = int(policy["id"])
    reason = violation.get("reason") or "policy violation"
    kill_reason_for_client = violation.get("warn_text") or reason
    related_sessions = violation.get("sessions") or targets
    live_sessions = _load_live_sessions()
    strict_expired = _is_strict_expired_subscription_policy(policy)

    for target in targets:
        user_vodum_id, user_ext = _normalize_user_key(target)
        server_id = int(target["server_id"])
        provider_type = target["provider"]
        server_row = _load_server(server_id)
        session_key = str(target["session_key"])

        if not server_row:
            logger.warning(
                "[TASK %s] stream_enforcer: server %s missing for batch kill session=%s",
                task_id, server_id, session_key,
            )
            continue

        account_username, ips_json, details_json = _build_enforcement_snapshot(
            target=target,
            violation_sessions=related_sessions,
            live_sessions=live_sessions,
            policy=policy,
            reason=reason,
        )

        try:
            # Jellyfin ignores the stop reason: show the rule message once,
            # without delaying the immediate stop.
            notify_jellyfin = provider_type == "jellyfin" and not strict_expired
            if notify_jellyfin:
                _notify_jellyfin_stop(task_id, server_row, target, session_key, violation)

            ok = _attempt_kill(server_row, session_key, reason=kill_reason_for_client)

            if ok and notify_jellyfin:
                _notify_jellyfin_stop(task_id, server_row, target, session_key, violation)

            if ok:
                stopped.append(target)
                _queue_stream_blocked_notification(
                    task_id=task_id,
                    policy=policy,
                    server_row=server_row,
                    target=target,
                    reason=reason,
                    kill_reason_for_client=kill_reason_for_client,
                    related_sessions=related_sessions,
                )

            _log_enforcement(
                policy_id, server_id, provider_type, session_key,
                user_vodum_id, user_ext,
                "kill" if ok else "kill_failed", reason,
                account_username=account_username,
                ips_json=ips_json,
                details_json=details_json,
            )
            _upsert_state(
                policy_id, server_id, user_vodum_id, user_ext,
                warned=False, killed=ok, reason=reason,
            )

            logger.warning(
                "[TASK %s] [KILL_IP_BATCH] policy=%s server=%s provider=%s "
                "session=%s ip=%s ok=%s reason=%s",
                task_id, policy_id, server_id, provider_type,
                session_key, target.get("ip"), ok, reason,
            )
        except Exception as exc:
            logger.error(
                "[TASK %s] stream_enforcer: batch kill failed server=%s session=%s: %s",
                task_id, server_id, session_key, exc,
                exc_info=True,
            )

    return stopped

def _stop_previous_device(task_id: int, policy: dict, violation: dict) -> bool:
    """Device switch (same media, new device): stop the previous device.

    No "stream blocked" message, no enforcement record, so it never counts as
    a stop for repeated stops or usage risk. Returns True when the previous
    stream was stopped; otherwise the normal enforcement applies.
    """
    try:
        switch = find_device_switch(policy, violation)
    except Exception:
        log_handled_failure("stream_enforcer.device_switch")
        return False
    if not switch:
        return False
    previous, new = switch
    remember_device_switch(policy, new)
    server_row = _load_server(int(previous["server_id"]))
    if not server_row:
        return False
    session_key = str(previous["session_key"])
    ok = _attempt_kill(
        server_row, session_key,
        reason=violation.get("warn_text") or violation.get("reason") or "Stream limit",
    )
    logger.warning(
        "[TASK %s] [DEVICE_SWITCH] %s policy=%s user=%s server=%s media=%s "
        "previous_session=%s previous_device=%s previous_ip=%s "
        "new_session=%s new_device=%s new_ip=%s",
        task_id, "previous_device_stopped" if ok else "stop_failed_enforcing_normally",
        policy.get("id"), new.get("media_username") or new.get("vodum_user_id") or new.get("external_user_id"),
        previous.get("server_id"), previous.get("media_key"),
        session_key, previous.get("device") or previous.get("client_product"), previous.get("ip"),
        new.get("session_key"), new.get("device") or new.get("client_product"), new.get("ip"),
    )
    return ok


# -------------------------
# Repeated stops (Usage risk settings, all disabled by default)
# -------------------------

def _session_identity(session: dict) -> Tuple[int, str]:
    return int(session.get("server_id") or 0), str(session.get("session_key") or "")


def _usage_block_violation(block: dict, session: dict) -> dict:
    title = _policy_t("usage_block_client_title")
    text = _policy_t("usage_block_client_message")
    return {
        "reason": f"blocked_{block.get('block_type')}: until {block.get('expires_at')} UTC",
        "sessions": [session],
        "warn_title": title,
        "warn_text": text,
    }


def _enforce_usage_blocks(task_id: int, policies: List[dict], sessions: List[dict]) -> set:
    """Stop live sessions matching an active block. Returns their identities."""
    if not sessions:
        return set()
    blocks = _recidivism.load_active_blocks(_db)
    if not blocks:
        return set()
    cfg = _recidivism.load_settings(_db)
    mode = cfg.get("usage_risk_temp_block_mode")
    enabled_types = set()
    if mode in ("device", "both"):
        enabled_types.add("device")
    if mode in ("ip", "both"):
        enabled_types.add("ip")
    if cfg.get("usage_risk_account_block_enabled"):
        enabled_types.add("account")
    # A block only applies while its option and its policy are still enabled.
    policies_by_id = {int(p["id"]): p for p in policies if p.get("rule_type") in _recidivism.LIMIT_RULES}
    blocks = [
        b for b in blocks
        if b.get("block_type") in enabled_types and int(b.get("policy_id") or 0) in policies_by_id
    ]
    stopped_keys = set()
    for block, session in _recidivism.blocked_sessions(blocks, sessions):
        if _is_vip_override(session.get("vodum_user_id")):
            continue
        policy = policies_by_id[int(block["policy_id"])]
        violation = _usage_block_violation(block, session)
        stopped = _kill_violation_targets(
            task_id, policy, violation, [session], *_normalize_user_key(session),
        )
        logger.warning(
            "[TASK %s] [USAGE_BLOCK] %s block=%s type=%s user=%s server=%s session=%s ip=%s device=%s until=%s UTC",
            task_id, "stopped" if stopped else "stop_failed", block.get("id"), block.get("block_type"),
            block.get("account_username") or block.get("vodum_user_id") or block.get("external_user_id"),
            session.get("server_id"), session.get("session_key"), session.get("ip"),
            session.get("device") or session.get("client_product"), block.get("expires_at"),
        )
        stopped_keys.add(_session_identity(session))
    return stopped_keys


def _apply_recidivism_response(task_id: int, policy: dict, violation: dict, stopped: List[dict]) -> None:
    """Escalate after repeated stops: stop all streams, block device/IP, block account."""
    try:
        if not stopped or policy.get("rule_type") not in _recidivism.LIMIT_RULES:
            return
        if _is_strict_expired_subscription_policy(policy):
            return
        cfg = _recidivism.load_settings(_db)
        if not _recidivism.any_sanction_enabled(cfg):
            return

        policy_id = int(policy["id"])
        vodum_user_id, external_user_id = _normalize_user_key(stopped[0])
        server_id = int(stopped[0].get("server_id") or 0)
        account_username = stopped[0].get("media_username") or stopped[0].get("username") or ""
        user_label = account_username or vodum_user_id or external_user_id
        trigger_id = _recidivism.last_stop_id(_db, policy_id, vodum_user_id, external_user_id, server_id)
        stopped_ids = {_session_identity(s) for s in stopped}
        sanctions: List[dict] = []

        if _recidivism.recidivism_enabled(cfg):
            window = int(cfg["usage_risk_recidivism_window_minutes"])
            count = _recidivism.count_policy_stops(
                _db, policy_id, vodum_user_id, external_user_id, server_id, window,
            )
            if count >= int(cfg["usage_risk_recidivism_stops"]):
                kept = [
                    s for s in _load_live_sessions()
                    if _recidivism.session_matches_user(s, vodum_user_id, external_user_id, server_id)
                    and _session_identity(s) not in stopped_ids
                ]
                if cfg.get("usage_risk_recidivism_stop_all") and kept:
                    stop_all = dict(
                        violation,
                        reason=f"recidivism_stop_all: {count} stops in {window} min",
                        sessions=kept,
                    )
                    extra = _kill_violation_targets(
                        task_id, policy, stop_all, kept, vodum_user_id, external_user_id,
                    )
                    sanctions.append({"type": "stop_all", "stops": count, "window_minutes": window,
                                      "stopped_streams": len(extra)})
                    logger.warning(
                        "[TASK %s] [RECIDIVISM] stop_all policy=%s user=%s stops=%s window=%smin stopped=%s/%s",
                        task_id, policy_id, user_label, count, window, len(extra), len(kept),
                    )
                    extra_ids = {_session_identity(s) for s in extra}
                    kept = [s for s in kept if _session_identity(s) not in extra_ids]

                minutes = int(cfg["usage_risk_temp_block_minutes"])
                for block_type, value in _recidivism.plan_temp_blocks(
                    cfg["usage_risk_temp_block_mode"], stopped, kept,
                ):
                    created = _recidivism.create_block(
                        _db, block_type=block_type, block_value=value,
                        vodum_user_id=vodum_user_id, external_user_id=external_user_id,
                        server_id=server_id, account_username=account_username,
                        policy_id=policy_id,
                        reason=f"{count} stops in {window} min",
                        stop_count=count, minutes=minutes,
                    )
                    if created:
                        sanctions.append({"type": f"block_{block_type}", "value": value,
                                          "minutes": minutes, "stops": count})
                        logger.warning(
                            "[TASK %s] [RECIDIVISM] block_%s policy=%s user=%s value=%s duration=%smin stops=%s window=%smin",
                            task_id, block_type, policy_id, user_label, value, minutes, count, window,
                        )

        if cfg.get("usage_risk_account_block_enabled"):
            hours_window = int(cfg["usage_risk_account_block_window_hours"])
            total = _recidivism.count_account_stops(
                _db, vodum_user_id, external_user_id, server_id, hours_window,
            )
            if total >= int(cfg["usage_risk_account_block_stops"]):
                hours = int(cfg["usage_risk_account_block_hours"])
                created = _recidivism.create_block(
                    _db, block_type="account", block_value="",
                    vodum_user_id=vodum_user_id, external_user_id=external_user_id,
                    server_id=server_id, account_username=account_username,
                    policy_id=policy_id,
                    reason=f"{total} stops in {hours_window} h",
                    stop_count=total, minutes=hours * 60,
                )
                if created:
                    sanctions.append({"type": "block_account", "hours": hours, "stops": total,
                                      "window_hours": hours_window})
                    logger.warning(
                        "[TASK %s] [RECIDIVISM] block_account policy=%s user=%s duration=%sh stops=%s window=%sh",
                        task_id, policy_id, user_label, hours, total, hours_window,
                    )

        if trigger_id and sanctions:
            _recidivism.annotate_stop(_db, trigger_id, sanctions)
    except Exception:
        log_handled_failure("stream_enforcer.recidivism_response")


# -------------------------
# Task entrypoint
# -------------------------

def run(task_id: int, db):
    """
    ✅ MUST match tasks_engine signature: run(task_id, db)
    ✅ DO NOT instantiate DBManager here
    """
    _set_db(db)
    refresh_boost_state(_db, task_id)

    if is_debug_mode_enabled():
        logger.debug(f"[TASK {task_id}] stream_enforcer: start")

    policies = _load_enabled_policies()
    global _ENABLED_POLICIES
    _ENABLED_POLICIES = policies
    global _USER_STREAM_OVERRIDES
    _USER_STREAM_OVERRIDES = _load_user_stream_overrides()
    if is_debug_mode_enabled():
        logger.debug(f"[TASK {task_id}] stream_enforcer: loaded_policies={len(policies)}")
    if not policies:
        if is_debug_mode_enabled():
            logger.debug(f"[TASK {task_id}] stream_enforcer: no enabled policies")
        return

    live_sessions = _load_live_sessions()
    fresh_live_sessions = _load_live_sessions(stable_seconds=0)

    if is_debug_mode_enabled():
        logger.debug(f"[TASK {task_id}] stream_enforcer: live_sessions={len(live_sessions)}")
    if not live_sessions and not fresh_live_sessions:
        if is_debug_mode_enabled():
            logger.debug(f"[TASK {task_id}] stream_enforcer: no live sessions")
        return

    debug_sessions = fresh_live_sessions if fresh_live_sessions else live_sessions

    null_map = sum(1 for s in debug_sessions if s.get("vodum_user_id") is None)
    if null_map:
        logger.warning(
            f"[TASK {task_id}] stream_enforcer: sessions_with_vodum_user_id_NULL={null_map}/{len(debug_sessions)} "
            "(=> scope=user policies may never match if your users are not mapped)"
        )


    # Temporary device/IP blocks and account blocks (Usage risk settings).
    # Disabled by default: without an active block this is a single query.
    blocked_keys = _enforce_usage_blocks(task_id, policies, fresh_live_sessions or live_sessions)
    if blocked_keys:
        live_sessions = [s for s in live_sessions if _session_identity(s) not in blocked_keys]
        fresh_live_sessions = [s for s in fresh_live_sessions if _session_identity(s) not in blocked_keys]

    violations: List[dict] = []
    for p in policies:
        if _is_strict_expired_subscription_policy(p):
            policy_sessions = sessions_for_policy(p, policies, fresh_live_sessions)
        else:
            policy_sessions = sessions_for_policy(p, policies, live_sessions)
        violations.extend(_evaluate_policy(p, policy_sessions))

    if not violations:
        if is_debug_mode_enabled():
            logger.debug(f"[TASK {task_id}] stream_enforcer: no violations")
        return

    for v in violations:
        policy = v["policy"]
        policy_id = int(policy["id"])
        server_id = int(v["server_id"])
        provider_type = v["provider"]

        user_vodum_id, user_ext = v["target_user"]
        user_ext = str(user_ext or "")
        _localize_violation_warning(v, user_vodum_id)

        server_row = _load_server(server_id)
        if not server_row:
            logger.warning(f"[TASK {task_id}] stream_enforcer: server {server_id} missing")
            continue

        sessions = v["sessions"]
        selector = v.get("selector") or "kill_newest"
        kill_targets = v.get("kill_targets") or []
        target = _pick_kill_target(kill_targets or sessions, selector)
        if not target:
            continue

        session_key = str(target["session_key"])
        jf_message_key = session_key
        if provider_type == "jellyfin":
            jf_message_key = _jellyfin_session_id_from_target(target, session_key)

        reason = v.get("reason") or "policy violation"

        warn_account_username, warn_ips_json, warn_details_json = _build_enforcement_snapshot(
            target=target,
            violation_sessions=sessions,
            live_sessions=live_sessions,
            policy=policy,
            reason=reason,
        )

        # Message utilisateur (celui que tu veux voir côté client)
        warn_title = v.get("warn_title", "Stream limit")
        warn_text  = v.get("warn_text", "Limit reached.")

        # Pour Plex, le "reason" est affiché au moment du terminate
        # => on veut un texte user-friendly (warn_text), pas un reason technique.
        kill_reason_for_client = warn_text or reason

        # Policy système "abonnement expiré" :
        # on coupe immédiatement, sans warning, sans délai de recheck.
        if _is_strict_expired_subscription_policy(policy):
            if len(kill_targets) > 1:
                _kill_violation_targets(task_id, policy, v, kill_targets, user_vodum_id, user_ext)
                maybe_boost_after_expired_kill(_db, task_id, policy_id, user_vodum_id)
                continue
            try:
                kill_live_sessions = _load_live_sessions(stable_seconds=0)

                kill_account_username, kill_ips_json, kill_details_json = _build_enforcement_snapshot(
                    target=target,
                    violation_sessions=sessions,
                    live_sessions=kill_live_sessions,
                    policy=policy,
                    reason=reason,
                )

                ok = _attempt_kill(server_row, session_key, reason=kill_reason_for_client)

                if ok:
                    _queue_stream_blocked_notification(
                        task_id=task_id,
                        policy=policy,
                        server_row=server_row,
                        target=target,
                        reason=reason,
                        kill_reason_for_client=kill_reason_for_client,
                        related_sessions=sessions,
                    )

                _log_enforcement(
                    policy_id, server_id, provider_type, session_key,
                    user_vodum_id, user_ext,
                    "kill" if ok else "kill_failed", reason,
                    account_username=kill_account_username,
                    ips_json=kill_ips_json,
                    details_json=kill_details_json,
                )

                _upsert_state(
                    policy_id, server_id,
                    user_vodum_id, user_ext,
                    warned=False,
                    killed=ok,
                    reason=reason,
                )

                logger.warning(
                    f"[TASK {task_id}] [KILL_IMMEDIATE] policy={policy_id} server={server_id} provider={provider_type} "
                    f"session={session_key} ok={ok} reason={reason} "
                    f"target_vodum_user_id={user_vodum_id} target_external_user_id={user_ext} "
                    f"ip={target.get('ip')} device={target.get('device') or target.get('client_product')} "
                    f"is_transcode={target.get('is_transcode')} bitrate={target.get('bitrate')}"
                )

                maybe_boost_after_expired_kill(
                    _db,
                    task_id,
                    policy_id,
                    user_vodum_id,
                )

            except Exception as e:
                logger.error(
                    f"[TASK {task_id}] stream_enforcer: immediate kill failed "
                    f"server={server_id} session={session_key}: {e}",
                    exc_info=True
                )

            continue

        if policy.get("rule_type") in {
            "max_streams_per_user", "max_streams_per_ip", "max_ips_per_user"
        }:
            # Re-evaluate current collected state without sleeping. A stream
            # which disappeared since evaluation must not be stopped again.
            current = _recheck_violation(policy, v, delay_seconds=0)
            if current and _stop_previous_device(task_id, policy, current):
                continue
            if current:
                stopped = _kill_violation_targets(
                    task_id, policy, current,
                    current.get("kill_targets") or current["sessions"],
                    *current["target_user"],
                )
                _apply_recidivism_response(task_id, policy, current, stopped)
            continue

        # A Plex player may automatically recreate a session after terminate.
        # Do not grant another full warning delay to a just-stopped actor.
        recently_killed = _already_killed_recently(
            policy_id, server_id, user_vodum_id, user_ext, minutes=5
        )

        # 1) WARN (une fois) + recheck 30s
        if not _already_warned_recently(policy_id, server_id, user_vodum_id, user_ext, minutes=5):
            warned_ok = False
            if provider_type == "jellyfin":
                warned_ok = _warn_session(
                    server_row,
                    jf_message_key,
                    v.get("warn_title", "Stream limit"),
                    v.get("warn_text", "Limit reached.")
                )

            _log_enforcement(
                policy_id, server_id, provider_type, session_key,
                user_vodum_id, user_ext,
                "warn", reason,
                account_username=warn_account_username,
                ips_json=warn_ips_json,
                details_json=warn_details_json,
            )
            _upsert_state(policy_id, server_id, user_vodum_id, user_ext, warned=True, killed=False, reason=reason)

            logger.warning(
                f"[TASK {task_id}] [WARN] policy={policy_id} server={server_id} provider={provider_type} "
                f"session={session_key} reason={reason} warned_ok={warned_ok} "
                f"target_vodum_user_id={user_vodum_id} target_external_user_id={user_ext} "
                f"ip={target.get('ip')} device={target.get('device') or target.get('client_product')} "
                f"is_transcode={target.get('is_transcode')} bitrate={target.get('bitrate')}"
            )


        # 2) recheck 30s -> si toujours violation -> KILL
        rechecked_violation = _recheck_violation(
            policy, v, delay_seconds=0 if recently_killed else RECHECK_DELAY_SECONDS
        )
        if not rechecked_violation:
            if is_debug_mode_enabled():
                logger.debug(f"[TASK {task_id}] stream_enforcer: violation cleared after recheck (policy={policy_id} server={server_id})")
            continue

        # La session ciblée peut avoir changé pendant le délai d'avertissement.
        # Recalculer toute la cible depuis le relevé qui vient de confirmer la violation.
        v = rechecked_violation
        sessions = v["sessions"]
        selector = v.get("selector") or "kill_newest"
        kill_targets = v.get("kill_targets") or []
        target = _pick_kill_target(kill_targets or sessions, selector)
        if not target:
            continue

        if len(kill_targets) > 1:
            _kill_violation_targets(
                task_id,
                policy,
                v,
                kill_targets,
                user_vodum_id,
                user_ext,
            )
            continue

        server_id = int(v["server_id"])
        provider_type = v["provider"]
        server_row = _load_server(server_id)
        if not server_row:
            logger.warning(f"[TASK {task_id}] stream_enforcer: server {server_id} missing after recheck")
            continue

        session_key = str(target["session_key"])
        jf_message_key = session_key
        if provider_type == "jellyfin":
            jf_message_key = _jellyfin_session_id_from_target(target, session_key)

        reason = v.get("reason") or reason
        kill_reason_for_client = (v.get("warn_text") or reason)

        kill_live_sessions = _load_live_sessions()
        kill_account_username, kill_ips_json, kill_details_json = _build_enforcement_snapshot(
            target=target,
            violation_sessions=sessions,
            live_sessions=kill_live_sessions,
            policy=policy,
            reason=reason,
        )

        try:
            # Jellyfin : affichage "pénible mais lisible" avant coupure
            if provider_type == "jellyfin":
                try:
                    start = time.time()
                    while True:
                        elapsed = time.time() - start
                        if elapsed >= JELLYFIN_PRE_KILL_DURATION_SECONDS:
                            break

                        # Message visible 5s
                        _warn_session(
                            server_row,
                            jf_message_key,
                            warn_title,
                            warn_text,
                            timeout_ms=JELLYFIN_KILL_MESSAGE_TIMEOUT_MS
                        )

                        # Attendre jusqu'au prochain tick (toutes les 10s)
                        remaining = JELLYFIN_PRE_KILL_DURATION_SECONDS - elapsed
                        sleep_for = min(float(JELLYFIN_PRE_KILL_INTERVAL_SECONDS), float(remaining))
                        if sleep_for > 0:
                            time.sleep(sleep_for)
                        else:
                            break

                except Exception as e:
                    logger.warning(
                        f"[TASK {task_id}] jellyfin pre-kill message loop failed "
                        f"session={jf_message_key} server={server_id}: {e}",
                        exc_info=True
                    )




            # Kill stream (Plex affichera kill_reason_for_client ; Jellyfin ignore reason, mais on a déjà envoyé un message)
            ok = _attempt_kill(server_row, session_key, reason=kill_reason_for_client)

            if ok:
                _queue_stream_blocked_notification(
                    task_id=task_id,
                    policy=policy,
                    server_row=server_row,
                    target=target,
                    reason=reason,
                    kill_reason_for_client=kill_reason_for_client,
                    related_sessions=sessions,
                )

            _log_enforcement(
                policy_id, server_id, provider_type, session_key,
                user_vodum_id, user_ext,
                "kill" if ok else "kill_failed", reason,
                account_username=kill_account_username,
                ips_json=kill_ips_json,
                details_json=kill_details_json,
            )
            _upsert_state(policy_id, server_id, user_vodum_id, user_ext, warned=False, killed=ok, reason=reason)

            logger.warning(
                f"[TASK {task_id}] [KILL] policy={policy_id} server={server_id} provider={provider_type} "
                f"session={session_key} ok={ok} reason={reason} "
                f"target_vodum_user_id={user_vodum_id} target_external_user_id={user_ext} "
                f"ip={target.get('ip')} device={target.get('device') or target.get('client_product')} "
                f"is_transcode={target.get('is_transcode')} bitrate={target.get('bitrate')}"
            )

        except Exception as e:
            logger.error(f"[TASK {task_id}] stream_enforcer: kill failed server={server_id} session={session_key}: {e}", exc_info=True)


    if is_debug_mode_enabled():
        logger.debug(f"[TASK {task_id}] stream_enforcer: done")
