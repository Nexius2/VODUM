"""Replace the temporary username of VODUM-invited users by their real media username."""
import logging
import re

log = logging.getLogger(__name__)

_LEGACY_GUEST = re.compile(r"guest_[0-9a-f]{16}")


def _email_username_base(email):
    # Same rule as portal invitations (core.portal_user_invitations.invitation_username).
    local = str(email or "").split("@", 1)[0].lower()
    return re.sub(r"[^a-z0-9._-]+", "", local).strip("._-")[:32] or "user"


def is_temporary_username(username, email):
    name = str(username or "").strip().lower()
    if not name:
        return False
    if _LEGACY_GUEST.fullmatch(name):
        return True
    if not str(email or "").strip():
        return False
    base = _email_username_base(email)
    raw_local = str(email).split("@", 1)[0].strip().lower()
    return name == raw_local or re.fullmatch(re.escape(base) + r"(_\d+)?", name) is not None


def _provider_username(db, user, provider):
    rows = db.query(
        "SELECT DISTINCT trim(mu.username) AS username FROM media_users mu "
        "WHERE mu.vodum_user_id=? AND lower(mu.type)=? AND trim(coalesce(mu.username,''))<>'' "
        "AND trim(mu.username)<>trim(coalesce(mu.external_user_id,'')) AND instr(mu.username,'@')=0",
        (int(user["id"]), provider),
    ) or []
    names = {str(row["username"]) for row in rows}
    # Several different accounts: leave the choice to the admin.
    return next(iter(names)) if len(names) == 1 else None


def adopt_provider_usernames(db, provider):
    """Only users created by VODUM (activation) keep a generated name until their account is known."""
    provider = str(provider or "").lower()
    users = db.query(
        "SELECT vu.id, vu.username, vu.email FROM vodum_users vu "
        "WHERE EXISTS (SELECT 1 FROM user_activations ua WHERE ua.vodum_user_id=vu.id) "
        "AND EXISTS (SELECT 1 FROM media_users mu WHERE mu.vodum_user_id=vu.id AND lower(mu.type)=?)",
        (provider,),
    ) or []
    changed = 0
    for user in users:
        user = dict(user)
        if not is_temporary_username(user.get("username"), user.get("email")):
            continue
        if provider == "jellyfin" and db.query_one(
                "SELECT 1 FROM media_users WHERE vodum_user_id=? AND lower(type)='plex' LIMIT 1", (user["id"],)):
            continue  # The Plex username wins when both exist.
        name = _provider_username(db, user, provider)
        if not name or name.lower() == str(user["username"]).strip().lower():
            continue
        if db.query_one("SELECT 1 FROM vodum_users WHERE lower(trim(username))=? AND id<>? LIMIT 1",
                        (name.lower(), int(user["id"]))):
            continue
        db.execute("UPDATE vodum_users SET username=? WHERE id=? AND username=?",
                   (name, int(user["id"]), user["username"]))
        log.info("[USERNAME] vodum_user_id=%s temporary username replaced by %s username %s",
                 user["id"], provider, name)
        changed += 1
    return changed
