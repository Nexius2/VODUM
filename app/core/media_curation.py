"""Media curation: find films and series that need care on Plex and Jellyfin.

The analysis task reads each movie/series library once, keeps only the media
with at least one issue, and never writes to a server. Corrections are done
by core.media_curation_actions, one media at a time.

Issues are open-ended rows (library_id, media_id, issue, detail), so a new check
only adds a new issue code: the page filters are built from ISSUES.
"""

from __future__ import annotations

import json
import logging
import re
import struct
import time
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS media_quality_libraries (
 library_id INTEGER PRIMARY KEY REFERENCES libraries(id) ON DELETE CASCADE,
 state TEXT NOT NULL DEFAULT 'pending', analyzed_at TEXT, duration_seconds REAL,
 media_count INTEGER NOT NULL DEFAULT 0, last_error TEXT, posters_checked INTEGER, posters_total INTEGER);
CREATE TABLE IF NOT EXISTS media_quality_items (
 library_id INTEGER NOT NULL REFERENCES libraries(id) ON DELETE CASCADE,
 media_id TEXT NOT NULL, media_type TEXT NOT NULL, title TEXT NOT NULL, original_title TEXT,
 year INTEGER, tmdb TEXT, imdb TEXT, tvdb TEXT, content_rating TEXT, thumb TEXT,
 data_json TEXT NOT NULL DEFAULT '{}', checked_at TEXT NOT NULL,
 PRIMARY KEY(library_id, media_id));
CREATE TABLE IF NOT EXISTS media_quality_issues (
 library_id INTEGER NOT NULL REFERENCES libraries(id) ON DELETE CASCADE,
 media_id TEXT NOT NULL, issue TEXT NOT NULL, detail TEXT,
 PRIMARY KEY(library_id, media_id, issue));
CREATE INDEX IF NOT EXISTS idx_media_quality_issues_issue ON media_quality_issues(issue, library_id);
CREATE TABLE IF NOT EXISTS media_quality_ignored (
 library_id INTEGER NOT NULL REFERENCES libraries(id) ON DELETE CASCADE,
 media_id TEXT NOT NULL, title TEXT NOT NULL, year INTEGER, media_type TEXT,
 ignored_at TEXT NOT NULL, PRIMARY KEY(library_id, media_id));
CREATE TABLE IF NOT EXISTS media_quality_settings (
 id INTEGER PRIMARY KEY CHECK(id = 1),
 auto_poster INTEGER NOT NULL DEFAULT 0, auto_rating INTEGER NOT NULL DEFAULT 0,
 auto_match INTEGER NOT NULL DEFAULT 0);
INSERT OR IGNORE INTO media_quality_settings(id) VALUES(1);
CREATE TABLE IF NOT EXISTS media_quality_posters (
 library_id INTEGER NOT NULL REFERENCES libraries(id) ON DELETE CASCADE, media_id TEXT NOT NULL,
 thumb TEXT NOT NULL, ratio REAL, PRIMARY KEY(library_id, media_id));
CREATE TABLE IF NOT EXISTS media_quality_jobs (
 id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
 total INTEGER NOT NULL DEFAULT 0, done INTEGER NOT NULL DEFAULT 0, corrected INTEGER NOT NULL DEFAULT 0,
 failed INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, finished_at TEXT,
 dismissed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS media_quality_job_items (
 job_id INTEGER NOT NULL REFERENCES media_quality_jobs(id) ON DELETE CASCADE,
 position INTEGER NOT NULL, library_id INTEGER NOT NULL, media_id TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'pending', PRIMARY KEY(job_id, position));
"""

# Display order of the filters. A new check only needs a code here, its
# translations (media_curation.issue.<code>) and a rule in detect_issues().
ISSUES = ("poster", "rating", "match", "duplicate")
AUTO_FIXES = ("poster", "rating", "match")

MOVIE_TYPES = ("movie", "movies", "film", "films")
SHOW_TYPES = ("show", "shows", "series", "tvshow", "tvshows")
EMPTY_RATINGS = {"", "none", "not rated", "nr", "n/a", "unrated"}
KNOWN_PLEX_GUIDS = ("plex://movie/", "plex://show/", "imdb://", "tmdb://", "tvdb://",
                    "com.plexapp.agents.imdb://", "com.plexapp.agents.themoviedb://",
                    "com.plexapp.agents.thetvdb://")


def stamp(value=None) -> str:
    return (value or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M:%S")


def media_kind(library_type) -> str | None:
    value = str(library_type or "").strip().lower()
    if value in MOVIE_TYPES:
        return "movie"
    if value in SHOW_TYPES:
        return "show"
    return None


# ---------------------------------------------------------------------------
# Detection (pure functions, no I/O)
# ---------------------------------------------------------------------------

def plex_is_matched(guids) -> bool:
    """A Plex item is matched when one of its GUIDs names a metadata agent."""
    for value in guids or ():
        text = str(value or "").strip()
        lowered = text.lower()
        prefix = next((p for p in KNOWN_PLEX_GUIDS if lowered.startswith(p)), None)
        if prefix and text[len(prefix):].split("?", 1)[0].strip("/"):
            return True
    return False


def title_from_file_name(title) -> bool:
    """A title that still holds an id tag of the file name ({tmdb-…}): the server never read its metadata."""
    return bool(_NAME_TAG.search(str(title or "")))


def jellyfin_is_matched(item, ids) -> bool:
    """Jellyfin reads ids from the file name ({tmdb-…}) even when it never gets the metadata:
    a matched media also has some metadata from its provider. Its title can stay the file
    name (Jellyfin keeps it in some cases), so the title alone does not decide."""
    if not any(ids.values()):
        return False
    return bool(_text(item.get("Overview")) or item.get("Genres") or item.get("PremiereDate")
                or item.get("CommunityRating") is not None)


def detect_issues(row) -> dict:
    """{issue: detail} for one normalized media row (duplicates excluded)."""
    issues = {}
    if not row.get("has_poster"):
        issues["poster"] = "missing"
    elif row.get("poster_ratio") is not None and row["poster_ratio"] >= 1.0:
        issues["poster"] = "landscape"
    if str(row.get("content_rating") or "").strip().lower() in EMPTY_RATINGS:
        issues["rating"] = "missing"
    if not row.get("matched"):
        issues["match"] = "unmatched"
    if int(row.get("versions") or 1) > 1:
        issues["duplicate"] = "versions"
    return issues


def detect_duplicates(rows) -> dict:
    """{media_id: [other media_id, ...]} for media sharing an external ID."""
    groups = {}
    for row in rows:
        for provider in ("tmdb", "imdb", "tvdb"):
            value = str(row.get(provider) or "").strip()
            if value:
                groups.setdefault((provider, value), set()).add(str(row["id"]))
    result = {}
    for members in groups.values():
        if len(members) < 2:
            continue
        for media_id in members:
            result.setdefault(media_id, set()).update(members - {media_id})
    return {media_id: sorted(others) for media_id, others in result.items()}


# ---------------------------------------------------------------------------
# Reading a library (one paginated listing, as the collections inventory)
# ---------------------------------------------------------------------------

_NAME_TAG = re.compile(r"[\[{(]\s*(tmdb|tmdbid|imdb|imdbid|tvdb|tvdbid)\s*[-=:]\s*([^\]})]*)[\]})]", re.I)
_NAME_YEAR = re.compile(r"[(\[]\s*((?:19|20)\d{2})\s*[)\]]")


def parse_title(raw):
    """Split a title left as a file name ("Name (2016) - {tmdb-123}") into title, year and ids."""
    text = str(raw or "")
    ids = {}
    for name, value in _NAME_TAG.findall(text):
        key = name.lower().replace("id", "")
        value = value.strip()
        if key == "imdb" and re.fullmatch(r"tt\d{5,}", value, re.I):
            ids.setdefault("imdb", value.lower())
        elif key in ("tmdb", "tvdb") and value.isdigit():
            ids.setdefault(key, value)
    text = _NAME_TAG.sub(" ", text)
    found = _NAME_YEAR.search(text)
    year = int(found.group(1)) if found else None
    text = _NAME_YEAR.sub(" ", text)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"(\s*[-_.,]\s*)+$", "", text).strip(" -_.")
    text = re.sub(r"(\s+-\s+)+", " - ", text)
    return {"title": text or str(raw or "").strip(), "year": year, "ids": ids}


def search_defaults(stored):
    """Title, year and ids to search a stored media with; a title left as a file name is cleaned."""
    stored = dict(stored) if stored else {}
    parsed = parse_title(stored.get("title") or "")
    # The ids known by the server come first; an id written in the file name is only a hint.
    ids = {key: str(stored[key]) for key in ("tmdb", "imdb", "tvdb") if stored.get(key)}
    for key, value in parsed["ids"].items():
        ids.setdefault(key, value)
    return {"title": parsed["title"], "year": parsed["year"] or stored.get("year"), "ids": ids}


def _text(value):
    value = str(value or "").strip()
    return value or None


def _year(value):
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


# A copy of the editor fields, so that Media > Curation opens the editor at once. The
# editor still reads the server before saving: this copy is only shown meanwhile.
META_SUMMARY_MAX = 4000


def _meta_date(value):
    text = str(getattr(value, "isoformat", lambda: value)() if value is not None else "")[:10]
    return text if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) else None


def _meta_summary(value):
    text = _text(value)
    return text[:META_SUMMARY_MAX] if text else None


def plex_row(item, kind):
    """One normalized row from a Plex listing or metadata item (its XML is already loaded)."""
    from core.collections_media import plex_snapshot_ids

    fields = vars(item)
    data = fields.get("_data")
    attr = (lambda name: data.get(name)) if data is not None else (lambda name: fields.get(name))
    guids = [attr("guid")]
    if data is not None:
        guids += [node.get("id") for node in data.findall("Guid")]
    media = data.findall("Media") if data is not None else []
    files = [part.get("file") for node in media for part in node.findall("Part") if part.get("file")]
    ids = plex_snapshot_ids(item)
    thumb = _text(attr("thumb"))
    return {
        "id": str(item.ratingKey), "type": kind, "title": str(item.title or ""),
        "original_title": _text(attr("originalTitle")), "year": _year(attr("year")),
        "tmdb": _text(ids.get("tmdb")), "imdb": _text(ids.get("imdb")), "tvdb": _text(ids.get("tvdb")),
        "content_rating": _text(attr("contentRating")), "thumb": thumb, "has_poster": bool(thumb),
        "poster_ratio": None, "matched": plex_is_matched(guids), "versions": len(media) or 1,
        "files": files[:10], "guid": _text(attr("guid")),
        "meta": {"sort_title": _text(attr("titleSort")), "release_date": _meta_date(attr("originallyAvailableAt")),
                 "summary": _meta_summary(attr("summary")), "tagline": _text(attr("tagline")),
                 "studio": _text(attr("studio")),
                 "genres": [g.get("tag") for g in data.findall("Genre") if g.get("tag")] if data is not None else []},
    }


def jellyfin_row(item, kind):
    providers = {str(k).lower(): v for k, v in (item.get("ProviderIds") or {}).items()}
    ids = {provider: _text(providers.get(provider)) for provider in ("tmdb", "imdb", "tvdb")}
    has_poster = bool((item.get("ImageTags") or {}).get("Primary"))
    ratio = item.get("PrimaryImageAspectRatio")
    return {
        "id": str(item["Id"]), "type": kind, "title": str(item.get("Name") or ""),
        "original_title": _text(item.get("OriginalTitle")), "year": _year(item.get("ProductionYear")),
        **ids, "content_rating": _text(item.get("OfficialRating")), "thumb": None,
        "has_poster": has_poster,
        "poster_ratio": float(ratio) if has_poster and isinstance(ratio, (int, float)) else None,
        "matched": jellyfin_is_matched(item, ids), "versions": int(item.get("MediaSourceCount") or 1),
        "files": [item["Path"]] if item.get("Path") else [], "guid": None,
        "meta": {"release_date": _meta_date(item.get("PremiereDate")), "summary": _meta_summary(item.get("Overview")),
                 "genres": [str(g) for g in item.get("Genres") or [] if str(g or "").strip()]},
    }


def plex_rows(adapter, kind):
    items = adapter.section.all(includeGuids=1, container_size=1000)
    expected = getattr(items, "totalSize", None)
    if isinstance(expected, int) and expected != len(items):
        raise ValueError("media_curation.read_incomplete")
    rows = []
    for item in items:
        adapter.heartbeat()
        rows.append(plex_row(item, kind))
    return rows


# Overview and Genres tell a media that got its metadata from one that only has ids from its file name.
JELLYFIN_FIELDS = ("ProviderIds,OriginalTitle,ProductionYear,OfficialRating,PrimaryImageAspectRatio,"
                   "MediaSourceCount,Path,Overview,Genres")


def jellyfin_rows(adapter, kind):
    items = adapter._items({
        "ParentId": adapter.section_id, "Recursive": "true",
        "IncludeItemTypes": "Movie" if kind == "movie" else "Series",
        "Fields": JELLYFIN_FIELDS,
        "EnableImageTypes": "Primary",
    })
    rows = []
    for item in items:
        adapter.heartbeat()
        rows.append(jellyfin_row(item, kind))
    return rows


# Plex always shows an image, even a frame of the video when it has no poster: the only way to
# see it is the image shape, read from the first bytes of each poster (like MediaCurator).
# These image reads use their own connections (POSTER_CHECK_WORKERS at a time) instead of the
# one request per second of the metadata calls; results are cached by image.
POSTER_CHECK_SECONDS = 25 * 60
POSTER_CHECK_MAX_FAILURES = 20
POSTER_CHECK_WORKERS = 8
POSTER_HEAD_BYTES = 65536
POSTER_MAX_BYTES = 16 * 1024 * 1024


def image_size(data):
    """(width, height) of a JPEG, PNG or WebP image from its first bytes, else None."""
    data = bytes(data or b"")
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        return struct.unpack(">II", data[16:24])
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
        chunk = data[12:16]
        if chunk == b"VP8X":
            return 1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little")
        if chunk == b"VP8 ":
            width, height = struct.unpack("<HH", data[26:30])
            return width & 0x3FFF, height & 0x3FFF
        if chunk == b"VP8L":
            bits = int.from_bytes(data[21:25], "little")
            return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        return None
    if data[:2] != b"\xff\xd8":
        return None
    index = 2
    while index + 9 < len(data):
        if data[index] != 0xFF:
            index += 1
            continue
        marker = data[index + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7 or marker == 0xFF:
            index += 1 if marker == 0xFF else 2
            continue
        length = struct.unpack(">H", data[index + 2:index + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack(">HH", data[index + 5:index + 9])
            return width, height
        index += 2 + length
    return None


class PlexPosterProbe:
    """Reads the first bytes of Plex posters to get their shape."""

    def __init__(self, server, base_url, token):
        import threading

        self.server = server
        self.base_url = str(base_url or "").rstrip("/")
        self.token = token
        self.local = threading.local()
        self.sessions = []
        self.lock = threading.Lock()

    @property
    def session(self):
        session = getattr(self.local, "session", None)
        if session is None:
            from core.http_security import plex_server_http_session

            session = self.local.session = plex_server_http_session(self.server)
            with self.lock:
                self.sessions.append(session)
        return session

    def __call__(self, thumb):
        thumb = str(thumb or "")
        if not thumb.startswith("/") or thumb.startswith("//"):
            return None
        size = self._read_size(thumb, POSTER_HEAD_BYTES)
        if size is None:
            # A few images keep their size after large metadata: read the whole image then.
            size = self._read_size(thumb, POSTER_MAX_BYTES)
        return round(size[0] / size[1], 4) if size and size[1] else None

    def _read_size(self, thumb, limit):
        head = b""
        headers = {"X-Plex-Token": self.token}
        if limit == POSTER_HEAD_BYTES:
            headers["Range"] = f"bytes=0-{limit - 1}"
        with self.session.get(self.base_url + thumb, headers=headers, timeout=20, stream=True,
                              allow_redirects=False) as response:
            response.raise_for_status()
            for chunk in response.iter_content(65536 if limit > POSTER_HEAD_BYTES else 8192):
                head += chunk
                size = image_size(head)
                if size or len(head) >= limit:
                    return size
        return image_size(head)

    def close(self):
        with self.lock:
            for session in self.sessions:
                session.close()
            self.sessions.clear()


def measure_plex_poster(adapter, thumb):
    probe = getattr(adapter, "_poster_probe", None)
    if probe is None:
        probe = adapter._poster_probe = PlexPosterProbe(adapter.server_row, adapter.plex._baseurl, adapter.plex._token)
    return probe(thumb)


def _save_poster_ratios(db, library_id, entries):
    if entries:
        with db.transaction() as cur:
            cur.executemany(
                """INSERT INTO media_quality_posters(library_id, media_id, thumb, ratio) VALUES(?,?,?,?)
                   ON CONFLICT(library_id, media_id) DO UPDATE SET thumb=excluded.thumb, ratio=excluded.ratio""",
                [(library_id, media_id, thumb, ratio) for media_id, (thumb, ratio) in entries.items()])


def plex_poster_ratios(db, adapter, library_id, rows, heartbeat=lambda: None, budget=POSTER_CHECK_SECONDS,
                       replace=True, measure=measure_plex_poster, workers=POSTER_CHECK_WORKERS):
    """Give each Plex row its poster ratio, from the cache or measured while the budget lasts."""
    from concurrent.futures import ThreadPoolExecutor

    cached = {str(row["media_id"]): (row["thumb"], row["ratio"]) for row in db.query(
        "SELECT media_id, thumb, ratio FROM media_quality_posters WHERE library_id = ?", (library_id,))}
    deadline = time.monotonic() + budget
    fresh, todo, total = {}, [], 0
    for row in rows:
        thumb = row.get("thumb")
        if not thumb:
            continue
        total += 1
        known = cached.get(str(row["id"]))
        if known and known[0] == thumb and known[1] is not None:
            row["poster_ratio"] = known[1]
            fresh[str(row["id"])] = known
        else:
            todo.append(row)
    if replace:
        with db.transaction() as cur:
            cur.execute("DELETE FROM media_quality_posters WHERE library_id = ?", (library_id,))
        _save_poster_ratios(db, library_id, fresh)

    def probe(row):
        try:
            return row, measure(adapter, row["thumb"]), True
        except Exception:
            return row, None, False

    chunk = max(1, workers) * 8
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for index in range(0, len(todo), chunk):
            if time.monotonic() >= deadline:
                break
            heartbeat()
            measured, failed = {}, 0
            for row, ratio, ok in pool.map(probe, todo[index:index + chunk]):
                if not ok:
                    failed += 1
                    continue
                row["poster_ratio"] = ratio
                measured[str(row["id"])] = (row["thumb"], ratio)
            # Saved as it goes: an analysis stopped early keeps what was already checked.
            _save_poster_ratios(db, library_id, measured)
            fresh.update(measured)
            if failed == len(todo[index:index + chunk]) and failed >= POSTER_CHECK_MAX_FAILURES:
                break
    return {"posters_checked": len(fresh), "posters_total": total}


def read_library(server, library, adapter_factory=None, heartbeat=lambda: None, db=None, stats=None):
    from core.collections_media import media_adapter

    kind = media_kind(library.get("type"))
    if kind is None:
        raise ValueError("media_curation.unsupported_library")
    adapter = (adapter_factory or media_adapter)(server, library)
    adapter.heartbeat = heartbeat
    adapter.server_row = server
    try:
        provider = str(server.get("type") or "").strip().lower()
        if provider != "plex":
            return jellyfin_rows(adapter, kind)
        rows = plex_rows(adapter, kind)
        if db is not None:
            result = plex_poster_ratios(db, adapter, library["id"], rows, heartbeat=heartbeat)
            if stats is not None:
                stats.update(result)
        return rows
    finally:
        probe = getattr(adapter, "_poster_probe", None)
        if probe is not None:
            probe.close()
        adapter.close()


def analyze_rows(rows):
    """[(row, {issue: detail})] for the media that have at least one issue."""
    duplicates = detect_duplicates(rows)
    result = []
    for row in rows:
        issues = detect_issues(row)
        others = duplicates.get(str(row["id"]))
        if others:
            issues["duplicate"] = json.dumps(others)
        if issues:
            result.append((row, issues))
    return result


def _row_payload(row):
    return json.dumps({key: row.get(key) for key in ("files", "versions", "poster_ratio", "guid", "meta")},
                      ensure_ascii=False)


def store_library_analysis(db, library_id, rows, duration):
    """Replace the stored issues of one library by a complete analysis."""
    now = stamp()
    found = analyze_rows(rows)
    with db.transaction() as cur:
        cur.execute("DELETE FROM media_quality_issues WHERE library_id = ?", (library_id,))
        cur.execute("DELETE FROM media_quality_items WHERE library_id = ?", (library_id,))
        for row, issues in found:
            cur.execute(
                """INSERT INTO media_quality_items(library_id, media_id, media_type, title, original_title, year,
                       tmdb, imdb, tvdb, content_rating, thumb, data_json, checked_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (library_id, str(row["id"]), row["type"], row["title"] or "?", row.get("original_title"),
                 row.get("year"), row.get("tmdb"), row.get("imdb"), row.get("tvdb"),
                 row.get("content_rating"), row.get("thumb"), _row_payload(row), now))
            cur.executemany(
                "INSERT INTO media_quality_issues(library_id, media_id, issue, detail) VALUES(?,?,?,?)",
                [(library_id, str(row["id"]), issue, detail) for issue, detail in issues.items()])
        # Ignored media that left the library are no longer listed.
        ids = {str(row["id"]) for row in rows}
        for ignored in cur.execute("SELECT media_id FROM media_quality_ignored WHERE library_id = ?",
                                   (library_id,)).fetchall():
            if ignored["media_id"] not in ids:
                cur.execute("DELETE FROM media_quality_ignored WHERE library_id = ? AND media_id = ?",
                            (library_id, ignored["media_id"]))
        cur.execute(
            """INSERT INTO media_quality_libraries(library_id, state, analyzed_at, duration_seconds, media_count, last_error)
               VALUES(?, 'ready', ?, ?, ?, NULL)
               ON CONFLICT(library_id) DO UPDATE SET state='ready', analyzed_at=excluded.analyzed_at,
                   duration_seconds=excluded.duration_seconds, media_count=excluded.media_count, last_error=NULL""",
            (library_id, now, duration, len(rows)))
    return len(found)


def store_single_media(db, library_id, row, keep_duplicate=True):
    """Re-check one media after a correction, without a library scan."""
    issues = detect_issues(row)
    previous = db.query_one(
        "SELECT detail FROM media_quality_issues WHERE library_id=? AND media_id=? AND issue='duplicate'",
        (library_id, str(row["id"])))
    if keep_duplicate and previous and "duplicate" not in issues:
        issues["duplicate"] = previous["detail"]
    with db.transaction() as cur:
        cur.execute("DELETE FROM media_quality_issues WHERE library_id=? AND media_id=?", (library_id, str(row["id"])))
        cur.execute("DELETE FROM media_quality_items WHERE library_id=? AND media_id=?", (library_id, str(row["id"])))
        if issues:
            cur.execute(
                """INSERT INTO media_quality_items(library_id, media_id, media_type, title, original_title, year,
                       tmdb, imdb, tvdb, content_rating, thumb, data_json, checked_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (library_id, str(row["id"]), row["type"], row["title"] or "?", row.get("original_title"),
                 row.get("year"), row.get("tmdb"), row.get("imdb"), row.get("tvdb"),
                 row.get("content_rating"), row.get("thumb"), _row_payload(row), stamp()))
            cur.executemany(
                "INSERT INTO media_quality_issues(library_id, media_id, issue, detail) VALUES(?,?,?,?)",
                [(library_id, str(row["id"]), issue, detail) for issue, detail in issues.items()])
    return issues


def forget_media(db, library_id, media_id):
    """A media deleted from its server leaves every Curation list."""
    with db.transaction() as cur:
        for table in ("media_quality_issues", "media_quality_items", "media_quality_posters", "media_quality_ignored"):
            cur.execute(f"DELETE FROM {table} WHERE library_id=? AND media_id=?", (library_id, str(media_id)))


def mark_library_failed(db, library_id, error):
    db.execute(
        """INSERT INTO media_quality_libraries(library_id, state, analyzed_at, last_error) VALUES(?, 'error', ?, ?)
           ON CONFLICT(library_id) DO UPDATE SET state='error', analyzed_at=excluded.analyzed_at, last_error=excluded.last_error""",
        (library_id, stamp(), str(error)[:200]))


def analyze_library(db, server, library, adapter_factory=None, heartbeat=lambda: None):
    started = time.monotonic()
    posters = {}
    rows = read_library(server, library, adapter_factory=adapter_factory, heartbeat=heartbeat, db=db, stats=posters)
    ids = [str(row["id"]) for row in rows]
    if len(set(ids)) != len(ids):
        raise ValueError("media_curation.read_incomplete")
    found = store_library_analysis(db, library["id"], rows, round(time.monotonic() - started, 3))
    if posters:
        db.execute("UPDATE media_quality_libraries SET posters_checked = ?, posters_total = ? WHERE library_id = ?",
                   (posters["posters_checked"], posters["posters_total"], library["id"]))
    return {"library_id": library["id"], "media_count": len(rows), "issues": found, **posters}


# ---------------------------------------------------------------------------
# Page queries
# ---------------------------------------------------------------------------

LIBRARIES_SQL = """
    SELECT l.id, l.name, l.type, l.section_id, l.display_language, l.server_id, s.name AS server_name,
           LOWER(TRIM(s.type)) AS server_type, q.state, q.analyzed_at, q.media_count, q.last_error,
           q.posters_checked, q.posters_total
    FROM libraries l JOIN servers s ON s.id = l.server_id
    LEFT JOIN media_quality_libraries q ON q.library_id = l.id
    WHERE LOWER(TRIM(s.type)) IN ('plex','jellyfin')
      AND LOWER(TRIM(COALESCE(l.type,''))) IN ('movie','movies','film','films','show','shows','series','tvshow','tvshows')
    ORDER BY s.name COLLATE NOCASE, l.name COLLATE NOCASE, l.id
"""


def curation_libraries(db):
    return [dict(row) for row in db.query(LIBRARIES_SQL)]


def _filters(library_id=None, query=None):
    clauses, params = [], []
    if library_id:
        clauses.append("i.library_id = ?")
        params.append(int(library_id))
    if query:
        clauses.append("(i.title LIKE ? OR i.original_title LIKE ?)")
        params += [f"%{query}%", f"%{query}%"]
    return clauses, params


def issue_counts(db, library_id=None, query=None):
    clauses, params = _filters(library_id, query)
    where = " AND ".join(["g.media_id IS NULL", *clauses])
    rows = db.query(
        f"""SELECT x.issue, COUNT(*) AS total FROM media_quality_issues x
            JOIN media_quality_items i ON i.library_id = x.library_id AND i.media_id = x.media_id
            LEFT JOIN media_quality_ignored g ON g.library_id = i.library_id AND g.media_id = i.media_id
            WHERE {where} GROUP BY x.issue""", tuple(params))
    counts = {issue: 0 for issue in ISSUES}
    counts.update({row["issue"]: int(row["total"]) for row in rows})
    every = db.query_one(
        f"""SELECT COUNT(*) AS total FROM media_quality_items i
            LEFT JOIN media_quality_ignored g ON g.library_id = i.library_id AND g.media_id = i.media_id
            WHERE {where}""", tuple(params))
    counts["all"] = int(every["total"] if every else 0)
    ignored = db.query_one(
        "SELECT COUNT(*) AS total FROM media_quality_ignored WHERE (? IS NULL OR library_id = ?)",
        (int(library_id) if library_id else None, int(library_id) if library_id else None))
    counts["ignored"] = int(ignored["total"] if ignored else 0)
    return counts


SELECT_ALL_MAX = 20000


def _list_where(issue, library_id, query):
    clauses, params = _filters(library_id, query)
    clauses.append("g.media_id IS NULL")
    if issue in ISSUES:
        clauses.append("EXISTS (SELECT 1 FROM media_quality_issues f WHERE f.library_id=i.library_id "
                       "AND f.media_id=i.media_id AND f.issue=?)")
        params.append(issue)
    return " AND ".join(clauses), params


def select_all(db, *, issue=None, library_id=None, query=None, limit=SELECT_ALL_MAX):
    """Every media of the current filter (not only the page shown), for the bulk actions."""
    where, params = _list_where(issue, library_id, query)
    rows = db.query(
        f"""SELECT i.library_id, i.media_id, i.title FROM media_quality_items i
            LEFT JOIN media_quality_ignored g ON g.library_id = i.library_id AND g.media_id = i.media_id
            WHERE {where} ORDER BY i.title COLLATE NOCASE, i.year, i.media_id LIMIT ?""", (*params, limit))
    return [dict(row) for row in rows]


def list_items(db, *, issue=None, library_id=None, query=None, page=1, per_page=60):
    where, params = _list_where(issue, library_id, query)
    base = f"""FROM media_quality_items i
               JOIN libraries l ON l.id = i.library_id JOIN servers s ON s.id = l.server_id
               LEFT JOIN media_quality_ignored g ON g.library_id = i.library_id AND g.media_id = i.media_id
               WHERE {where}"""
    total = db.query_one(f"SELECT COUNT(*) AS total {base}", tuple(params))
    total = int(total["total"] if total else 0)
    page = max(1, int(page or 1))
    rows = db.query(
        f"""SELECT i.*, l.name AS library_name, l.server_id, LOWER(TRIM(s.type)) AS server_type,
                   s.name AS server_name, l.display_language
            {base} ORDER BY i.title COLLATE NOCASE, i.year, i.media_id LIMIT ? OFFSET ?""",
        (*params, per_page, (page - 1) * per_page))
    items = attach_issues(db, [dict(row) for row in rows])
    # Everything the media panel shows, so that it opens without another request.
    for item in items:
        item["search"] = search_defaults(item)
        item["ignored"] = False
        item["duplicates"] = duplicate_details(db, item)
        item["detail"] = True
    return {"items": items, "total": total, "page": page, "pages": max(1, -(-total // per_page))}


def attach_issues(db, rows):
    for row in rows:
        row["issues"] = {issue["issue"]: issue["detail"] for issue in db.query(
            "SELECT issue, detail FROM media_quality_issues WHERE library_id=? AND media_id=?",
            (row["library_id"], row["media_id"]))}
        row["data"] = json.loads(row.pop("data_json", None) or "{}")
    return rows


def get_item(db, library_id, media_id):
    row = db.query_one(
        """SELECT i.*, l.name AS library_name, l.server_id, LOWER(TRIM(s.type)) AS server_type,
                  s.name AS server_name
           FROM media_quality_items i JOIN libraries l ON l.id = i.library_id JOIN servers s ON s.id = l.server_id
           WHERE i.library_id=? AND i.media_id=?""",
        (library_id, str(media_id)))
    if not row:
        return None
    item = attach_issues(db, [dict(row)])[0]
    item["search"] = search_defaults(item)
    item["ignored"] = bool(db.query_one(
        "SELECT 1 FROM media_quality_ignored WHERE library_id=? AND media_id=?", (library_id, str(media_id))))
    item["duplicates"] = duplicate_details(db, item)
    return item


def duplicate_details(db, item):
    """The other copies of a duplicate media (at most 10), with their files."""
    duplicates = item["issues"].get("duplicate")
    found_rows = []
    if duplicates and duplicates != "versions":
        try:
            others = json.loads(duplicates)
        except ValueError:
            others = []
        for other in others[:10]:
            found = db.query_one(
                "SELECT media_id, title, year, data_json FROM media_quality_items WHERE library_id=? AND media_id=?",
                (item["library_id"], str(other)))
            if found:
                data = json.loads(found["data_json"] or "{}")
                found_rows.append({"media_id": found["media_id"], "title": found["title"],
                                   "year": found["year"], "files": data.get("files") or []})
    return found_rows


def list_ignored(db, library_id=None):
    params, where = (), ""
    if library_id:
        where, params = "WHERE g.library_id = ?", (int(library_id),)
    return [dict(row) for row in db.query(
        f"""SELECT g.*, l.name AS library_name, s.name AS server_name, l.server_id,
                   LOWER(TRIM(s.type)) AS server_type, i.thumb
            FROM media_quality_ignored g
            JOIN libraries l ON l.id = g.library_id JOIN servers s ON s.id = l.server_id
            LEFT JOIN media_quality_items i ON i.library_id = g.library_id AND i.media_id = g.media_id
            {where} ORDER BY g.title COLLATE NOCASE, g.year""", params)]


def ignore_media(db, library_id, media_id):
    row = db.query_one("SELECT title, year, media_type FROM media_quality_items WHERE library_id=? AND media_id=?",
                       (library_id, str(media_id)))
    if not row:
        raise ValueError("media_curation.media_not_found")
    db.execute(
        """INSERT OR REPLACE INTO media_quality_ignored(library_id, media_id, title, year, media_type, ignored_at)
           VALUES(?,?,?,?,?,?)""",
        (library_id, str(media_id), row["title"], row["year"], row["media_type"], stamp()))


def restore_media(db, library_id, media_id):
    db.execute("DELETE FROM media_quality_ignored WHERE library_id=? AND media_id=?", (library_id, str(media_id)))


def get_settings(db):
    row = db.query_one("SELECT * FROM media_quality_settings WHERE id = 1")
    return {f"auto_{key}": bool(row[f"auto_{key}"]) if row else False for key in AUTO_FIXES}


def save_settings(db, values):
    current = get_settings(db)
    current.update({key: bool(values.get(key)) for key in current if key in values})
    db.execute(
        """INSERT INTO media_quality_settings(id, auto_poster, auto_rating, auto_match) VALUES(1,?,?,?)
           ON CONFLICT(id) DO UPDATE SET auto_poster=excluded.auto_poster, auto_rating=excluded.auto_rating,
               auto_match=excluded.auto_match""",
        (int(current["auto_poster"]), int(current["auto_rating"]), int(current["auto_match"])))
    return current


def record_action(db, library_id, media_id, title, action, origin, state, detail=None):
    """Write one correction to the VODUM logs, tagged [curation] so the Logs page can find them."""
    from logging_utils import get_logger

    row = db.query_one("SELECT name FROM libraries WHERE id = ?", (library_id,))
    library = row["name"] if row else None
    text = (f"[curation] {action} {state} ({origin}) title={json.dumps(title or '', ensure_ascii=False)} "
            f"library={json.dumps(library or str(library_id), ensure_ascii=False)} media={media_id}")
    if detail:
        text += f" detail={str(detail)[:300]}"
    get_logger("curation").log(logging.WARNING if state == "error" else logging.INFO, text)


# ---------------------------------------------------------------------------
# Bulk jobs: run by the apply_media_curation task, so they survive leaving the page
# ---------------------------------------------------------------------------

JOB_ACTIONS = ("auto", "refresh")
JOB_ACTIVE_STATES = ("queued", "running", "cancelling")
JOB_MAX_ITEMS = SELECT_ALL_MAX
JOB_HISTORY = 20


def _job(row):
    return dict(row) if row else None


def active_job(db):
    return _job(db.query_one(
        f"SELECT * FROM media_quality_jobs WHERE state IN ({','.join('?' for _ in JOB_ACTIVE_STATES)}) ORDER BY id LIMIT 1",
        JOB_ACTIVE_STATES))


def current_job(db):
    """The running job, otherwise the last finished one the administrator has not closed."""
    return active_job(db) or _job(db.query_one(
        "SELECT * FROM media_quality_jobs WHERE dismissed = 0 ORDER BY id DESC LIMIT 1"))


def create_job(db, action, items):
    if action not in JOB_ACTIONS:
        raise ValueError("media_curation.invalid_action")
    unique, seen = [], set()
    for item in items or []:
        try:
            key = (int(item["library_id"]), str(item["media_id"]).strip())
        except (KeyError, TypeError, ValueError):
            continue
        if key[1] and key not in seen:
            seen.add(key)
            unique.append(key)
    if not unique:
        raise ValueError("media_curation.no_selection")
    unique = unique[:JOB_MAX_ITEMS]
    with db.transaction() as conn:
        busy = conn.execute(
            f"SELECT 1 FROM media_quality_jobs WHERE state IN ({','.join('?' for _ in JOB_ACTIVE_STATES)}) LIMIT 1",
            JOB_ACTIVE_STATES).fetchone()
        if busy:
            raise ValueError("media_curation.job_busy")
        conn.execute("UPDATE media_quality_jobs SET dismissed = 1 WHERE dismissed = 0")
        cursor = conn.execute("INSERT INTO media_quality_jobs(action, total, created_at) VALUES(?,?,?)",
                              (action, len(unique), stamp()))
        job_id = cursor.lastrowid
        conn.executemany("INSERT INTO media_quality_job_items(job_id, position, library_id, media_id) VALUES(?,?,?,?)",
                         [(job_id, index, library_id, media_id) for index, (library_id, media_id) in enumerate(unique)])
        stale = conn.execute("SELECT id FROM media_quality_jobs WHERE id <= ? ORDER BY id DESC LIMIT -1 OFFSET ?",
                             (job_id, JOB_HISTORY)).fetchall()
        for row in stale:
            conn.execute("DELETE FROM media_quality_job_items WHERE job_id = ?", (row[0],))
            conn.execute("DELETE FROM media_quality_jobs WHERE id = ?", (row[0],))
    return _job(db.query_one("SELECT * FROM media_quality_jobs WHERE id = ?", (job_id,)))


def pending_job_items(db, job_id):
    return [dict(row) for row in db.query(
        "SELECT * FROM media_quality_job_items WHERE job_id = ? AND state = 'pending' ORDER BY position", (job_id,))]


def job_state(db, job_id):
    row = db.query_one("SELECT state FROM media_quality_jobs WHERE id = ?", (job_id,))
    return row["state"] if row else None


def start_job(db, job_id):
    db.execute("UPDATE media_quality_jobs SET state = 'running' WHERE id = ? AND state = 'queued'", (job_id,))


def finish_job_item(db, job_id, position, state):
    """state: corrected, done (nothing applied) or failed."""
    db.execute("UPDATE media_quality_job_items SET state = ? WHERE job_id = ? AND position = ?", (state, job_id, position))
    db.execute(
        """UPDATE media_quality_jobs SET done = done + 1, corrected = corrected + ?, failed = failed + ?
           WHERE id = ?""", (int(state == "corrected"), int(state == "failed"), job_id))


def finish_job(db, job_id, state):
    db.execute("UPDATE media_quality_jobs SET state = ?, finished_at = ? WHERE id = ?", (state, stamp(), job_id))


def cancel_job(db, job_id):
    db.execute("UPDATE media_quality_jobs SET state = 'cancelled', finished_at = ? WHERE id = ? AND state = 'queued'",
               (stamp(), job_id))
    db.execute("UPDATE media_quality_jobs SET state = 'cancelling' WHERE id = ? AND state = 'running'", (job_id,))
    return _job(db.query_one("SELECT * FROM media_quality_jobs WHERE id = ?", (job_id,)))


def dismiss_job(db, job_id):
    db.execute(f"UPDATE media_quality_jobs SET dismissed = 1 WHERE id = ? AND state NOT IN ({','.join('?' for _ in JOB_ACTIVE_STATES)})",
               (job_id, *JOB_ACTIVE_STATES))


def ignore_many(db, items):
    """Ignore the selected media at once; returns how many were ignored."""
    done = 0
    for item in (items or [])[:SELECT_ALL_MAX]:
        try:
            ignore_media(db, int(item["library_id"]), str(item["media_id"]))
            done += 1
        except (KeyError, TypeError, ValueError):
            continue
    return done
