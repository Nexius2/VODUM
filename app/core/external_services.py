"""Keys of the outside services that Collections and Curation read (the External services modal).

The keys stay where they always were (collection_settings, encrypted): this
module only gives them one place in the interface and a way to test them.
OMDb and fanart.tv sit in the same row, in their own columns.
An empty field keeps the saved key.
"""

from __future__ import annotations

import os

import requests

from core.collections_repository import collection_settings, save_collection_settings
from secret_store import encrypt_secret

TMDB_TEST_URL = "https://api.themoviedb.org/3/configuration"
MYANIMELIST_TEST_URL = "https://api.myanimelist.net/v2/anime/ranking"
OMDB_TEST_URL = "https://www.omdbapi.com/"
FANART_TEST_URL = "https://webservice.fanart.tv/v3/movies/603"
USER_AGENT = "VODUM/1.0 (https://github.com/Nexius2/VODUM)"
SERVICES = ("tmdb", "myanimelist", "omdb", "fanart")
FORM_FIELDS = {"tmdb": "external_tmdb_api_key", "myanimelist": "external_myanimelist_client_id",
               "omdb": "external_omdb_api_key", "fanart": "external_fanart_api_key"}
COLUMNS = {"tmdb": "secret_tmdb", "myanimelist": "secret_myanimelist", "omdb": "secret_omdb", "fanart": "secret_fanart"}
# Keys that Collections does not handle: saved here, in their own column.
OWN_KEYS = ("omdb", "fanart")


def _valid_key(key):
    return len(key) <= 1024 and not any(c.isspace() or not c.isascii() or not c.isprintable() for c in key)


def services_status(db):
    """{service: {configured, from_environment}} plus the legacy TMDb key conflict."""
    settings = collection_settings(db)
    row = db.query_one("SELECT secret_tmdb,secret_omdb,secret_fanart FROM collection_settings WHERE id=1")
    tmdb_saved = bool(row and row["secret_tmdb"])
    status = {
        "tmdb": {"configured": settings["has_tmdb_key"],
                 "from_environment": not tmdb_saved and bool(os.environ.get("TMDB_API_KEY"))},
        "myanimelist": {"configured": settings["has_myanimelist_key"], "from_environment": False},
        "legacy_key_conflict": settings["legacy_key_conflict"],
    }
    for service in OWN_KEYS:
        status[service] = {"configured": bool(row and row[COLUMNS[service]]), "from_environment": False}
    return status


def save_keys(db, form):
    """Save the typed keys; an empty field keeps the saved key. Raises ValueError (translation key)."""
    values = {service: str(form.get(field) or "").strip() for service, field in FORM_FIELDS.items()}
    if not any(values.values()):
        return False
    # Every key is checked before anything is written.
    for service in OWN_KEYS:
        if not _valid_key(values[service]):
            raise ValueError("external_services.invalid_key")
    encrypted = {service: encrypt_secret(values[service]) for service in OWN_KEYS if values[service]}
    if values["tmdb"] or values["myanimelist"]:
        save_collection_settings(db, {"tmdb_api_key": values["tmdb"], "myanimelist_client_id": values["myanimelist"]})
    if encrypted:
        with db.transaction() as cur:
            for service, secret in encrypted.items():
                cur.execute(f"UPDATE collection_settings SET {COLUMNS[service]}=? WHERE id=1", (secret,))
    return True


def saved_key(db, service):
    from secret_store import decrypt_secret
    column = COLUMNS[service]
    row = db.query_one(f"SELECT {column} FROM collection_settings WHERE id=1")
    if row and row[column]:
        return str(decrypt_secret(row[column]) or "").strip()
    return str(os.environ.get("TMDB_API_KEY") or "").strip() if service == "tmdb" else ""


def test_key(service, key, session=None):
    """'ok', 'invalid', 'missing' or 'unavailable' for one key."""
    key = str(key or "").strip()
    if service not in SERVICES:
        raise ValueError("external_services.unknown")
    if not key:
        return "missing"
    if not _valid_key(key):
        return "invalid"
    http = session or requests.Session()
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    try:
        if service == "tmdb":
            params = {}
            if "." in key:
                headers["Authorization"] = "Bearer " + key
            else:
                params["api_key"] = key
            response = http.get(TMDB_TEST_URL, params=params, headers=headers, timeout=(5, 15), allow_redirects=False)
        elif service == "myanimelist":
            headers["X-MAL-CLIENT-ID"] = key
            response = http.get(MYANIMELIST_TEST_URL, params={"ranking_type": "all", "limit": 1}, headers=headers,
                                timeout=(5, 15), allow_redirects=False)
        elif service == "omdb":
            response = http.get(OMDB_TEST_URL, params={"apikey": key, "i": "tt0111161"}, headers=headers,
                                timeout=(5, 15), allow_redirects=False)
            # A valid key whose 1,000 daily requests are spent also answers 401.
            if response.status_code == 401 and "limit" in response.text.lower():
                return "unavailable"
        else:
            response = http.get(FANART_TEST_URL, params={"api_key": key}, headers=headers,
                                timeout=(5, 15), allow_redirects=False)
    except requests.RequestException:
        return "unavailable"
    finally:
        if session is None:
            http.close()
    if response.status_code == 200:
        return "ok"
    if response.status_code in (400, 401, 403):
        return "invalid"
    return "unavailable"
