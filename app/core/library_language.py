"""Display language of a library: the language used to talk to its audience.

It is the default language of the collections created on the library and of
the metadata proposed by the media curation tool (posters, ratings, matches).
"""

from __future__ import annotations

LANGUAGES = ("fr", "en", "de", "es", "it")
LANGUAGE_NAMES = {"fr": "Français", "en": "English", "de": "Deutsch", "es": "Español", "it": "Italiano"}
# Country used for content ratings and the metadata country of the server.
LANGUAGE_COUNTRIES = {"fr": "FR", "en": "US", "de": "DE", "es": "ES", "it": "IT"}
PLEX_LANGUAGES = {"fr": "fr-FR", "en": "en-US", "de": "de-DE", "es": "es-ES", "it": "it-IT"}


class LibraryLanguageError(Exception):
    """An invalid request; the message is a translation key."""


def normalize_language(value) -> str | None:
    """A supported language code, None for "not set"; raises on anything else."""
    code = str(value or "").strip().lower()
    if not code:
        return None
    if code not in LANGUAGES:
        raise LibraryLanguageError("library_language_invalid")
    return code


def library_language(db, library_id) -> str | None:
    row = db.query_one("SELECT display_language FROM libraries WHERE id = ?", (library_id,))
    value = row["display_language"] if row else None
    return value if value in LANGUAGES else None


def set_display_language(db, library_id, value) -> str | None:
    language = normalize_language(value)
    row = db.query_one("SELECT id FROM libraries WHERE id = ?", (library_id,))
    if not row:
        raise LibraryLanguageError("library_language_not_found")
    db.execute("UPDATE libraries SET display_language = ? WHERE id = ?", (language, library_id))
    return language


def apply_language_on_server(db, library_id) -> str:
    """Write the saved display language to the library settings of its server."""
    from core.server_configuration_writer import WriteError, apply_library_language

    row = db.query_one(
        """SELECT l.section_id, l.display_language, s.id, s.name, s.type, s.url, s.local_url,
                  s.public_url, s.token, s.server_identifier, s.settings_json
           FROM libraries l JOIN servers s ON s.id = l.server_id WHERE l.id = ?""",
        (library_id,),
    )
    if not row:
        raise LibraryLanguageError("library_language_not_found")
    server = dict(row)
    language = server.get("display_language")
    if language not in LANGUAGES:
        raise LibraryLanguageError("library_language_invalid")
    try:
        apply_library_language(server, server.get("section_id"), language,
                               LANGUAGE_COUNTRIES[language], PLEX_LANGUAGES[language])
    except WriteError as exc:
        raise LibraryLanguageError(str(exc)) from None
    return str(server.get("type") or "").strip().lower()
