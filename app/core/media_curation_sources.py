"""OMDb and fanart.tv, the sources Curation asks after TMDb (keys in the External services modal).

OMDb gives the US content rating of a film or a series ("Rated"), from its IMDb id.
fanart.tv gives posters with their language: films by TMDb or IMDb id, series by TheTVDB id.
Both keys are free. A refused key raises ValueError; a network failure raises
requests.RequestException: the caller logs it and goes on without the source.
"""

from __future__ import annotations

import re
from urllib.parse import quote, urlsplit

import requests

OMDB_URL = "https://www.omdbapi.com/"
FANART_URL = "https://webservice.fanart.tv/v3/"
USER_AGENT = "VODUM-Curation/1.0 (https://github.com/Nexius2/VODUM)"
TIMEOUT = (5, 15)

# The US ratings OMDb writes that a server understands (MPA for films, TV Parental Guidelines).
# Anything else ("Not Rated", "Approved", "Passed", "X", "M"...) is ignored.
US_RATINGS = {rating.upper(): rating for rating in (
    "G", "PG", "PG-13", "R", "NC-17", "TV-Y", "TV-Y7", "TV-Y7-FV", "TV-G", "TV-PG", "TV-14", "TV-MA")}

_IMDB = re.compile(r"tt\d{5,12}")
_DIGITS = re.compile(r"\d{1,12}")
_FANART_FIELDS = {"movie": ("movies", "movieposter"), "show": ("tv", "tvposter")}


def _get(url, params, session):
    http = session or requests.Session()
    try:
        response = http.get(url, params=params, headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                            timeout=TIMEOUT, allow_redirects=False)
        return response.status_code, response
    finally:
        if session is None:
            http.close()


def omdb_rating(key, imdb_id, session=None):
    """The US rating OMDb knows for an IMDb id, written like TMDb writes it, or None."""
    imdb_id = str(imdb_id or "").strip().lower()
    if not key or not _IMDB.fullmatch(imdb_id):
        return None
    status, response = _get(OMDB_URL, {"apikey": key, "i": imdb_id}, session)
    if status == 401:
        # A valid key whose daily requests are spent also answers 401: it is not a wrong key.
        if "limit" in str(getattr(response, "text", "") or "").lower():
            raise requests.RequestException("OMDb request limit reached")
        raise ValueError("media_curation.omdb_key_invalid")
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or str(data.get("Response")) != "True":
        return None
    return US_RATINGS.get(str(data.get("Rated") or "").strip().upper())


def fanart_posters(key, kind, ident, session=None):
    """[{id, url, language, likes}] fanart.tv has for a film (TMDb or IMDb id) or a series (TheTVDB id)."""
    ident = str(ident or "").strip().lower()
    if not key or kind not in _FANART_FIELDS:
        return []
    if not (_DIGITS.fullmatch(ident) or (kind == "movie" and _IMDB.fullmatch(ident))):
        return []
    folder, field = _FANART_FIELDS[kind]
    status, response = _get(f"{FANART_URL}{folder}/{quote(ident)}", {"api_key": key}, session)
    if status == 404:
        return []
    if status in (401, 403):
        raise ValueError("media_curation.fanart_key_invalid")
    response.raise_for_status()
    data = response.json()
    result = []
    for poster in (data.get(field) if isinstance(data, dict) else None) or []:
        url = str((poster or {}).get("url") or "").strip()
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.hostname != "assets.fanart.tv" or not str(poster.get("id") or "").isdigit():
            continue
        try:
            likes = int(poster.get("likes") or 0)
        except (TypeError, ValueError):
            likes = 0
        result.append({"id": str(poster["id"]), "url": url, "language": str(poster.get("lang") or "").lower() or None,
                       "likes": likes})
    return result


def fanart_preview(url):
    """fanart.tv serves a small copy of each image under /preview/ instead of /fanart/."""
    return url.replace("https://assets.fanart.tv/fanart/", "https://assets.fanart.tv/preview/", 1)
