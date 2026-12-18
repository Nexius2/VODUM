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
from datetime import datetime, timedelta, timezone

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
 auto_match INTEGER NOT NULL DEFAULT 0, auto_limit INTEGER NOT NULL DEFAULT 500);
INSERT OR IGNORE INTO media_quality_settings(id) VALUES(1);
CREATE TABLE IF NOT EXISTS media_quality_auto_attempts (
 library_id INTEGER NOT NULL REFERENCES libraries(id) ON DELETE CASCADE, media_id TEXT NOT NULL,
 issue TEXT NOT NULL, tried_at TEXT NOT NULL, PRIMARY KEY(library_id, media_id, issue));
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
# Automatic correction after each analysis: media per run (set on the Curation page) and the wait before a media
# whose automatic correction found nothing (or failed) is tried again.
AUTO_LIMIT_DEFAULT = 500
AUTO_LIMIT_MAX = 5000
AUTO_RETRY_DAYS = 30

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
    elif row.get("episodes"):
        # A series whose episodes have several files: counted once, the panel lists them.
        issues["duplicate"] = f"episodes:{int(row.get('episode_duplicates') or len(row['episodes']))}"
    return issues


def edition_key(row) -> str:
    """The edition of a media (Plex "Special Edition", "Director's Cut"...), "" for the main one."""
    return re.sub(r"\s+", " ", str(row.get("edition") or "")).strip().casefold()


def _id_groups(rows):
    groups = {}
    for row in rows:
        for provider in ("tmdb", "imdb", "tvdb"):
            value = str(row.get(provider) or "").strip()
            if value:
                groups.setdefault((provider, value), {})[str(row["id"])] = edition_key(row)
    return [members for members in groups.values() if len(members) > 1]


def detect_duplicates(rows) -> dict:
    """{media_id: [other media_id, ...]} for media sharing an external ID and the same edition."""
    result = {}
    for members in _id_groups(rows):
        for media_id, edition in members.items():
            same = {other for other, key in members.items() if other != media_id and key == edition}
            if same:
                result.setdefault(media_id, set()).update(same)
    return {media_id: sorted(others) for media_id, others in result.items()}


def detect_editions(rows) -> dict:
    """{media_id: [other media_id, ...]} for media sharing an external ID in another edition."""
    result = {}
    for members in _id_groups(rows):
        for media_id, edition in members.items():
            others = {other for other, key in members.items() if key != edition}
            if others:
                result.setdefault(media_id, set()).update(others)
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


def _part_sizes(media):
    """{file: bytes} of the Plex parts, to compare the copies of a media."""
    sizes = {}
    for node in media:
        for part in node.findall("Part"):
            size = _year(part.get("size"))
            if part.get("file") and size:
                sizes[part.get("file")] = size
    return dict(list(sizes.items())[:10])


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
    sizes = _part_sizes(media)
    ids = plex_snapshot_ids(item)
    thumb = _text(attr("thumb"))
    return {
        "id": str(item.ratingKey), "type": kind, "title": str(item.title or ""),
        "original_title": _text(attr("originalTitle")), "year": _year(attr("year")),
        "tmdb": _text(ids.get("tmdb")), "imdb": _text(ids.get("imdb")), "tvdb": _text(ids.get("tvdb")),
        "content_rating": _text(attr("contentRating")), "thumb": thumb, "has_poster": bool(thumb),
        "poster_ratio": None, "matched": plex_is_matched(guids), "versions": len(media) or 1,
        "edition": _text(attr("editionTitle")), "files": files[:10], "sizes": sizes, "guid": _text(attr("guid")),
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
        if str(getattr(item, "type", "") or "").strip().lower() == "collection":
            continue  # A collection is not a media: Curation never lists it.
        rows.append(plex_row(item, kind))
    return rows


# Overview and Genres tell a media that got its metadata from one that only has ids from its file name.
JELLYFIN_FIELDS = ("ProviderIds,OriginalTitle,ProductionYear,OfficialRating,PrimaryImageAspectRatio,"
                   "MediaSourceCount,Path,Overview,Genres")


def jellyfin_rows(adapter, kind):
    item_type = "Movie" if kind == "movie" else "Series"
    # Without a user, Jellyfin groups the films of a collection into the collection itself
    # (BoxSet): it would show in Curation in place of its films.
    items = adapter._items({
        "ParentId": adapter.section_id, "Recursive": "true",
        "IncludeItemTypes": item_type, "CollapseBoxSetItems": "false",
        "Fields": JELLYFIN_FIELDS,
        "EnableImageTypes": "Primary",
    })
    rows = []
    for item in items:
        adapter.heartbeat()
        if item.get("Type") and item.get("Type") != item_type:
            continue  # A collection (BoxSet) or a folder is not a media: Curation never lists it.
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
            rows = jellyfin_rows(adapter, kind)
            if kind != "movie":
                try:
                    attach_episode_duplicates(rows, jellyfin_episode_duplicates(adapter))
                except TimeoutError as exc:
                    if str(exc) != "media_curation.read_timeout" or stats is None:
                        raise
                    # Out of time while listing every episode: the series are still analyzed.
                    stats["episodes_incomplete"] = True
            return rows
        rows = plex_rows(adapter, kind)
        if kind != "movie":
            attach_episode_duplicates(rows, plex_episode_duplicates(adapter))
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
    editions = detect_editions(rows)
    result = []
    for row in rows:
        issues = detect_issues(row)
        others = duplicates.get(str(row["id"]))
        other_editions = editions.get(str(row["id"]))
        if others:
            # A real copy: the other editions are listed after the copies.
            issues["duplicate"] = json.dumps(others + (other_editions or []))
        elif other_editions and issues.get("duplicate") != "versions":
            # Only other editions of the same film: versions, not duplicates. A media with
            # several files stays a duplicate (the same film twice, as Plex counts it).
            issues["duplicate"] = json.dumps({"editions": other_editions})
        if issues:
            result.append((row, issues))
    return result


def _row_payload(row):
    data = {key: row.get(key) for key in ("files", "versions", "edition", "poster_ratio", "guid", "meta")}
    data.update({key: row[key] for key in ("sizes", "episodes", "episode_duplicates") if row.get(key)})
    return json.dumps(data,
                      ensure_ascii=False)


# Episodes with several files (Plex "Duplicates" filter, Jellyfin media sources), by series.
EPISODES_LISTED = 100


def plex_episode_duplicates(adapter):
    """[{series, id, season, episode, title, files}] read in one request, like Plex's Duplicates filter."""
    section = adapter.section
    data = section._server.query(f"/library/sections/{section.key}/all?type=4&duplicate=1")
    found = []
    for node in data.findall("Video") if data is not None else []:
        adapter.heartbeat()
        media = node.findall("Media")
        if len(media) < 2:
            continue  # a server that ignores the filter lists every episode
        files = [part.get("file") for version in media for part in version.findall("Part") if part.get("file")]
        found.append({"series": str(node.get("grandparentRatingKey") or ""), "id": str(node.get("ratingKey") or ""),
                      "season": _year(node.get("parentIndex")), "episode": _year(node.get("index")),
                      "title": _text(node.get("title")), "files": files[:10], "sizes": _part_sizes(media)})
    return found


# Jellyfin has no duplicate filter: every episode is listed, so fewer, larger pages.
JELLYFIN_EPISODES_PAGE = 1000


def jellyfin_episode_duplicates(adapter):
    rows = adapter._items({"ParentId": adapter.section_id, "Recursive": "true", "IncludeItemTypes": "Episode",
                           "Fields": "MediaSourceCount,SeriesId", "EnableImages": "false"},
                          page_size=JELLYFIN_EPISODES_PAGE)
    found = []
    for item in rows:
        adapter.heartbeat()
        if int(item.get("MediaSourceCount") or 1) < 2:
            continue
        found.append({"series": str(item.get("SeriesId") or ""), "id": str(item.get("Id") or ""),
                      "season": _year(item.get("ParentIndexNumber")), "episode": _year(item.get("IndexNumber")),
                      "title": _text(item.get("Name")), "files": []})
    # The file of each version, for the few episodes found.
    for start in range(0, len(found), 50):
        chunk = found[start:start + 50]
        data = adapter.request("GET", "/Items", params={"Ids": ",".join(e["id"] for e in chunk), "Fields": "MediaSources"})
        sources = {str(item.get("Id")): item.get("MediaSources") or [] for item in (data or {}).get("Items") or []}
        for episode in chunk:
            episode["files"] = [s.get("Path") for s in sources.get(episode["id"], []) if s.get("Path")][:10]
            episode["sizes"] = {s["Path"]: int(s["Size"]) for s in sources.get(episode["id"], [])
                                if s.get("Path") in episode["files"] and isinstance(s.get("Size"), int)}
    return found


def attach_episode_duplicates(rows, episodes):
    by_series = {}
    for episode in episodes:
        by_series.setdefault(episode.pop("series"), []).append(episode)
    for row in rows:
        found = by_series.get(str(row["id"]))
        if found:
            found.sort(key=lambda e: (e["season"] is None, e["season"] or 0, e["episode"] or 0))
            row["episodes"] = found[:EPISODES_LISTED]
            row["episode_duplicates"] = len(found)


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
        if str(previous["detail"]).startswith("episodes:") and "episodes" not in row:
            # Episodes are read by the library analysis only: keep the list it found.
            stored = db.query_one("SELECT data_json FROM media_quality_items WHERE library_id=? AND media_id=?",
                                  (library_id, str(row["id"])))
            data = json.loads(stored["data_json"] or "{}") if stored else {}
            row = {**row, "episodes": data.get("episodes") or [], "episode_duplicates": data.get("episode_duplicates")}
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


def drop_episode_file(db, library_id, media_id, episode_id, file):
    """After one episode file is deleted: the episode leaves the list once it has one file left."""
    stored = db.query_one("SELECT data_json FROM media_quality_items WHERE library_id=? AND media_id=?",
                          (library_id, str(media_id)))
    if not stored:
        return {}
    data = json.loads(stored["data_json"] or "{}")
    episodes, total = [], int(data.get("episode_duplicates") or len(data.get("episodes") or []))
    for episode in data.get("episodes") or []:
        if str(episode.get("id")) == str(episode_id):
            episode = {**episode, "files": [f for f in episode.get("files") or [] if f != file]}
            if len(episode["files"]) < 2:
                total -= 1
                continue
        episodes.append(episode)
    data.update(episodes=episodes, episode_duplicates=max(total, 0))
    with db.transaction() as cur:
        cur.execute("UPDATE media_quality_items SET data_json=? WHERE library_id=? AND media_id=?",
                    (json.dumps(data, ensure_ascii=False), library_id, str(media_id)))
        detail = cur.execute("SELECT detail FROM media_quality_issues WHERE library_id=? AND media_id=? AND issue='duplicate'",
                             (library_id, str(media_id))).fetchone()
        if detail and str(detail["detail"]).startswith("episodes:"):
            if episodes:
                cur.execute("UPDATE media_quality_issues SET detail=? WHERE library_id=? AND media_id=? AND issue='duplicate'",
                            (f"episodes:{max(total, len(episodes))}", library_id, str(media_id)))
            else:
                cur.execute("DELETE FROM media_quality_issues WHERE library_id=? AND media_id=? AND issue='duplicate'",
                            (library_id, str(media_id)))
        left = cur.execute("SELECT issue, detail FROM media_quality_issues WHERE library_id=? AND media_id=?",
                           (library_id, str(media_id))).fetchall()
        if not left:
            cur.execute("DELETE FROM media_quality_items WHERE library_id=? AND media_id=?", (library_id, str(media_id)))
    return {row["issue"]: row["detail"] for row in left}


def forget_media(db, library_id, media_id):
    """A media deleted from its server leaves every Curation list."""
    with db.transaction() as cur:
        for table in ("media_quality_issues", "media_quality_items", "media_quality_posters", "media_quality_ignored",
                      "media_quality_auto_attempts"):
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
    episodes_incomplete = bool(posters.pop("episodes_incomplete", False))
    ids = [str(row["id"]) for row in rows]
    if len(set(ids)) != len(ids):
        raise ValueError("media_curation.read_incomplete")
    if episodes_incomplete:
        keep_previous_episodes(db, library["id"], rows)
    found = store_library_analysis(db, library["id"], rows, round(time.monotonic() - started, 3))
    if posters:
        db.execute("UPDATE media_quality_libraries SET posters_checked = ?, posters_total = ? WHERE library_id = ?",
                   (posters["posters_checked"], posters["posters_total"], library["id"]))
    summary = {"library_id": library["id"], "media_count": len(rows), "issues": found, **posters}
    if episodes_incomplete:
        summary["episodes_incomplete"] = True
    return summary


def keep_previous_episodes(db, library_id, rows):
    """Episodes not read this time: each series keeps the episodes found by the last analysis."""
    stored = {}
    for item in db.query("SELECT media_id, data_json FROM media_quality_items WHERE library_id = ?", (library_id,)):
        data = json.loads(item["data_json"] or "{}")
        if data.get("episodes"):
            stored[str(item["media_id"])] = data
    for row in rows:
        data = stored.get(str(row["id"]))
        if data and "episodes" not in row:
            row["episodes"] = data["episodes"]
            row["episode_duplicates"] = data.get("episode_duplicates") or len(data["episodes"])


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


# A duplicate is stored with the list of its copies ("[...]") or, for a media with several
# files, as "versions": both are duplicates, as Plex counts them. Other editions of a film
# ({"editions": [...]}) are versions, hidden from the lists and counts unless asked.
def _shown(alias, versions):
    return "1=1" if versions else f"({alias}.issue <> 'duplicate' OR {alias}.detail NOT LIKE '{{%')"


def issue_counts(db, library_id=None, query=None, versions=True):
    clauses, params = _filters(library_id, query)
    where = " AND ".join(["g.media_id IS NULL", *clauses])
    rows = db.query(
        f"""SELECT x.issue, COUNT(*) AS total FROM media_quality_issues x
            JOIN media_quality_items i ON i.library_id = x.library_id AND i.media_id = x.media_id
            LEFT JOIN media_quality_ignored g ON g.library_id = i.library_id AND g.media_id = i.media_id
            WHERE {where} AND {_shown("x", versions)} GROUP BY x.issue""", tuple(params))
    counts = {issue: 0 for issue in ISSUES}
    counts.update({row["issue"]: int(row["total"]) for row in rows})
    if not versions:
        where += (" AND EXISTS (SELECT 1 FROM media_quality_issues f WHERE f.library_id=i.library_id "
                  f"AND f.media_id=i.media_id AND {_shown('f', versions)})")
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


def _list_where(issue, library_id, query, versions=True):
    clauses, params = _filters(library_id, query)
    clauses.append("g.media_id IS NULL")
    if issue in ISSUES:
        clauses.append("EXISTS (SELECT 1 FROM media_quality_issues f WHERE f.library_id=i.library_id "
                       f"AND f.media_id=i.media_id AND f.issue=? AND {_shown('f', versions)})")
        params.append(issue)
    elif not versions:
        clauses.append("EXISTS (SELECT 1 FROM media_quality_issues f WHERE f.library_id=i.library_id "
                       f"AND f.media_id=i.media_id AND {_shown('f', versions)})")
    return " AND ".join(clauses), params


def select_all(db, *, issue=None, library_id=None, query=None, limit=SELECT_ALL_MAX, versions=True):
    """Every media of the current filter (not only the page shown), for the bulk actions."""
    where, params = _list_where(issue, library_id, query, versions)
    rows = db.query(
        f"""SELECT i.library_id, i.media_id, i.title,
                   EXISTS (SELECT 1 FROM media_quality_issues m WHERE m.library_id = i.library_id
                           AND m.media_id = i.media_id AND m.issue = 'match') AS unmatched
            FROM media_quality_items i
            LEFT JOIN media_quality_ignored g ON g.library_id = i.library_id AND g.media_id = i.media_id
            WHERE {where} ORDER BY i.title COLLATE NOCASE, i.year, i.media_id LIMIT ?""", (*params, limit))
    # unmatched: the confirmation of an automatic correction says that the match is searched first.
    return [{**dict(row), "unmatched": bool(row["unmatched"])} for row in rows]


def list_items(db, *, issue=None, library_id=None, query=None, page=1, per_page=60, versions=True):
    where, params = _list_where(issue, library_id, query, versions)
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
    others = _duplicate_rows(db, items)
    for item in items:
        item["search"] = search_defaults(item)
        item["ignored"] = False
        item["duplicates"] = duplicate_details(db, item, others)
        item["detail"] = True
    return {"items": items, "total": total, "page": page, "pages": max(1, -(-total // per_page))}


# A page reads its media in a few grouped queries rather than one per media: each query
# waits its turn behind the background tasks, so a page of 60 media must not need 200.
_IN_CHUNK = 400


def _by_library(pairs):
    grouped = {}
    for library_id, media_id in pairs:
        grouped.setdefault(library_id, []).append(str(media_id))
    for library_id, media_ids in grouped.items():
        media_ids = list(dict.fromkeys(media_ids))
        for start in range(0, len(media_ids), _IN_CHUNK):
            yield library_id, media_ids[start:start + _IN_CHUNK]


def attach_issues(db, rows):
    issues = {}
    for library_id, media_ids in _by_library((row["library_id"], row["media_id"]) for row in rows):
        for issue in db.query(
                f"""SELECT library_id, media_id, issue, detail FROM media_quality_issues
                    WHERE library_id=? AND media_id IN ({",".join("?" * len(media_ids))})
                    ORDER BY media_id, issue""", (library_id, *media_ids)):
            issues.setdefault((issue["library_id"], str(issue["media_id"])), {})[issue["issue"]] = issue["detail"]
    for row in rows:
        row["issues"] = issues.get((row["library_id"], str(row["media_id"])), {})
        row["data"] = json.loads(row.pop("data_json", None) or "{}")
    return rows


def _duplicate_ids(item):
    duplicates = item["issues"].get("duplicate")
    if not duplicates or duplicates == "versions":
        return []
    try:
        others = json.loads(duplicates)
    except ValueError:
        return []
    if isinstance(others, dict):
        others = others.get("editions")
    return [str(other) for other in others[:10]] if isinstance(others, list) else []


def _duplicate_rows(db, items):
    """The stored copies named by the duplicates of these media, read together."""
    found = {}
    pairs = [(item["library_id"], other) for item in items for other in _duplicate_ids(item)]
    for library_id, media_ids in _by_library(pairs):
        for row in db.query(
                f"""SELECT library_id, media_id, title, year, data_json FROM media_quality_items
                    WHERE library_id=? AND media_id IN ({",".join("?" * len(media_ids))})""",
                (library_id, *media_ids)):
            found[(row["library_id"], str(row["media_id"]))] = row
    return found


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


def duplicate_details(db, item, stored=None):
    """The other copies of a duplicate media (at most 10), with their files."""
    if stored is None:
        stored = _duplicate_rows(db, [item])
    found_rows = []
    for other in _duplicate_ids(item):
        found = stored.get((item["library_id"], other))
        if found:
            data = json.loads(found["data_json"] or "{}")
            found_rows.append({"media_id": found["media_id"], "title": found["title"], "year": found["year"],
                               "edition": data.get("edition"), "files": data.get("files") or [],
                               "sizes": data.get("sizes") or {}})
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


def auto_limit_value(value):
    """The media count per automatic correction run, kept between 1 and AUTO_LIMIT_MAX. Raises ValueError."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError("media_curation.auto_limit_invalid") from None
    if number < 1 or number > AUTO_LIMIT_MAX:
        raise ValueError("media_curation.auto_limit_invalid")
    return number


def get_settings(db):
    row = db.query_one("SELECT * FROM media_quality_settings WHERE id = 1")
    settings = {f"auto_{key}": bool(row[f"auto_{key}"]) if row else False for key in AUTO_FIXES}
    limit = row["auto_limit"] if row and "auto_limit" in row.keys() else None
    settings["auto_limit"] = int(limit) if limit else AUTO_LIMIT_DEFAULT
    return settings


def save_settings(db, values):
    current = get_settings(db)
    current.update({key: bool(values.get(key)) for key in current if key in values and key != "auto_limit"})
    if "auto_limit" in values:
        current["auto_limit"] = auto_limit_value(values["auto_limit"])
    db.execute(
        """INSERT INTO media_quality_settings(id, auto_poster, auto_rating, auto_match, auto_limit) VALUES(1,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET auto_poster=excluded.auto_poster, auto_rating=excluded.auto_rating,
               auto_match=excluded.auto_match, auto_limit=excluded.auto_limit""",
        (int(current["auto_poster"]), int(current["auto_rating"]), int(current["auto_match"]),
         int(current["auto_limit"])))
    return current


def _retry_cutoff():
    return stamp(datetime.now(timezone.utc) - timedelta(days=AUTO_RETRY_DAYS))


def record_auto_attempts(db, library_id, media_id, outcomes):
    """After an automatic correction: an issue it fixed is forgotten, one it could not fix (nothing
    reliable found or an error) waits AUTO_RETRY_DAYS before the automatic correction tries it again."""
    now = stamp()
    with db.transaction() as cur:
        for issue, outcome in (outcomes or {}).items():
            if outcome.get("state") == "done":
                cur.execute("DELETE FROM media_quality_auto_attempts WHERE library_id=? AND media_id=? AND issue=?",
                            (library_id, str(media_id), issue))
            else:
                cur.execute(
                    """INSERT INTO media_quality_auto_attempts(library_id, media_id, issue, tried_at) VALUES(?,?,?,?)
                       ON CONFLICT(library_id, media_id, issue) DO UPDATE SET tried_at=excluded.tried_at""",
                    (library_id, str(media_id), issue, now))


def recently_tried_issues(db, library_id, media_id):
    """The issues of a media that the automatic correction tried in vain less than AUTO_RETRY_DAYS ago."""
    return {row["issue"] for row in db.query(
        "SELECT issue FROM media_quality_auto_attempts WHERE library_id=? AND media_id=? AND tried_at > ?",
        (library_id, str(media_id), _retry_cutoff()))}


def auto_candidates(db, fixes, library_ids, limit):
    """Media with an issue to fix automatically that was not tried in vain recently, never tried first."""
    if not fixes or not library_ids:
        return []
    return db.query(
        f"""SELECT x.library_id, x.media_id, MAX(a.tried_at) AS tried_at FROM media_quality_issues x
            LEFT JOIN media_quality_ignored g ON g.library_id = x.library_id AND g.media_id = x.media_id
            LEFT JOIN media_quality_auto_attempts a ON a.library_id = x.library_id AND a.media_id = x.media_id
                 AND a.issue = x.issue
            WHERE g.media_id IS NULL AND x.issue IN ({','.join('?' for _ in fixes)})
              AND x.library_id IN ({','.join('?' for _ in library_ids)})
              AND (a.tried_at IS NULL OR a.tried_at <= ?)
            GROUP BY x.library_id, x.media_id
            ORDER BY tried_at IS NOT NULL, tried_at, x.library_id, x.media_id LIMIT ?""",
        (*fixes, *library_ids, _retry_cutoff(), int(limit)))


def auto_waiting_counts(db):
    """Per issue: the media the automatic correction tried in vain, waiting AUTO_RETRY_DAYS before a new try."""
    rows = db.query(
        """SELECT x.issue, COUNT(*) AS total FROM media_quality_issues x
           JOIN media_quality_auto_attempts a ON a.library_id = x.library_id AND a.media_id = x.media_id
                AND a.issue = x.issue
           LEFT JOIN media_quality_ignored g ON g.library_id = x.library_id AND g.media_id = x.media_id
           WHERE g.media_id IS NULL AND a.tried_at > ?
           GROUP BY x.issue""",
        (_retry_cutoff(),))
    counts = {issue: 0 for issue in AUTO_FIXES}
    counts.update({row["issue"]: row["total"] for row in rows if row["issue"] in counts})
    return counts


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
JOB_QUEUE_MAX = 10  # corrections waiting behind the running one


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
    marks = ",".join("?" for _ in JOB_ACTIVE_STATES)
    with db.transaction() as conn:
        # A job started while another runs waits its turn; the task runs them one by one, in order.
        active = [row[0] for row in conn.execute(
            f"SELECT id FROM media_quality_jobs WHERE state IN ({marks}) ORDER BY id", JOB_ACTIVE_STATES).fetchall()]
        if len(active) > JOB_QUEUE_MAX:
            raise ValueError("media_curation.job_queue_full")
        if active:
            # A media already waiting in a job is not corrected twice.
            waiting = {(int(row[0]), str(row[1])) for row in conn.execute(
                f"SELECT library_id, media_id FROM media_quality_job_items WHERE state = 'pending' "
                f"AND job_id IN ({','.join('?' for _ in active)})", active).fetchall()}
            unique = [key for key in unique if key not in waiting]
            if not unique:
                raise ValueError("media_curation.job_already_queued")
        conn.execute(f"UPDATE media_quality_jobs SET dismissed = 1 WHERE dismissed = 0 AND state NOT IN ({marks})",
                     JOB_ACTIVE_STATES)
        cursor = conn.execute("INSERT INTO media_quality_jobs(action, total, created_at) VALUES(?,?,?)",
                              (action, len(unique), stamp()))
        job_id = cursor.lastrowid
        conn.executemany("INSERT INTO media_quality_job_items(job_id, position, library_id, media_id) VALUES(?,?,?,?)",
                         [(job_id, index, library_id, media_id) for index, (library_id, media_id) in enumerate(unique)])
        stale = conn.execute(f"SELECT id FROM media_quality_jobs WHERE id <= ? AND state NOT IN ({marks}) "
                             "ORDER BY id DESC LIMIT -1 OFFSET ?", (job_id, *JOB_ACTIVE_STATES, JOB_HISTORY)).fetchall()
        for row in stale:
            conn.execute("DELETE FROM media_quality_job_items WHERE job_id = ?", (row[0],))
            conn.execute("DELETE FROM media_quality_jobs WHERE id = ?", (row[0],))
    job = _job(db.query_one("SELECT * FROM media_quality_jobs WHERE id = ?", (job_id,)))
    job["position"] = len(active)  # 0: starts now
    return job


def queued_jobs(db, after_id=None):
    """The jobs waiting behind the running one, in the order they will run."""
    return [dict(row) for row in db.query(
        "SELECT id, action, total, created_at FROM media_quality_jobs WHERE state = 'queued' AND id > ? ORDER BY id",
        (int(after_id or 0),))]


def pending_job_items(db, job_id):
    return [dict(row) for row in db.query(
        "SELECT * FROM media_quality_job_items WHERE job_id = ? AND state = 'pending' ORDER BY position", (job_id,))]


JOB_UNMATCHED_MAX = 50


def job_unmatched(db, job_id, limit=JOB_UNMATCHED_MAX):
    """Media of a job still without a match once processed: the page offers their proposals at once."""
    rows = db.query(
        """SELECT j.library_id, j.media_id, i.title, i.year, i.tmdb, i.imdb, i.tvdb
           FROM media_quality_job_items j
           JOIN media_quality_items i ON i.library_id = j.library_id AND i.media_id = j.media_id
           JOIN media_quality_issues f ON f.library_id = j.library_id AND f.media_id = j.media_id AND f.issue = 'match'
           LEFT JOIN media_quality_ignored g ON g.library_id = j.library_id AND g.media_id = j.media_id
           WHERE j.job_id = ? AND j.state <> 'pending' AND g.media_id IS NULL
           ORDER BY j.position LIMIT ?""", (job_id, limit))
    return [{"library_id": row["library_id"], "media_id": row["media_id"], "title": row["title"],
             "year": row["year"], "search": search_defaults(row)} for row in rows]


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
