"""Corrections of the media curation tool, one media at a time, on Plex and Jellyfin.

Every proposal (poster, match, content rating) is computed on the server side
and an apply call recomputes the proposals and only accepts one of them, so
the browser can never make a media server download an arbitrary URL.
After a correction the media is read again and its issues are stored anew.
"""

from __future__ import annotations

import base64
import json
import os
import re
import time
import unicodedata
from urllib.parse import quote, urljoin, urlsplit

import requests

from core import media_curation as store
from core import media_curation_sources as sources
from core import media_curation_wikidata as wikidata
from core.library_language import LANGUAGE_COUNTRIES, LANGUAGES, PLEX_LANGUAGES

TMDB_API = "https://api.themoviedb.org/3"
TMDB_IMAGES = "https://image.tmdb.org/t/p/"
PREVIEW_HOSTS = ("image.tmdb.org", "assets.fanart.tv", "artworks.thetvdb.com", "www.thetvdb.com",
                 "thetvdb.com", "metadata-static.plex.tv", "images.plex.tv", "m.media-amazon.com")
MAX_CANDIDATES = 24
POSTER_UPLOAD_MAX_BYTES = 20 * 1024 * 1024
AUTO_MATCH_MIN_SCORE = 95
AUTO_POSTER_TRIES = 4
NOTHING_TO_APPLY = ("media_curation.poster_links_dead",)
MATCH_REFRESH_WAIT = 30
MATCH_REFRESH_POLL = 2
JELLYFIN_ITEM_FIELDS = store.JELLYFIN_FIELDS


class CurationError(Exception):
    """A failed correction; the message is a translation key, reason a short technical detail."""

    def __init__(self, key, reason=None):
        super().__init__(key)
        self.reason = reason


# ---------------------------------------------------------------------------
# Context: one media of one library, with its server connection
# ---------------------------------------------------------------------------

class MediaContext:
    def __init__(self, db, library_id, media_id, adapter_factory=None):
        row = db.query_one(
            """SELECT l.id AS library_id, l.section_id, l.name AS library_name, l.type AS library_type,
                      l.display_language, s.id, s.name, s.type, s.url, s.local_url, s.public_url,
                      s.token, s.server_identifier, s.settings_json
               FROM libraries l JOIN servers s ON s.id = l.server_id WHERE l.id = ?""",
            (int(library_id),))
        if not row:
            raise CurationError("media_curation.library_not_found")
        self.db = db
        self.server = dict(row)
        self.provider = str(self.server.get("type") or "").strip().lower()
        self.kind = store.media_kind(self.server.get("library_type"))
        if self.provider not in ("plex", "jellyfin") or self.kind is None:
            raise CurationError("media_curation.unsupported_library")
        self.library = {"id": self.server["library_id"], "section_id": self.server["section_id"],
                        "name": self.server["library_name"], "type": self.server["library_type"]}
        language = self.server.get("display_language")
        self.language = language if language in LANGUAGES else "en"
        self.language_set = language in LANGUAGES
        self.country = LANGUAGE_COUNTRIES[self.language]
        self.media_id = str(media_id)
        self.stored = db.query_one("SELECT * FROM media_quality_items WHERE library_id=? AND media_id=?",
                                   (self.library["id"], self.media_id))
        self._adapter_factory = adapter_factory
        self._adapter = None
        self._item = None

    # -- connection ---------------------------------------------------------
    @property
    def adapter(self):
        if self._adapter is None:
            from core.collections_media import media_adapter
            try:
                self._adapter = (self._adapter_factory or media_adapter)(self.server, self.library)
                self._adapter.server_row = self.server
            except Exception as exc:
                raise CurationError("media_curation.server_unreachable") from exc
        return self._adapter

    def close(self):
        if self._adapter is not None:
            probe = getattr(self._adapter, "_poster_probe", None)
            if probe is not None:
                probe.close()
            self._adapter.close()
            self._adapter = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @property
    def title(self):
        if self.stored:
            return self.stored["title"]
        return self.media_id

    # -- reading ------------------------------------------------------------
    def plex_item(self, reload=False):
        if self._item is None or reload:
            try:
                self._item = self.adapter.plex.fetchItem(int(self.media_id))
            except Exception as exc:
                raise CurationError("media_curation.media_not_found") from exc
        return self._item

    def jellyfin_item(self):
        data = self.adapter.request("GET", "/Items", params={
            "Ids": self.media_id, "Fields": JELLYFIN_ITEM_FIELDS, "EnableImageTypes": "Primary"})
        rows = [row for row in (data or {}).get("Items") or [] if str(row.get("Id")) == self.media_id]
        if not rows:
            raise CurationError("media_curation.media_not_found")
        return rows[0]

    def current_row(self):
        """The media as the server describes it now, normalized like the analysis."""
        if self.provider == "plex":
            row = store.plex_row(self.plex_item(reload=True), self.kind)
            store.plex_poster_ratios(self.db, self.adapter, self.library["id"], [row], budget=60, replace=False)
            return row
        return store.jellyfin_row(self.jellyfin_item(), self.kind)

    def recheck(self):
        row = self.current_row()
        issues = store.store_single_media(self.db, self.library["id"], row)
        return {"issues": issues, "title": row["title"], "content_rating": row.get("content_rating"),
                "has_poster": row.get("has_poster")}

    def search_defaults(self):
        """Title, year and ids to search with; a title left as a file name is cleaned first."""
        return store.search_defaults(self.stored)


# ---------------------------------------------------------------------------
# TMDb (key shared with the collections)
# ---------------------------------------------------------------------------

def tmdb_key(db):
    from secret_store import decrypt_secret
    row = db.query_one("SELECT secret_tmdb FROM collection_settings WHERE id=1")
    key = decrypt_secret(row["secret_tmdb"]) if row and row["secret_tmdb"] else ""
    return str(key or os.environ.get("TMDB_API_KEY") or "").strip()


class TMDb:
    def __init__(self, key, session=None):
        self.key = key
        self.http = session or requests.Session()
        self.http.headers["User-Agent"] = "VODUM-Curation/1.0 (https://github.com/Nexius2/VODUM)"

    def get(self, path, **params):
        headers = {"Authorization": "Bearer " + self.key} if "." in self.key else {}
        if not headers:
            params["api_key"] = self.key
        try:
            response = self.http.get(TMDB_API + path, params=params, headers=headers, timeout=(8, 20))
        except requests.RequestException as exc:
            raise CurationError("media_curation.tmdb_unavailable") from exc
        if response.status_code in (401, 403):
            raise CurationError("media_curation.tmdb_key_invalid")
        if response.status_code == 404:
            return {}
        if response.status_code >= 400:
            raise CurationError("media_curation.tmdb_unavailable")
        try:
            data = response.json()
        except ValueError:
            raise CurationError("media_curation.tmdb_unavailable") from None
        return data if isinstance(data, dict) else {}

    def close(self):
        self.http.close()


def _tmdb_id(tmdb, ctx):
    ids = ctx.search_defaults()["ids"]
    if ids.get("tmdb"):
        return str(ids["tmdb"])
    media = "movie" if ctx.kind == "movie" else "tv"
    for provider, source in (("imdb", "imdb_id"), ("tvdb", "tvdb_id")):
        value = ids.get(provider)
        if value:
            data = tmdb.get(f"/find/{quote(str(value))}", external_source=source)
            found = data.get(f"{media}_results") or []
            if found and found[0].get("id"):
                return str(found[0]["id"])
    return None


def external_key(ctx, service):
    """The OMDb or fanart.tv key of the External services modal ('' when none), read once per media."""
    cache = ctx.__dict__.setdefault("_external_keys", {})
    if service not in cache:
        cache[service] = ""
        db = getattr(ctx, "db", None)
        if db is not None:
            try:
                from core.external_services import saved_key
                cache[service] = saved_key(db, service)
            except Exception:
                from core.error_reporting import log_handled_failure
                log_handled_failure(f"curation.{service}_key", level="warning")
    return cache[service]


def _external_id(ctx, tmdb, name):
    """The IMDb or TheTVDB id known by the server, else the one TMDb gives (when there is a TMDb key)."""
    ids = ctx.search_defaults()["ids"]
    if ids.get(name):
        return str(ids[name])
    if tmdb is None:
        return None
    tmdb_id = _tmdb_id(tmdb, ctx)
    if not tmdb_id:
        return None
    media = "movie" if ctx.kind == "movie" else "tv"
    value = tmdb.get(f"/{media}/{tmdb_id}/external_ids").get(f"{name}_id")
    return str(value) if value else None


def _source_failed(operation):
    from core.error_reporting import log_handled_failure
    log_handled_failure(operation, level="warning")


def _pick_release_certification(payload, country):
    for entry in payload.get("results") or []:
        if str(entry.get("iso_3166_1") or "").upper() != country:
            continue
        releases = entry.get("release_dates") or []
        for release_type in (3, 2, 1, 4, 5, 6):
            for release in releases:
                if int(release.get("type") or 0) == release_type and str(release.get("certification") or "").strip():
                    return str(release["certification"]).strip()
        for release in releases:
            if str(release.get("certification") or "").strip():
                return str(release["certification"]).strip()
    return None


def format_rating(provider, country, certification):
    """The usual spelling of each server: Plex 'fr/12', Jellyfin 'FR-12', US unprefixed."""
    value = str(certification or "").strip()
    if not value:
        return None
    if country == "US":
        return value
    return f"{country.lower()}/{value}" if provider == "plex" else f"{country}-{value}"


# After the library country and the US: the countries of VODUM's languages, then the ones whose rating
# is the most likely to fit; every other country TMDb knows follows, alphabetically.
RATING_FALLBACK_COUNTRIES = ("FR", "DE", "ES", "IT", "GB", "CA", "AU", "IE", "NZ", "NL", "BE", "CH")
# Countries whose rating the automatic fix may apply: the library country, the US and VODUM's languages.
RATING_AUTO_COUNTRIES = frozenset({"US", *LANGUAGE_COUNTRIES.values()})


def _rating_countries(ctx, payload):
    known = sorted({str(entry.get("iso_3166_1") or "").upper() for entry in payload.get("results") or []} - {""})
    return list(dict.fromkeys((ctx.country, "US", *RATING_FALLBACK_COUNTRIES, *known)))


def rating_suggestions(ctx, tmdb):
    """[{value, country, source, auto}] best first: the library country, the US, then every other
    country TMDb has a rating for. Only the "auto" ones (see RATING_AUTO_COUNTRIES) are applied automatically.
    The sources are asked one after the other, each only when the ones before have nothing the automatic
    fix may apply: TMDb, then Wikidata (films), then OMDb (US rating, films and series)."""
    result = _tmdb_rating_suggestions(ctx, tmdb)
    for source in (lambda: _wikidata_rating_suggestions(ctx), lambda: _omdb_rating_suggestions(ctx, tmdb)):
        if any(suggestion["auto"] for suggestion in result):
            break
        seen = {suggestion["value"].lower() for suggestion in result}
        result += [s for s in source() if s["value"].lower() not in seen]
    return result


def _tmdb_rating_suggestions(ctx, tmdb):
    tmdb_id = _tmdb_id(tmdb, ctx)
    if not tmdb_id:
        return []
    if ctx.kind == "movie":
        payload = tmdb.get(f"/movie/{tmdb_id}/release_dates")
        pick = lambda country: _pick_release_certification(payload, country)
    else:
        payload = tmdb.get(f"/tv/{tmdb_id}/content_ratings")
        pick = lambda country: next((str(entry.get("rating")).strip() for entry in payload.get("results") or []
                                     if str(entry.get("iso_3166_1") or "").upper() == country
                                     and str(entry.get("rating") or "").strip()), None)
    result, seen = [], set()
    auto = RATING_AUTO_COUNTRIES | {ctx.country}
    for country in _rating_countries(ctx, payload):
        value = format_rating(ctx.provider, country, pick(country))
        if value and value.lower() not in store.EMPTY_RATINGS and value.lower() not in seen:
            seen.add(value.lower())
            result.append({"value": value, "country": country, "source": "tmdb", "auto": country in auto})
    return result


def wikidata_film_ratings(imdb_id, tmdb_id):
    return wikidata.film_ratings(imdb_id, tmdb_id)


def _wikidata_rating_suggestions(ctx):
    """Wikidata has ratings for films only. A country with several different ratings there is only proposed."""
    if ctx.kind != "movie":
        return []
    ids = ctx.search_defaults()["ids"]
    try:
        found = wikidata_film_ratings(ids.get("imdb"), ids.get("tmdb"))
    except (requests.RequestException, ValueError):
        from core.error_reporting import log_handled_failure
        log_handled_failure("curation.wikidata_ratings", level="warning")
        return []
    result, seen = [], set()
    auto = RATING_AUTO_COUNTRIES | {ctx.country}
    for country in dict.fromkeys((ctx.country, "US", *RATING_FALLBACK_COUNTRIES, *sorted(found))):
        values = found.get(country) or []
        for certification in values:
            value = format_rating(ctx.provider, country, certification)
            if value and value.lower() not in seen:
                seen.add(value.lower())
                result.append({"value": value, "country": country, "source": "wikidata",
                               "auto": country in auto and len(values) == 1})
    return result


def omdb_rating(key, imdb_id):
    return sources.omdb_rating(key, imdb_id)


def _omdb_rating_suggestions(ctx, tmdb):
    """The US rating OMDb gives, when there is an OMDb key and an IMDb id."""
    key = external_key(ctx, "omdb")
    if not key:
        return []
    imdb_id = _external_id(ctx, tmdb, "imdb")
    if not imdb_id:
        return []
    try:
        rating = omdb_rating(key, imdb_id)
    except (requests.RequestException, ValueError):
        _source_failed("curation.omdb_rating")
        return []
    value = format_rating(ctx.provider, "US", rating)
    if not value or value.lower() in store.EMPTY_RATINGS:
        return []
    return [{"value": value, "country": "US", "source": "omdb", "auto": "US" in (RATING_AUTO_COUNTRIES | {ctx.country})}]


def rating_links(ctx):
    """Pages where an admin can read the rating by hand when TMDb proposes nothing."""
    ids = ctx.search_defaults()["ids"]
    links = []
    tmdb_id = str(ids.get("tmdb") or "").strip()
    if tmdb_id.isdigit():
        path = f"movie/{tmdb_id}/releases" if ctx.kind == "movie" else f"tv/{tmdb_id}/content_ratings"
        links.append({"source": "TMDb", "url": f"https://www.themoviedb.org/{path}"})
    imdb_id = str(ids.get("imdb") or "").strip().lower()
    if re.fullmatch(r"tt\d+", imdb_id):
        links.append({"source": "IMDb", "url": f"https://www.imdb.com/title/{imdb_id}/parentalguide/"})
    return links


# ---------------------------------------------------------------------------
# Posters
# ---------------------------------------------------------------------------

def preview_url(server_id, url):
    """A browser-safe address for a candidate image (the admin CSP allows 'self' only)."""
    text = str(url or "").strip()
    if not text:
        return None
    if text.startswith("/") and not text.startswith("//"):
        return f"/api/monitoring/poster/{server_id}?path={quote(text, safe='')}"
    parts = urlsplit(text)
    if parts.scheme == "https" and (parts.hostname or "").lower() in PREVIEW_HOSTS:
        return "/api/media-curation/preview?url=" + quote(text, safe="")
    return None


def _language_rank(language, wanted):
    language = str(language or "").strip().lower()[:2]
    if language == wanted:
        return 0
    if not language or language in ("xx", "null", "none", "00"):
        return 1
    if language == "en":
        return 2
    return 3


def _tmdb_posters(ctx, tmdb):
    tmdb_id = _tmdb_id(tmdb, ctx)
    if not tmdb_id:
        return []
    media = "movie" if ctx.kind == "movie" else "tv"
    data = tmdb.get(f"/{media}/{tmdb_id}/images", include_image_language=f"{ctx.language},null,en")
    posters = sorted(data.get("posters") or [], key=lambda p: (
        _language_rank(p.get("iso_639_1"), ctx.language), -(p.get("vote_average") or 0), -(p.get("width") or 0)))
    result = []
    for poster in posters:
        path = str(poster.get("file_path") or "")
        if not re.fullmatch(r"/[A-Za-z0-9_\-]+\.(jpg|jpeg|png|webp)", path):
            continue
        result.append({"id": "tmdb:" + path, "source": "TMDb", "url": TMDB_IMAGES + "original" + path,
                       "preview": preview_url(ctx.server["id"], TMDB_IMAGES + "w342" + path),
                       "language": poster.get("iso_639_1"), "width": poster.get("width"),
                       "height": poster.get("height"), "provider": "TheMovieDb"})
    return result


def fanart_posters(key, kind, ident):
    return sources.fanart_posters(key, kind, ident)


def _fanart_posters(ctx, tmdb):
    """fanart.tv posters, when there is a fanart.tv key: films by TMDb or IMDb id, series by TheTVDB id."""
    key = external_key(ctx, "fanart")
    if not key:
        return []
    kind = "movie" if ctx.kind == "movie" else "show"
    ids = ctx.search_defaults()["ids"]
    ident = (ids.get("tmdb") or ids.get("imdb") or _external_id(ctx, tmdb, "imdb")) if kind == "movie" \
        else _external_id(ctx, tmdb, "tvdb")
    if not ident:
        return []
    try:
        posters = fanart_posters(key, kind, ident)
    except (requests.RequestException, ValueError):
        _source_failed("curation.fanart_posters")
        return []
    posters.sort(key=lambda p: (_language_rank(p.get("language"), ctx.language), -(p.get("likes") or 0)))
    return [{"id": "fanart:" + poster["id"], "source": "fanart.tv", "url": poster["url"],
             "preview": preview_url(ctx.server["id"], sources.fanart_preview(poster["url"])),
             "language": poster.get("language"), "width": 1000, "height": 1426, "provider": "Fanart"}
            for poster in posters]


def _server_posters(ctx):
    result = []
    if ctx.provider == "plex":
        try:
            posters = ctx.plex_item().posters()
        except Exception as exc:
            raise CurationError("media_curation.server_unreachable") from exc
        for poster in posters:
            key = str(getattr(poster, "ratingKey", "") or "")
            provider = str(getattr(poster, "provider", "") or "")
            if not key:
                continue
            result.append({"id": "plex:" + key, "source": provider or "Plex", "url": key,
                           "preview": preview_url(ctx.server["id"], getattr(poster, "thumb", None) or key),
                           "language": None, "width": None, "height": None,
                           "selected": bool(getattr(poster, "selected", False)),
                           "local": provider.lower() in ("", "local", "localmedia", "media")})
        return result
    data = ctx.adapter.request("GET", f"/Items/{ctx.media_id}/RemoteImages",
                               params={"Type": "Primary", "IncludeAllLanguages": "true", "Limit": 60}) or {}
    images = [image for image in data.get("Images") or [] if image.get("Url")]
    # TheMovieDb first: other sources (OMDb) often give old links that no longer answer.
    images.sort(key=lambda image: (_language_rank(image.get("Language"), ctx.language),
                                   str(image.get("ProviderName") or "") != "TheMovieDb",
                                   -(image.get("CommunityRating") or 0), -(image.get("VoteCount") or 0)))
    for image in images:
        width, height = image.get("Width"), image.get("Height")
        if width and height and width >= height:
            continue
        result.append({"id": "jf:" + str(image["Url"]), "source": image.get("ProviderName") or "Jellyfin",
                       "url": image["Url"], "provider": image.get("ProviderName") or "",
                       "preview": preview_url(ctx.server["id"], image.get("ThumbnailUrl") or image["Url"]),
                       "language": image.get("Language"), "width": width, "height": height})
    return result


def poster_candidates(ctx, tmdb=None):
    candidates = []
    if tmdb is not None:
        candidates += _tmdb_posters(ctx, tmdb)
    candidates += _fanart_posters(ctx, tmdb)
    # One list by language: a poster in the library language first, whoever has it (TMDb first when equal).
    candidates.sort(key=lambda candidate: _language_rank(candidate.get("language"), ctx.language))
    seen = {candidate["url"] for candidate in candidates}
    for candidate in _server_posters(ctx):
        if candidate["url"] not in seen:
            candidates.append(candidate)
            seen.add(candidate["url"])
    return candidates[:MAX_CANDIDATES]


def best_posters(candidates, language):
    """The posters an automatic correction may use, best first."""
    return [candidate for candidate in candidates
            if not candidate.get("local") and not candidate.get("selected")
            and (_language_rank(candidate.get("language"), language) <= 2 or candidate["id"].startswith("plex:"))]


def best_poster(candidates, language):
    found = best_posters(candidates, language)
    return found[0] if found else None


def apply_poster(ctx, candidate):
    try:
        if ctx.provider == "plex":
            item = ctx.plex_item()
            if candidate["id"].startswith("plex:"):
                poster = next((p for p in item.posters() if str(p.ratingKey) == candidate["url"]), None)
                if poster is None:
                    raise CurationError("media_curation.candidate_unavailable")
                item.setPoster(poster)
            else:
                item.uploadPoster(url=candidate["url"])
            item.lockPoster()
        else:
            _jellyfin_apply_poster(ctx, candidate)
    except CurationError:
        raise
    except Exception as exc:
        _log_failure(ctx, "curation.apply_poster", exc)
        raise CurationError("media_curation.server_refused") from exc


def _sleep(seconds):
    time.sleep(seconds)


def _log_failure(ctx, operation, exc):
    from core.error_reporting import log_handled_failure

    status = getattr(getattr(exc, "response", None), "status_code", None)
    log_handled_failure(operation, level="warning", library_id=int(ctx.library["id"]), http_status=int(status or 0))


def _jellyfin_poster_tag(ctx):
    return str((ctx.jellyfin_item().get("ImageTags") or {}).get("Primary") or "")


def _jellyfin_apply_poster(ctx, candidate):
    """Ask Jellyfin to download the poster, else send the image itself; checked both times."""
    before = _jellyfin_poster_tag(ctx)
    try:
        ctx.adapter.request("POST", f"/Items/{ctx.media_id}/RemoteImages/Download", params={
            "Type": "Primary", "ImageUrl": candidate["url"], "ProviderName": candidate.get("provider") or ""})
    except Exception as exc:
        _log_failure(ctx, "curation.apply_poster", exc)
    if _jellyfin_poster_tag(ctx) not in ("", before):
        return
    # The download can be refused or ignored (provider name, server settings): upload the image.
    http, base, headers = (getattr(ctx.adapter, name, None) for name in ("http", "base", "headers"))
    if http is None or not base:
        raise CurationError("media_curation.poster_not_applied")
    data, content_type = fetch_preview(candidate["url"], max_bytes=POSTER_UPLOAD_MAX_BYTES)
    response = http.request("POST", f"{base}/Items/{quote(ctx.media_id, safe='')}/Images/Primary",
                            headers={**(headers or {}), "Content-Type": content_type},
                            data=base64.b64encode(data), timeout=60)
    try:
        response.raise_for_status()
    finally:
        response.close()
    if _jellyfin_poster_tag(ctx) in ("", before):
        raise CurationError("media_curation.poster_not_applied")


# ---------------------------------------------------------------------------
# Matches
# ---------------------------------------------------------------------------

def _normal(value):
    text = unicodedata.normalize("NFKD", str(value or "").casefold())
    return re.sub(r"[^0-9a-z]+", " ", "".join(c for c in text if not unicodedata.combining(c))).strip()


def match_candidates(ctx, title=None, year=None):
    title = str(title or "").strip() or None
    year = str(year or "").strip() or None
    if year and not re.fullmatch(r"\d{4}", year):
        raise CurationError("media_curation.year_invalid")
    result = []
    defaults = ctx.search_defaults()
    # The search is made with the title and year, like "Identify" on the servers. Few people
    # write ids in their file names, and such an id can be wrong: it only confirms a result
    # found by title, or is tried on Plex when the title finds nothing.
    ids = defaults["ids"] if title is None or _normal(title) == _normal(defaults["title"]) else {}
    try:
        if ctx.provider == "plex":
            item = ctx.plex_item()
            matches = list(item.matches(title=title or defaults["title"] or item.title,
                                        year=year if year is not None else (defaults["year"] or ""),
                                        language=PLEX_LANGUAGES[ctx.language]) or [])
            by_id = False
            for key in ("tmdb", "imdb", "tvdb"):
                if ids.get(key) and not matches:
                    matches = list(item.matches(title=f"{key}-{ids[key]}", year="",
                                                language=PLEX_LANGUAGES[ctx.language]) or [])
                    by_id = bool(matches)
            for match in matches:
                guid = str(getattr(match, "guid", "") or "")
                if not guid:
                    continue
                result.append({"id": guid, "name": str(getattr(match, "name", "") or ""),
                               "year": getattr(match, "year", None), "score": getattr(match, "score", None),
                               "summary": str(_plex_attribute(match, "summary") or "")[:400],
                               "preview": preview_url(ctx.server["id"], _plex_attribute(match, "thumb")),
                               "by_id": by_id, "_match": match})
        else:
            body = {"SearchInfo": {"Name": title or defaults["title"],
                                   "Year": int(year) if year else defaults["year"],
                                   "MetadataLanguage": ctx.language, "MetadataCountryCode": ctx.country},
                    "ItemId": ctx.media_id, "IncludeDisabledProviders": False}
            path = "/Items/RemoteSearch/Movie" if ctx.kind == "movie" else "/Items/RemoteSearch/Series"
            rows = ctx.adapter.request("POST", path, data=body) or []
            for row in rows if isinstance(rows, list) else []:
                found = {k: v for k, v in sorted((row.get("ProviderIds") or {}).items()) if v}
                if not found:
                    continue
                known = {str(k).lower(): str(v).lower() for k, v in found.items()}
                by_id = any(known.get(key) == str(value).lower() for key, value in ids.items())
                result.append({"id": json.dumps(found, sort_keys=True), "by_id": by_id, "name": str(row.get("Name") or ""),
                               "year": row.get("ProductionYear"), "score": None,
                               "summary": str(row.get("Overview") or "")[:400],
                               "source": row.get("SearchProviderName"),
                               "preview": preview_url(ctx.server["id"], row.get("ImageUrl")), "_match": row})
    except CurationError:
        raise
    except Exception as exc:
        raise CurationError("media_curation.server_unreachable") from exc
    return result[:MAX_CANDIDATES]


def _plex_attribute(match, name):
    """plexapi's SearchResult keeps only guid, name, score and year: the poster and the summary
    that Plex sends with each proposal are read from the XML itself."""
    value = getattr(match, name, None)
    if value:
        return value
    data = getattr(match, "_data", None)
    return data.attrib.get(name) if data is not None and hasattr(data, "attrib") else None


def _same_title_year(candidate, defaults):
    if _normal(candidate.get("name")) != _normal(defaults["title"]):
        return False
    try:
        return not defaults["year"] or not candidate.get("year") or int(candidate["year"]) == int(defaults["year"])
    except (TypeError, ValueError):
        return False


def best_match(ctx, candidates):
    """Only an unambiguous proposal is applied automatically.

    The title and the year decide. An id written in the file name is rare and can be wrong:
    it only chooses between several proposals that already have the right title and year."""
    if not candidates:
        return None
    defaults = ctx.search_defaults()
    exact = [c for c in candidates if _same_title_year(c, defaults)]
    confirmed = [c for c in exact if c.get("by_id")]
    if len(confirmed) == 1:
        return confirmed[0]
    if ctx.provider == "plex":
        scored = sorted((c for c in candidates if isinstance(c.get("score"), int)), key=lambda c: -c["score"])
        if not scored or scored[0]["score"] < AUTO_MATCH_MIN_SCORE:
            return None
        if len(scored) > 1 and scored[1]["score"] >= scored[0]["score"]:
            return None
        return scored[0]
    return exact[0] if len(exact) == 1 else None


def _jellyfin_matched(ctx, wanted, seen=None):
    """The ids are saved and Jellyfin downloaded the metadata (a real title, a summary, genres…)."""
    item = ctx.jellyfin_item()
    current = {str(k).lower(): str(v).lower() for k, v in (item.get("ProviderIds") or {}).items() if v}
    has_ids = any(current.get(str(k).lower()) == str(v).lower() for k, v in wanted.items())
    if seen is not None:
        # What Jellyfin shows, for the correction log when the match fails.
        seen["reason"] = ", ".join(part for part, missing in (
            ("ids not saved", not has_ids), ("title still the file name", store.title_from_file_name(item.get("Name"))),
            ("no summary, genres or date", not (item.get("Overview") or item.get("Genres") or item.get("PremiereDate"))),
            ("locked fields: " + ",".join(map(str, item.get("LockedFields") or [])), bool(item.get("LockedFields"))),
        ) if missing) or None
    return has_ids and store.jellyfin_row(item, ctx.kind)["matched"]


def apply_match(ctx, candidate):
    """Apply a proposal; on Jellyfin the media must then have its metadata, else CurationError."""
    try:
        if ctx.provider == "plex":
            ctx.plex_item().fixMatch(searchResult=candidate["_match"])
            return {"locked": False}
        wanted = {k: v for k, v in (candidate["_match"].get("ProviderIds") or {}).items() if v}
        ctx.adapter.request("POST", f"/Items/RemoteSearch/Apply/{ctx.media_id}",
                            params={"ReplaceAllImages": "true"}, data=candidate["_match"])
        if _jellyfin_matched(ctx, wanted):
            return {"locked": False}
        # Jellyfin can keep the ids of the file name without downloading anything: write the
        # ids on the item, then ask for a full refresh and wait for the metadata.
        user_id = _jellyfin_admin_user(ctx)
        item = ctx.adapter.request("GET", f"/Users/{user_id}/Items/{ctx.media_id}")
        if not isinstance(item, dict) or str(item.get("Id")) != ctx.media_id:
            raise CurationError("media_curation.media_not_found")
        if item.get("LockData"):
            raise CurationError("media_curation.match_item_locked")
        item["ProviderIds"] = {**(item.get("ProviderIds") or {}), **wanted}
        ctx.adapter.request("POST", f"/Items/{ctx.media_id}", data=item)
        ctx.adapter.request("POST", f"/Items/{ctx.media_id}/Refresh", params={
            "MetadataRefreshMode": "FullRefresh", "ImageRefreshMode": "FullRefresh",
            "ReplaceAllMetadata": "true", "ReplaceAllImages": "true"})
        # The refresh runs in the background on the server.
        deadline = time.monotonic() + MATCH_REFRESH_WAIT
        seen = {}
        while True:
            if _jellyfin_matched(ctx, wanted, seen):
                return {"locked": False}
            if time.monotonic() >= deadline:
                raise CurationError("media_curation.match_no_metadata", seen.get("reason"))
            _sleep(MATCH_REFRESH_POLL)
    except CurationError:
        raise
    except Exception as exc:
        _log_failure(ctx, "curation.apply_match", exc)
        raise CurationError("media_curation.server_refused") from exc


# ---------------------------------------------------------------------------
# Content rating and metadata refresh
# ---------------------------------------------------------------------------

def _jellyfin_admin_user(ctx):
    users = ctx.adapter.request("GET", "/Users") or []
    for user in users if isinstance(users, list) else []:
        if (user.get("Policy") or {}).get("IsAdministrator") and user.get("Id"):
            return str(user["Id"])
    raise CurationError("media_curation.jellyfin_admin_required")


def apply_rating(ctx, value):
    value = str(value or "").strip()
    if not value or len(value) > 40 or any(ch in value for ch in "<>\r\n"):
        raise CurationError("media_curation.rating_invalid")
    try:
        if ctx.provider == "plex":
            ctx.plex_item().editContentRating(value, locked=True)
        else:
            # Jellyfin updates every field of the posted item: post the full item back.
            user_id = _jellyfin_admin_user(ctx)
            item = ctx.adapter.request("GET", f"/Users/{user_id}/Items/{ctx.media_id}")
            if not isinstance(item, dict) or str(item.get("Id")) != ctx.media_id:
                raise CurationError("media_curation.media_not_found")
            item["OfficialRating"] = value
            locked = list(item.get("LockedFields") or [])
            if "OfficialRating" not in locked:
                locked.append("OfficialRating")
            item["LockedFields"] = locked
            ctx.adapter.request("POST", f"/Items/{ctx.media_id}", data=item)
    except CurationError:
        raise
    except Exception as exc:
        raise CurationError("media_curation.server_refused") from exc


def refresh_metadata(ctx):
    try:
        if ctx.provider == "plex":
            ctx.plex_item().refresh()
        else:
            ctx.adapter.request("POST", f"/Items/{ctx.media_id}/Refresh", params={
                "MetadataRefreshMode": "FullRefresh", "ImageRefreshMode": "FullRefresh",
                "ReplaceAllMetadata": "false", "ReplaceAllImages": "false"})
    except Exception as exc:
        raise CurationError("media_curation.server_refused") from exc


# ---------------------------------------------------------------------------
# Automatic correction of one media
# ---------------------------------------------------------------------------

def auto_fix(ctx, issues, tmdb=None, fixes=store.AUTO_FIXES, origin="manual"):
    """Apply the unambiguous proposals for the given issues. Returns {issue: outcome}."""
    outcomes = {}
    if "match" in issues and "match" in fixes:
        outcomes["match"] = _attempt(ctx, "match", origin, lambda: _auto_match(ctx, tmdb))
    if "poster" in issues and "poster" in fixes:
        outcomes["poster"] = _attempt(ctx, "poster", origin, lambda: _auto_poster(ctx, tmdb))
    if "rating" in issues and "rating" in fixes:
        outcomes["rating"] = _attempt(ctx, "rating", origin, lambda: _auto_rating(ctx, tmdb))
    return outcomes


def _attempt(ctx, action, origin, run):
    try:
        detail = run()
    except CurationError as exc:
        detail = str(exc) + (f"|{exc.reason}" if exc.reason else "")
        if str(exc) in NOTHING_TO_APPLY:
            # Nothing exists to apply (no poster anywhere): not a failure of the server or of VODUM.
            store.record_action(ctx.db, ctx.library["id"], ctx.media_id, ctx.title, action, origin, "skipped", str(exc))
            return {"state": "skipped"}
        store.record_action(ctx.db, ctx.library["id"], ctx.media_id, ctx.title, action, origin, "error", detail)
        return {"state": "error", "error": str(exc)}
    if detail is None:
        store.record_action(ctx.db, ctx.library["id"], ctx.media_id, ctx.title, action, origin, "skipped")
        return {"state": "skipped"}
    store.record_action(ctx.db, ctx.library["id"], ctx.media_id, ctx.title, action, origin, "done", detail)
    return {"state": "done", "detail": detail}


def _auto_match(ctx, tmdb=None):
    candidate = best_match(ctx, match_candidates(ctx))
    if candidate is None and ctx.provider == "jellyfin" and tmdb is not None:
        candidate = tmdb_verified_match(ctx, tmdb)
    if candidate is None:
        return None
    apply_match(ctx, candidate)
    ctx._item = None
    return candidate["name"] + (f" ({candidate['year']})" if candidate.get("year") else "")


def _tmdb_year(data):
    text = str(data.get("release_date") or data.get("first_air_date") or "")[:4]
    return int(text) if text.isdigit() else None


def tmdb_verified_match(ctx, tmdb):
    """A TMDb entry whose title and year agree with the media, when Jellyfin's search found none.

    The TMDb search is made with the title and year; it must give one entry with the same title
    (or original title) and year. An id written in the file name only chooses between several."""
    defaults = ctx.search_defaults()
    wanted, year = _normal(defaults["title"]), defaults["year"]
    if not wanted:
        return None
    media = "movie" if ctx.kind == "movie" else "tv"

    def same_title(data):
        names = (data.get("title"), data.get("name"), data.get("original_title"), data.get("original_name"))
        return any(name and _normal(name) == wanted for name in names)

    def same_year(data):
        found = _tmdb_year(data)
        return not year or found is None or abs(found - int(year)) <= 1

    params = {"query": defaults["title"], "language": ctx.language}
    if year:
        params["year" if media == "movie" else "first_air_date_year"] = year
    results = [row for row in tmdb.get(f"/search/{media}", **params).get("results") or []
               if row.get("id") and same_title(row) and same_year(row)]
    if len(results) > 1:
        tmdb_id = str((defaults["ids"] or {}).get("tmdb") or "")
        results = [row for row in results if str(row["id"]) == tmdb_id]
    if len(results) != 1:
        return None
    found = results[0]
    name = str(found.get("title") or found.get("name") or defaults["title"])
    found_year = _tmdb_year(found)
    return {"id": json.dumps({"Tmdb": str(found["id"])}), "name": name, "year": found_year, "by_id": False,
            "_match": {"Name": name, "ProductionYear": found_year, "ProviderIds": {"Tmdb": str(found["id"])},
                       "SearchProviderName": "TheMovieDb"}}


def _auto_poster(ctx, tmdb):
    # An image link can be dead (HTTP 404): the next proposals are tried.
    error = None
    for candidate in best_posters(poster_candidates(ctx, tmdb), ctx.language)[:AUTO_POSTER_TRIES]:
        try:
            apply_poster(ctx, candidate)
        except CurationError as exc:
            if str(exc) not in ("media_curation.preview_unavailable", "media_curation.poster_not_applied"):
                raise
            error = exc
            continue
        return candidate["source"]
    if error is not None:
        # Every proposal tried is a dead link (often old OMDb links): nothing usable to apply.
        if str(error) == "media_curation.preview_unavailable":
            raise CurationError("media_curation.poster_links_dead", error.reason)
        raise error
    return None


def _auto_rating(ctx, tmdb):
    if tmdb is None:
        return None
    # Other countries are only proposed: the automatic fix keeps to the library country, the US and VODUM's languages.
    suggestions = [s for s in rating_suggestions(ctx, tmdb) if s["auto"]]
    if not suggestions:
        return None
    apply_rating(ctx, suggestions[0]["value"])
    return suggestions[0]["value"]


# ---------------------------------------------------------------------------
# Candidate image proxy
# ---------------------------------------------------------------------------

def _host(url):
    return (urlsplit(str(url or "")).hostname or "").lower()


def _allowed_image_url(url):
    parts = urlsplit(str(url or ""))
    return (parts.scheme == "https" and (parts.hostname or "").lower() in PREVIEW_HOSTS
            and not parts.username and not parts.port)


def fetch_preview(url, session=None, max_bytes=5 * 1024 * 1024):
    """Download a candidate preview from an allowed image host. Raises CurationError.

    A redirection is followed only toward another allowed image host (at most 3)."""
    if not _allowed_image_url(url):
        raise CurationError("media_curation.preview_refused")
    http = session or requests.Session()
    try:
        for _ in range(4):
            response = http.get(url, timeout=(5, 15), stream=True, allow_redirects=False)
            try:
                if response.status_code in (301, 302, 303, 307, 308):
                    target = urljoin(url, str(response.headers.get("Location") or ""))
                    if not _allowed_image_url(target):
                        raise CurationError("media_curation.preview_unavailable", f"HTTP {response.status_code} {_host(url)}")
                    url = target
                    continue
                content_type = str(response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                if response.status_code != 200:
                    raise CurationError("media_curation.preview_unavailable", f"HTTP {response.status_code} {_host(url)}")
                if not content_type.startswith("image/") or content_type == "image/svg+xml":
                    raise CurationError("media_curation.preview_unavailable", content_type or "no content type")
                content = b""
                for chunk in response.iter_content(65536):
                    content += chunk
                    if len(content) > max_bytes:
                        raise CurationError("media_curation.preview_unavailable", "too large")
                return content, content_type
            finally:
                response.close()
        raise CurationError("media_curation.preview_unavailable", "too many redirects")
    except requests.RequestException as exc:
        raise CurationError("media_curation.preview_unavailable", type(exc).__name__) from exc
    finally:
        if session is None:
            http.close()
