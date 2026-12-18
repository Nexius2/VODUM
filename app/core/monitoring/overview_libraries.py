from __future__ import annotations

import json

from db_manager import isolated_read_operation
from core.aggregate_cache import cached_aggregate

from core.monitoring.artwork import (
    build_history_backdrop_url,
    build_history_poster_url,
)
from core.monitoring.library_growth import GROWTH_LIBRARIES, STORED_GROWTH_KEYS, growth_by_period
from core.monitoring.periods import PERIOD_SQL, normalize_period, period_minute_floor
from core.monitoring.play_totals import totals_ready


LIBRARY_SORT_COLUMNS = {
    "server": "s.name",
    "library": "l.name",
    "type": "l.type",
    "users": "users_with_access",
    "items": "l.item_count",
    "last": "last_stream_at",
    "plays": "total_plays",
    "duration": "played_ms",
}
LIBRARY_RANGE_SQL = PERIOD_SQL


def _period_play_columns(minute_column="minute", watch_column="watch_ms"):
    """Plays and played time of every bounded period, in one pass."""
    columns = []
    for period in PERIOD_SQL:
        floor = period_minute_floor(period)
        columns.append(f"SUM({minute_column} >= {floor}) AS plays_{period}")
        columns.append(f"COALESCE(SUM(CASE WHEN {minute_column} >= {floor} THEN {watch_column} END), 0) "
                       f"AS played_ms_{period}")
    return ",\n            ".join(columns)


def format_played_duration(played_ms):
    played_ms = played_ms or 0
    return f"{played_ms // 3600000}h {((played_ms % 3600000) // 60000)}m"


def apply_library_period(library, period):
    """Show the plays, played time and growth of one period on a library row."""
    plays = (library.get("plays_by_period") or {}).get(period)
    if plays is not None:
        library["total_plays"], library["played_ms"] = plays
        library["played_duration"] = format_played_duration(plays[1] or 0)
    growth = library.get("growth_by_period") or {}
    # A view prepared before the shared periods still uses the scan keys.
    library["growth"] = growth.get(period, growth.get(STORED_GROWTH_KEYS.get(period, period)))
    return library


def build_monitoring_library_options(args, cookies, per_page=30, period="30d"):
    page = args.get("page", type=int, default=1)
    # The top played cards follow the period of the whole tab.
    library_range = normalize_period(period)

    library_user = (args.get("lib_user") or "all").strip()
    library_user_id = None
    if library_user != "all":
        try:
            library_user_id = int(library_user)
        except (TypeError, ValueError):
            library_user = "all"

    sort_key = (
        args.get("sort")
        or cookies.get("monitoring_libraries_sort")
        or "last"
    ).strip()
    sort_dir = (
        args.get("dir")
        or cookies.get("monitoring_libraries_dir")
        or "desc"
    ).strip().lower()
    if sort_dir not in ("asc", "desc"):
        sort_dir = "desc"
    if sort_key not in LIBRARY_SORT_COLUMNS:
        sort_key = "last"

    return {
        "page": page,
        "per_page": per_page,
        "offset": (page - 1) * per_page,
        "library_range": library_range,
        "library_user": library_user,
        "library_user_id": library_user_id,
        "sort_key": sort_key,
        "sort_dir": sort_dir,
        "order_sql": (
            f"{LIBRARY_SORT_COLUMNS[sort_key]} "
            f"{'ASC' if sort_dir == 'asc' else 'DESC'}"
        ),
    }


@isolated_read_operation
def load_monitoring_library_table(db, options, growth_period="30d"):
    qualifies = f"""({GROWTH_LIBRARIES}) OR (
        TRIM(l.section_id) <> '' AND EXISTS (
          SELECT 1 FROM media_session_history h
          WHERE h.server_id = l.server_id AND h.library_section_id = l.section_id
        )
    )"""
    count = db.query_one(
        f"""
        SELECT COUNT(*) AS cnt
        FROM libraries l
        JOIN servers s ON s.id = l.server_id
        WHERE {qualifies}
        """
    )
    total_rows = int(dict(count).get("cnt") or 0) if count else 0
    # The most recent stopped_at is unchanged by playback deduplication.
    # Pick that page via the existing index, then compute its totals only.
    # Plays and played time come from the maintained totals when built
    # (core.monitoring.play_totals) instead of a full history recount.
    use_totals = totals_ready(db)
    oldest_period = list(PERIOD_SQL)[-1]
    page_by_last = not use_totals and options.get("sort_key") == "last"
    page_cte = history_join = library_join = ""
    final_limit = "LIMIT ? OFFSET ?"
    if page_by_last:
        direction = "ASC" if options["sort_dir"] == "asc" else "DESC"
        page_cte = f"""
          page_libraries AS MATERIALIZED (
            SELECT l.id, l.server_id, l.section_id,
              (SELECT MAX(h.stopped_at) FROM media_session_history h
               WHERE h.server_id = l.server_id
                 AND h.library_section_id = l.section_id
                 AND TRIM(l.section_id) <> '') AS page_last_stream_at
            FROM libraries l JOIN servers s ON s.id = l.server_id
            WHERE {qualifies}
            ORDER BY page_last_stream_at {direction} NULLS LAST, l.id
            LIMIT ? OFFSET ?
          ),
        """
        history_join = """
          page_libraries page CROSS JOIN media_session_history h
            ON h.server_id = page.server_id AND h.library_section_id = page.section_id
        """
        library_join = "JOIN page_libraries page ON page.id = l.id"
        final_limit = ""
    stats_ctes = f"""lib_stats AS (
          SELECT t.server_id, t.section AS library_section_id,
            (SELECT MAX(h.stopped_at) FROM media_session_history h
             WHERE h.server_id = t.server_id AND h.library_section_id = t.section) AS last_stream_at,
            t.total_plays, t.played_ms
          FROM monitoring_library_totals t
        ),
        period_plays AS (
          SELECT server_id, section AS library_section_id,
            {_period_play_columns()}
          FROM monitoring_library_plays
          WHERE minute >= {period_minute_floor(oldest_period)}
          GROUP BY server_id, section
        )
        """ if use_totals else f"""plays AS (
          SELECT h.server_id,
            CAST(h.library_section_id AS TEXT) AS library_section_id,
            MAX(h.stopped_at) AS stopped_at,
            MIN(strftime('%Y-%m-%d %H:%M', h.started_at)) AS minute,
            (
              CAST(h.server_id AS TEXT) || '|' ||
              CAST(h.media_user_id AS TEXT) || '|' ||
              COALESCE(NULLIF(TRIM(h.media_key), ''), 'no_media') || '|' ||
              strftime('%Y-%m-%d %H:%M', h.started_at)
            ) AS play_key,
            MAX(MIN(
              COALESCE(h.watch_ms, 0),
              CASE WHEN COALESCE(h.duration_ms, 0) > 0
                THEN h.duration_ms
                ELSE COALESCE(h.watch_ms, 0)
              END
            )) AS watch_ms
          FROM {history_join or "media_session_history h"}
          WHERE COALESCE(NULLIF(TRIM(h.library_section_id), ''), '') <> ''
          GROUP BY h.server_id, CAST(h.library_section_id AS TEXT),
            (
              CAST(h.server_id AS TEXT) || '|' ||
              CAST(h.media_user_id AS TEXT) || '|' ||
              COALESCE(NULLIF(TRIM(h.media_key), ''), 'no_media') || '|' ||
              strftime('%Y-%m-%d %H:%M', h.started_at)
            )
        ),
        lib_stats AS (
          SELECT server_id, library_section_id,
            MAX(stopped_at) AS last_stream_at,
            COUNT(*) AS total_plays,
            COALESCE(SUM(watch_ms), 0) AS played_ms
          FROM plays
          GROUP BY server_id, library_section_id
        ),
        period_plays AS (
          SELECT server_id, library_section_id,
            {_period_play_columns()}
          FROM plays
          GROUP BY server_id, library_section_id
        )
        """
    rows = db.query(
        f"""
        WITH {page_cte} {stats_ctes}
        SELECT l.id AS library_id,
          l.section_id AS library_section_id,
          l.name AS library_name,
          s.id AS server_id, s.name AS server_name, s.type AS provider,
          l.type AS media_type,
          (
            SELECT COUNT(DISTINCT mul.media_user_id)
            FROM media_user_libraries mul
            JOIN media_users mu_acc ON mu_acc.id = mul.media_user_id
            WHERE mul.library_id = l.id
              AND LOWER(COALESCE(mu_acc.role, '')) != 'owner'
          ) AS users_with_access,
          l.item_count, ls.last_stream_at, ls.total_plays, ls.played_ms,
          {", ".join(f"pp.plays_{p}, pp.played_ms_{p}" for p in PERIOD_SQL)},
          ({GROWTH_LIBRARIES}) AS growth_supported,
          g.measured_at AS growth_measured_at, g.totals_json AS growth_totals,
          g.last_attempt_at AS growth_last_attempt_at, g.last_error AS growth_last_error
        FROM libraries l
        JOIN servers s ON s.id = l.server_id
        {library_join}
        LEFT JOIN lib_stats ls
          ON ls.server_id = l.server_id
         AND ls.library_section_id = CAST(l.section_id AS TEXT)
        LEFT JOIN period_plays pp
          ON pp.server_id = l.server_id
         AND pp.library_section_id = CAST(l.section_id AS TEXT)
        LEFT JOIN monitoring_library_growth g ON g.library_id = l.id
        WHERE ls.server_id IS NOT NULL OR ({GROWTH_LIBRARIES})
        ORDER BY {options["order_sql"]} NULLS LAST, l.id
        {final_limit}
        """,
        (options["per_page"], options["offset"]),
    )
    libraries = [dict(row) for row in (rows or [])]
    history = {}
    if any(library["growth_totals"] for library in libraries):
        for row in db.query(
            "SELECT library_id, measured_at, total_bytes, missing, total_items "
            "FROM monitoring_library_size_history ORDER BY library_id, measured_at, id"
        ) or []:
            history.setdefault(row["library_id"], []).append(
                (row["measured_at"], row["total_bytes"], row["missing"], row["total_items"]))
    for library in libraries:
        stored_totals = json.loads(library.pop("growth_totals") or "{}")
        # Without a successful scan (none yet, or only failures), no growth.
        library["growth_by_period"] = growth_by_period(
            stored_totals, history.get(library["library_id"], [])) if stored_totals else {}
        # Libraries never played keep no values (sorted last); played ones
        # show 0 over a period without plays.
        played = library.get("total_plays") is not None
        plays_by_period = {"all": [library.get("total_plays"), library.get("played_ms")]}
        for period in PERIOD_SQL:
            plays, played_ms = library.pop(f"plays_{period}"), library.pop(f"played_ms_{period}")
            plays_by_period[period] = [plays or 0, played_ms or 0] if played else [plays, played_ms]
        library["plays_by_period"] = plays_by_period
        library["played_duration"] = format_played_duration(library.get("played_ms"))
        library["growth"] = library["growth_by_period"].get(normalize_period(growth_period))
    return {
        "rows": libraries,
        "total_rows": total_rows,
        "hidden_libraries_count": 0,
    }


@isolated_read_operation
def load_monitoring_library_users(db):
    rows = db.query(
        """
        SELECT DISTINCT vu.id,
          COALESCE(
            NULLIF(TRIM(vu.username), ''),
            NULLIF(TRIM(vu.email), ''),
            'User #' || vu.id
          ) AS label
        FROM media_users mu
        JOIN vodum_users vu ON vu.id = mu.vodum_user_id
        WHERE EXISTS (SELECT 1 FROM media_session_history h WHERE h.media_user_id = mu.id)
        ORDER BY label COLLATE NOCASE
        """
    )
    return [dict(row) for row in (rows or [])]


def build_library_top_filter(options):
    where = ["1=1"]
    params = []
    # Views saved before the shared periods may still hold a former value.
    library_range = normalize_period(options["library_range"])
    if library_range != "all":
        where.append("h.stopped_at >= datetime('now', ?)")
        params.append(LIBRARY_RANGE_SQL[library_range])
    if options["library_user_id"] is not None:
        where.append("vu_ref.id = ?")
        params.append(options["library_user_id"])
    return " AND ".join(where), params


@isolated_read_operation
def _load_monitoring_library_top_rows(db, options):
    where_hist_sql, params_hist = build_library_top_filter(
        options
    )

    top_rows = db.query(
        f"""
        WITH hist AS (
          SELECT
            h.id AS hist_id,
            l.id AS library_id,
            l.name AS library_name,
            l.type AS media_type,
            s.id AS server_id,
            s.name AS server_name,
            s.type AS provider,
            vu_ref.id AS vodum_user_id,
            COALESCE(
              CAST(vu_ref.id AS TEXT),
              'media:' || CAST(h.media_user_id AS TEXT),
              'external:' || NULLIF(TRIM(h.external_user_id), ''),
              'unknown'
            ) AS viewer_key,
            h.media_user_id,
            h.media_key,
            h.raw_json,
            h.poster_ref_json,
            h.backdrop_ref_json,
            CASE
              WHEN LOWER(TRIM(COALESCE(h.media_type, ''))) IN ('serie', 'series', 'show', 'episode', 'tv', 'season')
                   AND TRIM(COALESCE(h.grandparent_title, '')) <> ''
                   AND COALESCE(NULLIF(TRIM(json_extract(h.raw_json, '$.VideoOrTrack.grandparentRatingKey')), ''), '') <> ''
                THEN 2
              WHEN LOWER(TRIM(COALESCE(h.media_type, ''))) NOT IN ('serie', 'series', 'show', 'episode', 'tv', 'season')
                   AND COALESCE(NULLIF(TRIM(h.media_key), ''), '') <> ''
                   AND COALESCE(NULLIF(TRIM(json_extract(h.raw_json, '$.VideoOrTrack.ratingKey')), ''), '') = TRIM(h.media_key)
                THEN 2
              WHEN COALESCE(NULLIF(TRIM(h.poster_ref_json), ''), '') <> ''
                THEN 1
              ELSE 0
            END AS artwork_rank,
            h.stopped_at,
            h.started_at,
            CAST(h.library_section_id AS TEXT) AS history_library_section_id,
            LOWER(TRIM(COALESCE(h.media_type, ''))) AS history_media_type,

            CASE
              WHEN LOWER(TRIM(COALESCE(h.media_type, ''))) IN ('serie', 'series', 'show', 'episode', 'tv', 'season')
                   AND COALESCE(NULLIF(TRIM(json_extract(h.raw_json, '$.VideoOrTrack.grandparentTitle')), ''), '') <> ''
                THEN TRIM(json_extract(h.raw_json, '$.VideoOrTrack.grandparentTitle'))
              WHEN LOWER(TRIM(COALESCE(h.media_type, ''))) NOT IN ('serie', 'series', 'show', 'episode', 'tv', 'season')
                   AND COALESCE(NULLIF(TRIM(h.media_key), ''), '') <> ''
                   AND COALESCE(NULLIF(TRIM(json_extract(h.raw_json, '$.VideoOrTrack.ratingKey')), ''), '') = TRIM(h.media_key)
                   AND COALESCE(NULLIF(TRIM(json_extract(h.raw_json, '$.VideoOrTrack.title')), ''), '') <> ''
                THEN TRIM(json_extract(h.raw_json, '$.VideoOrTrack.title'))
              WHEN LOWER(TRIM(COALESCE(h.media_type, ''))) IN ('serie', 'series', 'show', 'episode', 'tv', 'season')
                THEN TRIM(COALESCE(h.grandparent_title, 'Unknown'))
              ELSE TRIM(COALESCE(h.title, 'Unknown'))
            END AS display_title,

            CASE
              WHEN LOWER(TRIM(COALESCE(h.media_type, ''))) IN ('serie', 'series', 'show', 'episode', 'tv', 'season')
                   AND s.type = 'plex'
                   AND COALESCE(NULLIF(TRIM(json_extract(h.raw_json, '$.VideoOrTrack.grandparentRatingKey')), ''), '') <> ''
                THEN 'server:' || CAST(h.server_id AS TEXT) || '|series-id:' ||
                     TRIM(json_extract(h.raw_json, '$.VideoOrTrack.grandparentRatingKey'))
              WHEN LOWER(TRIM(COALESCE(h.media_type, ''))) IN ('serie', 'series', 'show', 'episode', 'tv', 'season')
                   AND s.type = 'jellyfin'
                   AND COALESCE(NULLIF(TRIM(json_extract(h.raw_json, '$.NowPlayingItem.SeriesId')), ''), '') <> ''
                THEN 'server:' || CAST(h.server_id AS TEXT) || '|series-id:' ||
                     TRIM(json_extract(h.raw_json, '$.NowPlayingItem.SeriesId'))
              WHEN LOWER(TRIM(COALESCE(h.media_type, ''))) IN ('serie', 'series', 'show', 'episode', 'tv', 'season')
                   AND TRIM(COALESCE(h.grandparent_title, '')) <> ''
                THEN 'server:' || CAST(h.server_id AS TEXT) || '|series-title:' || LOWER(TRIM(h.grandparent_title))
              WHEN NULLIF(TRIM(h.media_key), '') IS NOT NULL
                THEN 'server:' || CAST(h.server_id AS TEXT) || '|media:' || TRIM(h.media_key)
              ELSE 'server:' || CAST(h.server_id AS TEXT) || '|title:' || LOWER(TRIM(COALESCE(h.title, 'Unknown')))
            END AS media_group_key,

            CASE
              WHEN COALESCE(NULLIF(TRIM(h.session_key), ''), '') <> ''
                THEN CAST(h.server_id AS TEXT) || '|session:' || TRIM(h.session_key) ||
                     '|started:' || COALESCE(h.started_at, '')
              ELSE CAST(h.server_id AS TEXT) || '|viewer:' ||
                   COALESCE(CAST(h.media_user_id AS TEXT), NULLIF(TRIM(h.external_user_id), ''), 'unknown') ||
                   '|media:' || COALESCE(NULLIF(TRIM(h.media_key), ''), 'no_media') ||
                   '|started:' || COALESCE(h.started_at, '') ||
                   '|client:' || LOWER(TRIM(COALESCE(h.client_name, '')))
            END AS play_key

          FROM media_session_history h
          JOIN libraries l
            ON l.server_id = h.server_id
           AND CAST(l.section_id AS TEXT) = CAST(h.library_section_id AS TEXT)
          JOIN servers s
            ON s.id = l.server_id
          LEFT JOIN media_users mu_ref
            ON mu_ref.id = h.media_user_id
          LEFT JOIN vodum_users vu_ref
            ON vu_ref.id = mu_ref.vodum_user_id
          WHERE {where_hist_sql}
            AND COALESCE(NULLIF(TRIM(h.library_section_id), ''), '') <> ''
        ),
        plays_ranked AS (
          SELECT
            h.hist_id,
            h.library_id,
            h.library_name,
            h.media_type,
            h.server_id,
            h.server_name,
            h.provider,
            h.vodum_user_id,
            h.viewer_key,
            h.media_key,
            h.raw_json,
            h.poster_ref_json,
            h.backdrop_ref_json,
            h.artwork_rank,
            h.stopped_at,
            h.display_title,
            h.media_group_key,
            h.play_key,
            ROW_NUMBER() OVER (
              PARTITION BY h.play_key
              ORDER BY h.stopped_at DESC, h.hist_id DESC
            ) AS rn
          FROM hist h
        ),
        plays AS (
          SELECT
            hist_id,
            library_id,
            library_name,
            media_type,
            server_id,
            server_name,
            provider,
            vodum_user_id,
            viewer_key,
            media_key,
            raw_json,
            poster_ref_json,
            backdrop_ref_json,
            artwork_rank,
            stopped_at,
            display_title,
            media_group_key
          FROM plays_ranked
          WHERE rn = 1
        ),
        media_agg AS (
          SELECT
            library_id,
            library_name,
            media_type,
            server_id,
            server_name,
            provider,
            media_group_key,
            COUNT(*) AS plays,
            COUNT(DISTINCT viewer_key) AS user_count,
            MAX(stopped_at) AS last_play_at
          FROM plays
          GROUP BY
            library_id,
            library_name,
            media_type,
            server_id,
            server_name,
            provider,
            media_group_key
        ),
        latest_snapshots AS (
          SELECT
            hist_id,
            library_id,
            media_group_key,
            display_title,
            media_key,
            raw_json,
            poster_ref_json,
            backdrop_ref_json,
            artwork_rank,
            ROW_NUMBER() OVER (
              PARTITION BY library_id, media_group_key
              ORDER BY artwork_rank DESC, stopped_at DESC, hist_id DESC
            ) AS rn
          FROM plays
        ),
        ranked AS (
          SELECT
            m.library_id,
            m.library_name,
            m.media_type,
            m.server_id,
            m.server_name,
            m.provider,
            m.media_group_key,
            COALESCE(ls.display_title, 'Unknown') AS display_title,
            ls.hist_id AS hist_id,
            ls.media_key AS media_key,
            m.plays,
            m.user_count,
            m.last_play_at,
            ls.raw_json,
            ls.poster_ref_json,
            ls.backdrop_ref_json,
            ROW_NUMBER() OVER (
              PARTITION BY m.library_id
              ORDER BY m.plays DESC, m.user_count DESC, m.last_play_at DESC, COALESCE(ls.display_title, 'Unknown') ASC
            ) AS row_in_library
          FROM media_agg m
          LEFT JOIN latest_snapshots ls
            ON ls.library_id = m.library_id
           AND ls.media_group_key = m.media_group_key
           AND ls.rn = 1
        )
        SELECT
          library_id,
          library_name,
          media_type,
          server_id,
          server_name,
          provider,
          media_group_key,
          display_title,
          hist_id,
          media_key,
          plays,
          user_count,
          last_play_at,
          raw_json,
          poster_ref_json,
          backdrop_ref_json,
          row_in_library
        FROM ranked
        WHERE row_in_library <= 6
        ORDER BY library_name COLLATE NOCASE, row_in_library ASC
        """,
        tuple(params_hist),
    )

    return [dict(r) for r in (top_rows or [])]


def load_monitoring_library_top_cards(db, options):
    # Artwork normalization persists repaired refs; keep it outside the reader.
    db_path = getattr(db, "db_path", None)
    if db_path:
        key = ("monitoring:library-top", db_path, options["library_range"], options["library_user_id"])
        top_rows = cached_aggregate(key, 60, lambda: _load_monitoring_library_top_rows(db, options))
    else:
        top_rows = _load_monitoring_library_top_rows(db, options)

    return build_library_top_cards(db, top_rows)


def build_library_top_cards(db, top_rows):
    cards_by_library = {}
    for r in top_rows:
        card = cards_by_library.get(r["library_id"])
        if not card:
            card = {
                "library_id": r["library_id"],
                "library_name": r["library_name"],
                "server_name": r["server_name"],
                "media_type": r.get("media_type"),
                "items": [],
                "total_plays": 0,
                "total_users": 0,
            }
            cards_by_library[r["library_id"]] = card

        item = dict(r)
        item["poster_url"] = build_history_poster_url(item, db)
        item["backdrop_url"] = build_history_backdrop_url(item, db) or item["poster_url"]

        card["items"].append(item)
        card["total_plays"] += int(item.get("plays") or 0)

    library_top_cards = list(cards_by_library.values())

    for card in library_top_cards:
        card["total_users"] = sum(int(x.get("user_count") or 0) for x in card["items"])

    library_top_cards.sort(
        key=lambda c: (
            -(c.get("total_plays") or 0),
            str(c.get("library_name") or "").lower(),
        )
    )
    return library_top_cards


def build_monitoring_library_pagination(total_rows, options, build_url):
    page = options["page"]
    per_page = options["per_page"]
    total_pages = max(1, (total_rows + per_page - 1) // per_page)
    return {
        "page": page,
        "total_pages": total_pages,
        "total_rows": total_rows,
        "first_url": build_url(1),
        "prev_url": build_url(page - 1),
        "next_url": build_url(page + 1),
        "last_url": build_url(total_pages),
    }
