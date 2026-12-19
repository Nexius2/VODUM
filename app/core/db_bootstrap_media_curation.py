"""Library display language and media curation tables."""


def ensure_media_curation_schema(conn, cursor, *, ensure_column) -> None:
    # NULL = not chosen yet: collections keep their previous default language.
    ensure_column(cursor, "libraries", "display_language", "TEXT")
    from core.media_curation import SCHEMA
    conn.executescript(SCHEMA)
    ensure_column(cursor, "media_quality_libraries", "posters_checked", "INTEGER")
    ensure_column(cursor, "media_quality_libraries", "posters_total", "INTEGER")
    ensure_column(cursor, "media_quality_settings", "auto_limit", "INTEGER NOT NULL DEFAULT 500")
