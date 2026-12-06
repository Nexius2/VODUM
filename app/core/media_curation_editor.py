"""Media editor and deletion of the curation tool, on Plex and Jellyfin.

The editor reads the fields of one media from its server, and writes back only the
fields the administrator changed; each one is locked so that a refresh keeps it.
A deletion removes the media and its files on the server: one media at a time.
"""

from __future__ import annotations

import re

from core import media_curation as store
from core.media_curation_actions import CurationError, _jellyfin_admin_user, _log_failure

TEXT_LIMITS = {"title": 300, "sort_title": 300, "original_title": 300, "summary": 10000, "tagline": 500,
               "content_rating": 40, "studio": 200}
FIELDS = ("title", "sort_title", "original_title", "year", "release_date", "summary", "tagline",
          "content_rating", "genres", "studio", "tmdb", "imdb", "tvdb")
ID_FIELDS = ("tmdb", "imdb", "tvdb")
ID_PATTERNS = {"tmdb": r"\d{1,10}", "imdb": r"tt\d{5,12}", "tvdb": r"\d{1,10}"}
MAX_GENRES = 30

# Plex field names (plexapi editField) and Jellyfin locked field names.
PLEX_FIELDS = {"title": "title", "sort_title": "titleSort", "original_title": "originalTitle", "year": "year",
               "release_date": "originallyAvailableAt", "summary": "summary", "tagline": "tagline",
               "content_rating": "contentRating", "studio": "studio"}
JELLYFIN_LOCKS = {"title": "Name", "summary": "Overview", "content_rating": "OfficialRating",
                  "genres": "Genres", "studio": "Studios"}


def _text(value):
    return str(value or "").strip()


def _date(value):
    text = _text(value)[:10]
    return text if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) else ""


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def _plex_values(item):
    date = getattr(item, "originallyAvailableAt", None)
    return {
        "title": _text(item.title), "sort_title": _text(getattr(item, "titleSort", "")),
        "original_title": _text(getattr(item, "originalTitle", "")),
        "year": str(item.year or "") if getattr(item, "year", None) else "",
        "release_date": date.strftime("%Y-%m-%d") if hasattr(date, "strftime") else _date(date),
        "summary": _text(getattr(item, "summary", "")), "tagline": _text(getattr(item, "tagline", "")),
        "content_rating": _text(getattr(item, "contentRating", "")),
        "genres": [_text(g.tag) for g in getattr(item, "genres", None) or [] if _text(g.tag)],
        "studio": _text(getattr(item, "studio", "")),
    }


def _jellyfin_full_item(ctx):
    user_id = _jellyfin_admin_user(ctx)
    item = ctx.adapter.request("GET", f"/Users/{user_id}/Items/{ctx.media_id}")
    if not isinstance(item, dict) or str(item.get("Id")) != ctx.media_id:
        raise CurationError("media_curation.media_not_found")
    return item


def _jellyfin_values(item):
    ids = {str(k).lower(): _text(v) for k, v in (item.get("ProviderIds") or {}).items()}
    return {
        "title": _text(item.get("Name")), "sort_title": _text(item.get("ForcedSortName")),
        "original_title": _text(item.get("OriginalTitle")),
        "year": str(item.get("ProductionYear") or ""), "release_date": _date(item.get("PremiereDate")),
        "summary": _text(item.get("Overview")), "tagline": _text((item.get("Taglines") or [""])[0]),
        "content_rating": _text(item.get("OfficialRating")),
        "genres": [_text(g) for g in item.get("Genres") or [] if _text(g)],
        "studio": _text(((item.get("Studios") or [{}])[0] or {}).get("Name")),
        "tmdb": ids.get("tmdb", ""), "imdb": ids.get("imdb", ""), "tvdb": ids.get("tvdb", ""),
    }


def plex_can_delete(ctx):
    """Plex deletes media only when "Allow media deletion" is on (Settings > Library)."""
    try:
        return bool(ctx.adapter.plex.settings.get("allowMediaDeletion").value)
    except Exception as exc:
        _log_failure(ctx, "curation.read_delete_setting", exc)
        return False


def read_metadata(ctx):
    try:
        if ctx.provider == "plex":
            values = _plex_values(ctx.plex_item(reload=True))
        else:
            values = _jellyfin_values(_jellyfin_full_item(ctx))
    except CurationError:
        raise
    except Exception as exc:
        _log_failure(ctx, "curation.read_metadata", exc)
        raise CurationError("media_curation.server_unreachable") from exc
    return {"values": values, "ids_editable": ctx.provider == "jellyfin"}


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def clean_values(values, provider):
    """The submitted fields, checked. Raises CurationError("media_curation.edit_invalid")."""
    if not isinstance(values, dict):
        raise CurationError("media_curation.edit_invalid")
    clean = {}
    for field, value in values.items():
        if field not in FIELDS or (field in ID_FIELDS and provider != "jellyfin"):
            continue
        if field == "genres":
            items = value if isinstance(value, list) else str(value or "").split(",")
            genres = list(dict.fromkeys(_text(g) for g in items if _text(g)))
            if len(genres) > MAX_GENRES or any(len(g) > 60 or any(c in g for c in "<>\r\n") for g in genres):
                raise CurationError("media_curation.edit_invalid", "genres")
            clean[field] = genres
            continue
        text = _text(value)
        if field == "year":
            if text and not (re.fullmatch(r"\d{4}", text) and 1870 <= int(text) <= 2100):
                raise CurationError("media_curation.edit_invalid", "year")
        elif field == "release_date":
            if text and not _date(text):
                raise CurationError("media_curation.edit_invalid", "release_date")
        elif field in ID_FIELDS:
            if text and not re.fullmatch(ID_PATTERNS[field], text):
                raise CurationError("media_curation.edit_invalid", field)
        else:
            limit = TEXT_LIMITS[field]
            if len(text) > limit or (field != "summary" and any(c in text for c in "\r\n")):
                raise CurationError("media_curation.edit_invalid", field)
        if field == "title" and not text:
            raise CurationError("media_curation.edit_invalid", "title")
        clean[field] = text
    return clean


def save_metadata(ctx, values):
    """Write the changed fields and lock them. Returns the list of changed fields."""
    wanted = clean_values(values, ctx.provider)
    try:
        if ctx.provider == "plex":
            item = ctx.plex_item(reload=True)
            current = _plex_values(item)
            changed = [f for f, v in wanted.items() if v != current.get(f)]
            if not changed:
                return []
            item.batchEdits()
            for field in changed:
                if field == "genres":
                    continue
                item.editField(PLEX_FIELDS[field], wanted[field], locked=True)
            item.saveEdits()
            if "genres" in changed:
                old, new = set(current["genres"]), set(wanted["genres"])
                if new - old:
                    item.addGenre(sorted(new - old), locked=True)
                if old - new:
                    item.removeGenre(sorted(old - new), locked=True)
            return changed
        item = _jellyfin_full_item(ctx)
        current = _jellyfin_values(item)
        changed = [f for f, v in wanted.items() if v != current.get(f)]
        if not changed:
            return []
        setters = {
            "title": lambda v: item.__setitem__("Name", v),
            "sort_title": lambda v: item.__setitem__("ForcedSortName", v),
            "original_title": lambda v: item.__setitem__("OriginalTitle", v),
            "year": lambda v: item.__setitem__("ProductionYear", int(v) if v else None),
            "release_date": lambda v: item.__setitem__("PremiereDate", f"{v}T00:00:00.0000000Z" if v else None),
            "summary": lambda v: item.__setitem__("Overview", v),
            "tagline": lambda v: item.__setitem__("Taglines", [v] if v else []),
            "content_rating": lambda v: item.__setitem__("OfficialRating", v),
            "genres": lambda v: item.__setitem__("Genres", v),
            "studio": lambda v: item.__setitem__("Studios", [{"Name": v}] if v else []),
        }
        ids = dict(item.get("ProviderIds") or {})
        for field in changed:
            if field in ID_FIELDS:
                key = next((k for k in ids if str(k).lower() == field), field.capitalize())
                ids[key] = wanted[field]
            else:
                setters[field](wanted[field])
        item["ProviderIds"] = ids
        locked = list(item.get("LockedFields") or [])
        for field in changed:
            name = JELLYFIN_LOCKS.get(field)
            if name and name not in locked:
                locked.append(name)
        item["LockedFields"] = locked
        ctx.adapter.request("POST", f"/Items/{ctx.media_id}", data=item)
        return changed
    except CurationError:
        raise
    except Exception as exc:
        _log_failure(ctx, "curation.save_metadata", exc)
        raise CurationError("media_curation.server_refused") from exc


# ---------------------------------------------------------------------------
# Deletion
# ---------------------------------------------------------------------------

def delete_media(ctx):
    """Delete the media and its files on the server, then forget it in Curation."""
    try:
        if ctx.provider == "plex":
            if not plex_can_delete(ctx):
                raise CurationError("media_curation.delete_plex_disabled")
            ctx.plex_item().delete()
        else:
            ctx.adapter.request("DELETE", f"/Items/{ctx.media_id}")
    except CurationError:
        raise
    except Exception as exc:
        _log_failure(ctx, "curation.delete_media", exc)
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if ctx.provider == "jellyfin" and status in (401, 403):
            raise CurationError("media_curation.delete_jellyfin_refused") from exc
        if ctx.provider == "plex" and type(exc).__name__ in ("BadRequest", "Unauthorized"):
            # Plex answers so when the deletion is not allowed on the server.
            raise CurationError("media_curation.delete_plex_disabled") from exc
        raise CurationError("media_curation.server_refused") from exc
    store.forget_media(ctx.db, ctx.library["id"], ctx.media_id)


def delete_file(ctx, file, episode=None):
    """Delete one version of a Plex media (or of one episode of a series) with several files:
    the media and its other files stay."""
    if ctx.provider != "plex":
        raise CurationError("media_curation.delete_file_unsupported")
    if not plex_can_delete(ctx):
        raise CurationError("media_curation.delete_plex_disabled")
    if episode:
        try:
            target = ctx.adapter.plex.fetchItem(int(episode))
        except Exception as exc:
            raise CurationError("media_curation.delete_file_not_found") from exc
        # Only an episode of this series.
        if str(getattr(target, "grandparentRatingKey", "")) != str(ctx.media_id):
            raise CurationError("media_curation.delete_file_not_found")
    else:
        target = ctx.plex_item(reload=True)
    media = list(getattr(target, "media", None) or [])
    if len(media) < 2:
        raise CurationError("media_curation.delete_file_last")
    found = [version for version in media if any(part.file == file for part in version.parts or [])]
    if len(found) != 1:
        raise CurationError("media_curation.delete_file_not_found")
    if len(found[0].parts or []) != 1:
        # A version split into several files (CD1, CD2...) would lose them all: done in Plex only.
        raise CurationError("media_curation.delete_file_split")
    try:
        found[0].delete()
    except Exception as exc:
        _log_failure(ctx, "curation.delete_file", exc)
        if type(exc).__name__ in ("BadRequest", "Unauthorized"):
            raise CurationError("media_curation.delete_plex_disabled") from exc
        raise CurationError("media_curation.server_refused") from exc
    if episode:
        return {"issues": store.drop_episode_file(ctx.db, ctx.library["id"], ctx.media_id, episode, file)}
    # Read again: with one file left, the media is no longer a duplicate.
    previous = ctx.db.query_one(
        "SELECT detail FROM media_quality_issues WHERE library_id=? AND media_id=? AND issue='duplicate'",
        (ctx.library["id"], str(ctx.media_id)))
    previous = previous["detail"] if previous else None
    row = ctx.current_row()
    issues = store.store_single_media(ctx.db, ctx.library["id"], row, keep_duplicate=previous != "versions")
    return {"issues": issues, "files": row.get("files") or []}
