import json
from contextvars import ContextVar
import os
import random
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from core.http_security import server_http_session
from core.plex_rate_limit import wait_for_plex_slot
import requests
from flask import request, session, url_for

from db_manager import DBManager
from logging_utils import get_logger


logger = get_logger("dashboard_quote_easter_egg")

CONFIG_FILES = ("movie_quotes.json", "series_quotes.json")
CACHE_FILE = "dashboard_quote_easter_egg.json"
_REFRESH_LOOKUPS = ContextVar("dashboard_quote_lookups", default=None)
# When servers were searched and none has a quoted media, wait before scanning
# their libraries again instead of rescanning on every scheduled run.
NO_MATCH_RETRY_SECONDS = 6 * 3600


def _get_db():
    return DBManager(os.environ.get("DATABASE_PATH", "/appdata/database.db"))


def _get_appdata_dir():
    db_path = os.environ.get("DATABASE_PATH", "/appdata/database.db")
    return os.path.dirname(db_path) or "/appdata"


def _get_cache_path():
    cache_dir = os.path.join(_get_appdata_dir(), "cache")
    os.makedirs(cache_dir, exist_ok=True)
    return os.path.join(cache_dir, CACHE_FILE)


def _today_str():
    return datetime.now().strftime("%Y-%m-%d")


def _get_quotes_path(filename):
    here = Path(__file__).resolve()
    candidates = [
        here.parent.parent / "static" / "easter_eggs" / filename,
        here.parent.parent.parent / "static" / "easter_eggs" / filename,
    ]

    for path in candidates:
        if path.exists():
            return path

    return candidates[0]


def _load_quotes():
    entries = []
    for filename in CONFIG_FILES:
        entries.extend(_load_quotes_file(_get_quotes_path(filename)))
    return entries


def _load_quotes_file(path):

    if not path.exists():
        logger.warning(f"Quotes file not found: {path}")
        return []

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        if not isinstance(data, list):
            logger.error(f"Quotes file root is not a list: {path}")
            return []

        logger.debug(f"Loaded {len(data)} quote entries from {path}")
        return data

    except Exception:
        logger.exception(f"Failed to load quotes file: {path}")
        return []


def _shuffle_quote_candidates(entries):
    """Choose a category fairly, then a quote, falling back as pools empty."""
    pools = {}
    for entry in entries:
        category = "movie" if entry.get("media_type") == "movie" else "show"
        pools.setdefault(category, []).append(entry)
    for pool in pools.values():
        random.shuffle(pool)
    ordered = []
    while pools:
        category = random.choice(list(pools))
        ordered.append(pools[category].pop())
        if not pools[category]:
            del pools[category]
    return ordered


def _load_cache():
    path = _get_cache_path()

    if not os.path.exists(path):
        logger.debug(f"No dashboard quote cache file yet: {path}")
        return None

    try:
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)

        if not isinstance(payload, dict):
            logger.warning(f"Dashboard quote cache is not a dict: {path}")
            return None

        return payload

    except Exception:
        logger.exception(f"Failed to read dashboard quote cache: {path}")
        return None


def _save_cache(payload):
    path = _get_cache_path()

    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=os.path.dirname(path), delete=False) as f:
            temporary_path = f.name
            json.dump(payload, f, ensure_ascii=False, indent=2)
        try:
            os.replace(temporary_path, path)
        finally:
            if os.path.exists(temporary_path):
                os.unlink(temporary_path)

        logger.debug(f"Saved dashboard quote cache: {path}")

    except Exception:
        logger.exception(f"Failed to save dashboard quote cache: {path}")


def _quote_key(entry):
    key = _normalize_str((entry or {}).get("key"))
    if key:
        return key

    ids = (entry or {}).get("ids") or {}
    return _normalize_str(ids.get("imdb")) or _normalize_str(ids.get("tmdb"))


def _load_rotation(cached):
    rotation = (cached or {}).get("rotation") or {}
    if not isinstance(rotation, dict):
        return {"seen_keys": []}

    seen = rotation.get("seen_keys") or []
    if not isinstance(seen, list):
        seen = []

    cleaned = []
    for key in seen:
        key = _normalize_str(key)
        if key and key not in cleaned:
            cleaned.append(key)

    return {"seen_keys": cleaned}


def _with_rotation(payload, seen_keys):
    payload["rotation"] = {
        "seen_keys": list(seen_keys or []),
    }
    return payload


def _normalize_str(value):
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def _candidate_bases(server):
    bases = []

    for u in (server.get("url"), server.get("local_url"), server.get("public_url")):
        if not u:
            continue

        b = str(u).strip().rstrip("/")
        if not b:
            continue

        if not (b.startswith("http://") or b.startswith("https://")):
            continue

        if b not in bases:
            bases.append(b)

    return bases


def _get_servers():
    db = _get_db()

    rows = db.query(
        """
        SELECT id, name, type, url, local_url, public_url, token, status, cooldown_until
        FROM servers
        WHERE LOWER(type) IN ('plex', 'jellyfin')
          AND token IS NOT NULL
          AND TRIM(token) != ''
          AND COALESCE(status, '') != 'down'
          AND (
                cooldown_until IS NULL
                OR TRIM(cooldown_until) = ''
                OR cooldown_until <= CURRENT_TIMESTAMP
          )
        ORDER BY name
        """
    )

    servers = [dict(r) for r in rows]
    logger.debug(f"Found {len(servers)} eligible online servers for dashboard quote refresh")
    return servers


def _quote_text_for_language(entry, language="en"):
    quotes = entry.get("quotes") or {}
    if not isinstance(quotes, dict):
        return None

    candidates = []
    lang = (language or "").strip().lower()
    if lang:
        candidates.append(lang)
        if "-" in lang:
            candidates.append(lang.split("-", 1)[0])
    candidates.extend(["en", "fr"])

    for code in candidates:
        text = quotes.get(code)
        if text is None:
            continue
        text = str(text).strip()
        if text:
            return text

    for text in quotes.values():
        text = str(text).strip()
        if text:
            return text

    return None


def _pick_quote_text(entry):
    return _quote_text_for_language(entry, "en")


def _match_plex_guids(guid_nodes, imdb, tmdb):
    imdb = _normalize_str(imdb)
    tmdb = _normalize_str(tmdb)

    found_imdb = None
    found_tmdb = None

    for g in guid_nodes:
        gid = str(g.attrib.get("id") or "").strip().lower()

        if not gid:
            continue

        if gid.startswith("imdb://"):
            found_imdb = gid.replace("imdb://", "", 1).strip()

        elif gid.startswith("tmdb://"):
            found_tmdb = gid.replace("tmdb://", "", 1).strip()

        elif "imdb.com/title/" in gid:
            found_imdb = gid.rsplit("/", 1)[-1].strip()

        elif "themoviedb.org/" in gid:
            found_tmdb = gid.rsplit("/", 1)[-1].strip()

    if imdb and found_imdb and found_imdb.lower() == imdb.lower():
        return True

    if tmdb and found_tmdb and found_tmdb == tmdb:
        return True

    return False


def _plex_inventory(server, base, plex_type):
    """Read external GUIDs once per server/type during a daily refresh.

    Plex's guid filter targets the primary agent GUID (often plex://),
    which is not the IMDb/TMDB GUID exposed by includeGuids.
    """
    memo = _REFRESH_LOOKUPS.get()
    key = ("plex", server.get("id"), base, plex_type)
    if memo is not None and key in memo:
        return memo[key]
    # Cache failures too, so an unavailable server is tried only once.
    if memo is not None:
        memo[key] = []
    nodes = []
    offset = 0
    page_size = 200
    while True:
        wait_for_plex_slot(base)
        response = server_http_session(server).get(
            f"{base}/library/all",
            params={"X-Plex-Token": server.get("token"), "includeGuids": "1",
                    "type": plex_type, "X-Plex-Container-Start": str(offset),
                    "X-Plex-Container-Size": str(page_size)}, timeout=20,
        )
        response.raise_for_status()
        root = ET.fromstring(response.text)
        page = [node for node in root if node.tag in ("Video", "Directory")]
        nodes.extend(page)
        offset += len(page)
        total = root.attrib.get("totalSize")
        if not page or (total is not None and offset >= int(total)):
            break
        if total is None and len(page) < page_size:
            break
    if memo is not None:
        memo[key] = nodes
    return nodes


def _resolve_on_plex(server, media_type, imdb, tmdb):
    token = server.get("token")
    bases = _candidate_bases(server)

    if not token or not bases:
        return None

    plex_type = "1" if media_type == "movie" else "2"

    for base in bases:
        url = f"{base}/library/all"

        try:
            logger.debug(f"[PLEX] Lookup on server={server.get('name')} url={url}")

            for node in _plex_inventory(server, base, plex_type):
                if node.tag not in ("Video", "Directory"):
                    continue

                if not _match_plex_guids(node.findall("Guid"), imdb, tmdb):
                    continue

                poster_path = (
                    node.attrib.get("thumb")
                    or node.attrib.get("grandparentThumb")
                    or node.attrib.get("parentThumb")
                )
                backdrop_path = (
                    node.attrib.get("art")
                    or node.attrib.get("grandparentArt")
                    or node.attrib.get("parentArt")
                )

                if not poster_path:
                    logger.debug(
                        f"[PLEX] Match found without poster on server={server.get('name')} title={node.attrib.get('title')}"
                    )
                    continue

                title = node.attrib.get("title") or "Unknown"
                year = node.attrib.get("year")

                logger.debug(
                    f"[PLEX] Exact match found server={server.get('name')} title={title} year={year}"
                )

                return {
                    "provider": "plex",
                    "server_id": int(server["id"]),
                    "server_name": server.get("name"),
                    "title": title,
                    "year": year,
                    "poster_mode": "plex_path",
                    "poster_path": poster_path,
                    "poster_item_id": None,
                    "backdrop_mode": "plex_path",
                    "backdrop_path": backdrop_path,
                    "backdrop_item_id": None,
                }

        except (requests.Timeout, requests.ConnectionError) as exc:
            logger.warning(
                "[PLEX] Lookup unavailable on server=%s url=%s: %s",
                server.get("name"),
                url,
                exc,
            )
        except Exception:
            logger.exception(
                f"[PLEX] Lookup failed on server={server.get('name')} url={url}"
            )

    return None


def _jellyfin_inventory(server, base, item_type):
    """Read provider IDs once per server/type during a daily refresh.

    Returns None when the server could not be read, so another base URL can be
    tried. Failures are remembered too: an unavailable server is read once.
    """
    memo = _REFRESH_LOOKUPS.get()
    key = ("jellyfin", server.get("id"), base, item_type)
    if memo is not None and key in memo:
        return memo[key]
    if memo is not None:
        memo[key] = None

    from core.jellyfin_auth import jellyfin_headers
    headers = jellyfin_headers(server.get("token"))
    http = server_http_session(server)
    page_size = 200
    start_index = 0
    inventory = []

    while True:
        url = f"{base}/Items"
        params = {
            "Recursive": "true",
            "IncludeItemTypes": item_type,
            "Fields": "ProviderIds,ProductionYear",
            "Limit": str(page_size),
            "StartIndex": str(start_index),
        }

        try:
            logger.debug(
                f"[JELLYFIN] Inventory on server={server.get('name')} url={url} start_index={start_index}"
            )

            r = http.get(url, headers=headers, params=params, timeout=30)
            r.raise_for_status()

            data = r.json() or {}
            items = data.get("Items") or []

        except requests.RequestException as e:
            logger.warning(
                f"[JELLYFIN] Lookup skipped on server={server.get('name')} "
                f"url={url} start_index={start_index}: {e}"
            )
            return None

        except Exception:
            logger.exception(
                f"[JELLYFIN] Unexpected lookup error on server={server.get('name')} "
                f"url={url} start_index={start_index}"
            )
            return None

        for item in items:
            item_id = item.get("Id")
            if not item_id:
                continue
            provider_ids = item.get("ProviderIds") or {}
            inventory.append({
                "id": str(item_id),
                "title": item.get("Name") or "Unknown",
                "year": item.get("ProductionYear"),
                "imdb": _normalize_str(provider_ids.get("Imdb")),
                "tmdb": _normalize_str(provider_ids.get("Tmdb")),
            })

        if len(items) < page_size:
            break

        start_index += page_size

    if memo is not None:
        memo[key] = inventory
    return inventory


def _resolve_on_jellyfin(server, media_type, imdb, tmdb):
    token = server.get("token")
    bases = _candidate_bases(server)

    if not token or not bases:
        return None

    item_type = "Movie" if media_type == "movie" else "Series"

    for base in bases:
        inventory = _jellyfin_inventory(server, base, item_type)
        if inventory is None:
            continue

        for item in inventory:
            matched = False

            if imdb and item["imdb"] and item["imdb"].lower() == imdb.lower():
                matched = True

            if tmdb and item["tmdb"] and item["tmdb"] == tmdb:
                matched = True

            if not matched:
                continue

            logger.debug(
                f"[JELLYFIN] Exact match found server={server.get('name')} title={item['title']} year={item['year']}"
            )

            return {
                "provider": "jellyfin",
                "server_id": int(server["id"]),
                "server_name": server.get("name"),
                "title": item["title"],
                "year": item["year"],
                "poster_mode": "jellyfin_item",
                "poster_path": None,
                "poster_item_id": item["id"],
                "backdrop_mode": "jellyfin_item",
                "backdrop_path": None,
                "backdrop_item_id": item["id"],
            }

        # This base answered: the media is not on this server.
        return None

    return None


def _verify_quote_artwork(server, resolved):
    """Use the same proxy/cache as both screens; metadata alone is insufficient."""
    from core.monitoring.artwork_proxy import fetch_monitoring_artwork
    mode = resolved.get("poster_mode")
    if mode == "plex_path" and resolved.get("poster_path"):
        query = {"path": resolved["poster_path"]}
    elif mode == "jellyfin_item" and resolved.get("poster_item_id"):
        query = {"item_id": resolved["poster_item_id"], "image_type": "Primary", "w": "420"}
    else:
        return False
    try:
        fetch_monitoring_artwork(server, query)
    except Exception:
        logger.warning("Quote poster unavailable on server=%s; trying another source", server.get("id"))
        return False
    resolved["artwork_verified"] = True
    # Preload desktop artwork too. An unavailable backdrop must use the poster.
    if resolved.get("backdrop_mode") == "plex_path" and resolved.get("backdrop_path"):
        backdrop_query = {"path": resolved["backdrop_path"]}
    elif resolved.get("backdrop_mode") == "jellyfin_item" and resolved.get("backdrop_item_id"):
        backdrop_query = {"item_id": resolved["backdrop_item_id"], "image_type": "Backdrop", "w": "1400"}
    else:
        backdrop_query = None
    if backdrop_query:
        try:
            fetch_monitoring_artwork(server, backdrop_query)
        except Exception:
            backdrop_query = None
    if not backdrop_query:
        for suffix in ("mode", "path", "item_id"):
            resolved["backdrop_" + suffix] = None
    return True


def _resolve_media(entry):
    media_type = str(entry.get("media_type") or "").strip().lower()
    if media_type == "tv":
        media_type = "show"
    if media_type not in {"movie", "show"}:
        logger.warning(f"Unsupported media_type for quote entry: {entry.get('key')}")
        return None

    ids = entry.get("ids") or {}
    imdb = _normalize_str(ids.get("imdb"))
    tmdb = _normalize_str(ids.get("tmdb"))

    if not imdb and not tmdb:
        logger.warning(f"Quote entry skipped (no imdb/tmdb): {entry.get('key')}")
        return None

    memo = _REFRESH_LOOKUPS.get()
    if memo is not None and "servers" in memo:
        servers = list(memo["servers"])
    else:
        servers = _get_servers()
        if memo is not None:
            memo["servers"] = list(servers)
    random.shuffle(servers)

    for server in servers:
        stype = str(server.get("type") or "").strip().lower()

        if stype == "plex":
            resolved = _resolve_on_plex(server, media_type, imdb, tmdb)
            if resolved and _verify_quote_artwork(server, resolved):
                return resolved

        elif stype == "jellyfin":
            resolved = _resolve_on_jellyfin(server, media_type, imdb, tmdb)
            if resolved and _verify_quote_artwork(server, resolved):
                return resolved

    logger.debug(f"No media match found for quote entry: {entry.get('key')}")
    return None


def _with_no_match_retry(payload, today):
    payload["no_match_day"] = today
    payload["no_match_retry_after"] = int(time.time()) + NO_MATCH_RETRY_SECONDS
    return payload


def _no_match_retry_pending(cached, today):
    """True while a search that found no quoted media must not be repeated."""
    if not cached or cached.get("no_match_day") != today:
        return False
    try:
        retry_after = int(cached.get("no_match_retry_after") or 0)
    except (TypeError, ValueError):
        return False
    return time.time() < retry_after


def refresh_dashboard_quote_cache(force=False):
    token = _REFRESH_LOOKUPS.set({})
    try:
        return _refresh_dashboard_quote_cache(force=force)
    finally:
        _REFRESH_LOOKUPS.reset(token)


def _refresh_dashboard_quote_cache(force=False):
    today = _today_str()
    cached = _load_cache()

    cache_is_legacy = False
    if cached and cached.get("day") == today and cached.get("none") is not True:
        has_new_poster_fields = (
            (cached.get("poster_mode") == "plex_path" and cached.get("server_id") and cached.get("poster_path"))
            or (cached.get("poster_mode") == "jellyfin_item" and cached.get("server_id") and cached.get("poster_item_id"))
        )

        if not has_new_poster_fields or not cached.get("artwork_verified"):
            cache_is_legacy = True
            logger.warning("Dashboard quote artwork is unverified or incomplete -> rebuilding cache")

    if not force and cached and cached.get("day") == today and cached.get("none") is not True and not cache_is_legacy:
        logger.debug(f"Dashboard quote cache already ready for today ({today})")
        return cached

    if not force and _no_match_retry_pending(cached, today):
        logger.debug("No quoted media found earlier today -> waiting before scanning libraries again")
        return cached

    quotes = _load_quotes()
    if not quotes:
        payload = {
            "day": today,
            "none": True,
            "reason": "quotes_file_empty_or_missing",
        }
        _with_rotation(payload, (_load_rotation(cached).get("seen_keys") or []))
        _save_cache(payload)
        return payload

    candidates = []
    for entry in quotes:
        quote_text = _pick_quote_text(entry)
        if not quote_text:
            continue
        candidates.append(entry)

    if not candidates:
        payload = {
            "day": today,
            "none": True,
            "reason": "no_english_quotes_available",
        }
        _with_rotation(payload, (_load_rotation(cached).get("seen_keys") or []))
        _save_cache(payload)
        return payload

    # Repair the existing daily selection before rotating to another quote.
    if not force and cache_is_legacy and cached and cached.get("day") == today and cached.get("quote_key"):
        selected = next((entry for entry in candidates if entry.get("key") == cached["quote_key"]), None)
        resolved = _resolve_media(selected) if selected else None
        if resolved:
            repaired = dict(cached)
            repaired.update(resolved)
            repaired["none"] = False
            _save_cache(repaired)
            return repaired

    rotation = _load_rotation(cached)
    seen_keys = rotation.get("seen_keys") or []
    # Older caches may not include rotation history. Count the displayed
    # selection as seen too, otherwise it can immediately be drawn again.
    previous_key = _normalize_str((cached or {}).get("quote_key"))
    if previous_key and previous_key not in seen_keys:
        seen_keys.append(previous_key)
    seen_set = set(seen_keys)

    unseen_candidates = [entry for entry in candidates if _quote_key(entry) not in seen_set]
    unseen_candidates = _shuffle_quote_candidates(unseen_candidates)

    retry_candidates = _shuffle_quote_candidates(candidates)
    # At the end of a cycle, try every alternative before repeating the
    # currently displayed media. Still allow it when it is the only match.
    retry_candidates.sort(key=lambda entry: _quote_key(entry) == previous_key)

    passes = [
        (unseen_candidates, False),
        (retry_candidates, True),
    ]

    attempted = set()
    for pass_candidates, reset_rotation in passes:
        if not pass_candidates:
            continue

        for entry in pass_candidates:
            candidate_key = _quote_key(entry)
            if candidate_key in attempted:
                continue
            attempted.add(candidate_key)
            quote_text = _pick_quote_text(entry)
            resolved = _resolve_media(entry)

            if not quote_text or not resolved:
                continue

            key = _quote_key(entry) or entry.get("key")
            next_seen = [] if reset_rotation else list(seen_keys)
            if key and key not in next_seen:
                next_seen.append(key)

            payload = {
                "day": today,
                "none": False,
                "artwork_verified": bool(resolved.get("artwork_verified")),
                "quote_key": entry.get("key"),
                "phrase": quote_text,
                "title": resolved.get("title"),
                "year": resolved.get("year"),
                "provider": resolved.get("provider"),
                "server_id": resolved.get("server_id"),
                "server_name": resolved.get("server_name"),
                "poster_mode": resolved.get("poster_mode"),
                "poster_path": resolved.get("poster_path"),
                "poster_item_id": resolved.get("poster_item_id"),
                "backdrop_mode": resolved.get("backdrop_mode"),
                "backdrop_path": resolved.get("backdrop_path"),
                "backdrop_item_id": resolved.get("backdrop_item_id"),
            }
            _with_rotation(payload, next_seen)

            _save_cache(payload)

            logger.info(
                f"Dashboard quote selected key={payload.get('quote_key')} provider={payload.get('provider')} server={payload.get('server_name')} title={payload.get('title')} year={payload.get('year')} rotation_reset={reset_rotation}"
            )
            return payload

    searched = bool((_REFRESH_LOOKUPS.get() or {}).get("servers"))
    if cached and cached.get("artwork_verified") and cached.get("none") is not True:
        logger.warning("No new quote artwork available; preserving last verified quote")
        if not searched:
            return cached
        preserved = _with_no_match_retry(dict(cached), today)
        _save_cache(preserved)
        return preserved
    payload = {
        "day": today,
        "none": True,
        "reason": "no_matching_media_found",
    }
    _with_rotation(payload, seen_keys)
    if searched:
        _with_no_match_retry(payload, today)
    _save_cache(payload)
    logger.debug("No valid dashboard quote found for today")
    return payload



def _active_quote_language():
    try:
        lang = session.get("lang")
        if lang:
            return str(lang)
    except Exception:
        pass

    try:
        best = request.accept_languages.best_match(["fr", "en", "de", "es", "it"])
        if best:
            return str(best)
    except Exception:
        pass

    return "en"


def _localized_phrase(payload):
    """The cache keeps the English text; show the quote in the UI language."""
    key = _normalize_str(payload.get("quote_key"))
    if key:
        entry = next((item for item in _load_quotes() if _normalize_str(item.get("key")) == key), None)
        if entry:
            phrase = _quote_text_for_language(entry, _active_quote_language())
            if phrase:
                return phrase
    return payload.get("phrase")


def _build_local_quote_fallback(not_found=False):
    quotes = _load_quotes()
    language = _active_quote_language()

    candidates = []
    for entry in quotes:
        phrase = _quote_text_for_language(entry, language)
        if phrase:
            candidates.append((entry, phrase))

    if not candidates:
        return None

    rnd = random.Random(_today_str())
    entry, phrase = candidates[rnd.randrange(len(candidates))]

    return {
        "phrase": phrase,
        "poster_url": None,
        "title": None,
        "year": None,
        "fallback": True,
        # Servers were searched and none has a quoted media: "404" wink.
        "not_found": bool(not_found),
        "quote_key": entry.get("key"),
    }


def _quote_image_url(server_id, mode, path=None, item_id=None, image_type="Primary", width=None):
    if not server_id:
        return None

    try:
        if mode == "plex_path" and path:
            return url_for(
                "api_monitoring_poster",
                server_id=int(server_id),
                path=path,
            )

        if mode == "jellyfin_item" and item_id:
            kwargs = {
                "server_id": int(server_id),
                "item_id": str(item_id),
                "image_type": image_type,
            }
            if width:
                kwargs["w"] = str(width)
            return url_for("api_monitoring_poster", **kwargs)
    except Exception:
        logger.exception("Failed to build quote artwork url")

    return None


def _build_quote_artwork_urls(payload):
    payload = payload or {}
    server_id = payload.get("server_id")

    poster_url = _quote_image_url(
        server_id,
        payload.get("poster_mode"),
        path=payload.get("poster_path"),
        item_id=payload.get("poster_item_id"),
        image_type="Primary",
        width=420,
    )

    backdrop_url = _quote_image_url(
        server_id,
        payload.get("backdrop_mode"),
        path=payload.get("backdrop_path"),
        item_id=payload.get("backdrop_item_id"),
        image_type="Backdrop",
        width=1400,
    )

    if not poster_url and payload.get("poster_url"):
        poster_url = payload.get("poster_url")

    return poster_url, backdrop_url


def build_login_quote_artwork_request(kind="poster"):
    payload = _load_cache()
    # The login screen is available before scheduled tasks have necessarily
    # refreshed today's cache. Keep showing the last resolved media artwork
    # instead of dropping to a blank background at midnight/startup.
    if not payload or payload.get("none") is True:
        return None

    kind = str(kind or "poster").strip().lower()
    if kind == "backdrop":
        mode = payload.get("backdrop_mode") or payload.get("poster_mode")
        path = payload.get("backdrop_path") or payload.get("poster_path")
        item_id = payload.get("backdrop_item_id") or payload.get("poster_item_id")
        image_type = "Backdrop" if payload.get("backdrop_mode") else "Primary"
        width = "1400" if image_type == "Backdrop" else "420"
    else:
        mode = payload.get("poster_mode")
        path = payload.get("poster_path")
        item_id = payload.get("poster_item_id")
        image_type = "Primary"
        width = "420"

    server_id = payload.get("server_id")
    if not server_id or not mode:
        return None

    if mode == "plex_path" and path:
        return {"server_id": int(server_id), "query": {"path": path}}

    if mode == "jellyfin_item" and item_id:
        return {
            "server_id": int(server_id),
            "query": {
                "item_id": str(item_id),
                "image_type": image_type,
                "w": width,
            },
        }

    return None


def build_dashboard_quote_card():
    payload = _load_cache()
    if not payload:
        logger.debug("Dashboard quote cache missing -> using local quote fallback")
        return _build_local_quote_fallback()

    if payload.get("day") != _today_str():
        logger.debug("Dashboard quote cache is outdated -> keeping last resolved artwork")
        # Keep the same last resolved artwork as the login screen until refresh.

    if payload.get("none") is True:
        logger.debug("Dashboard quote cache says no matching media for today -> using local quote fallback")
        return _build_local_quote_fallback(not_found=bool(payload.get("no_match_day")))

    poster_url, backdrop_url = _build_quote_artwork_urls(payload)

    if not poster_url:
        logger.warning("Dashboard quote cache exists but poster_url could not be built -> using local quote fallback")
        return _build_local_quote_fallback()

    return {
        "phrase": _localized_phrase(payload),
        "poster_url": poster_url,
        "backdrop_url": backdrop_url,
        "title": payload.get("title"),
        "year": payload.get("year"),
        "quote_key": payload.get("quote_key"),
    }


def build_login_quote_visual():
    payload = _load_cache()
    if not payload or payload.get("none") is True:
        return None

    has_poster = build_login_quote_artwork_request("poster") is not None
    has_backdrop = build_login_quote_artwork_request("backdrop") is not None
    if not has_poster and not has_backdrop:
        return None

    # The artwork endpoint is otherwise identical every day and browsers may
    # cache its response for up to the artwork TTL (seven days by default).
    # Include the selected day/media in the URL so a new daily quote cannot
    # reuse yesterday's login image from the browser cache.
    artwork_version = ":".join(
        value
        for value in (
            _normalize_str(payload.get("day")),
            _normalize_str(payload.get("quote_key")),
        )
        if value
    ) or "current"

    def artwork_url(kind):
        return url_for(
            "login_quote_artwork",
            kind=kind,
            v=artwork_version,
        )

    return {
        # Keep the artwork roles strict: mobile must never receive a landscape
        # backdrop in the portrait slot. Desktop may use the poster as a
        # fallback when the provider has no backdrop for the media item.
        "poster_url": artwork_url("poster") if has_poster else None,
        "backdrop_url": artwork_url("backdrop") if has_backdrop else (artwork_url("poster") if has_poster else None),
    }
