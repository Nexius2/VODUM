"""Incremental play totals for the Monitoring Users and Libraries views.

The two views show, for every user group and every library, the number of
distinct plays and the time watched over the whole history. Recounting the
full history every few minutes does not scale (millions of rows, slow disks),
so the totals are kept up to date instead:

* triggers record which (server, media user, start minute) changed in
  media_session_history, and which user groups changed in media_users;
* the refresh task recomputes only those plays from the history, under the
  writer lock, and moves the totals by the difference;
* a full rebuild, one user group or media user at a time, runs on first use
  and after large changes (imports, purges). It reads a dedicated read-only
  snapshot, so pages and collectors are not blocked while it computes.

Play rules are the ones of the former queries: one play per server, user
group (or media user for libraries), media and start minute, counting the
longest capped watch time of its rows. Rows without media user are counted
per media and minute instead of as one single play per library.
"""

import sqlite3
import time
from contextlib import nullcontext

MINUTE = "COALESCE(strftime('%Y-%m-%d %H:%M', h.started_at), '')"
MEDIA = "COALESCE(NULLIF(TRIM(h.media_key), ''), 'no_media')"
WATCH = ("MIN(COALESCE(h.watch_ms, 0), CASE WHEN COALESCE(h.duration_ms, 0) > 0 "
         "THEN h.duration_ms ELSE COALESCE(h.watch_ms, 0) END)")
SECTION_OK = "COALESCE(NULLIF(TRIM(h.library_section_id), ''), '') <> ''"
# History rows without media user are stored under this user key.
NO_USER = 0
# Above this many pending changes, the affected users are rebuilt instead.
MAX_PENDING_CHANGES = 20000
CHANGES_PER_TRANSACTION = 200
# A rebuild unit (one user group or media user) may take this long on a slow
# disk; the run does not start a new unit once its own budget is spent.
UNIT_BUDGET_SECONDS = 10 * 60
BUDGET_CHECK_INTERVAL_OPS = 1_000_000
# Monitoring snapshot kinds reading these totals; they wait for the first build.
VIEW_KINDS = ('libraries', 'tab_users')

TABLES = (
    """CREATE TABLE IF NOT EXISTS monitoring_user_plays (
        group_key TEXT NOT NULL, server_id INTEGER NOT NULL, minute TEXT NOT NULL,
        media TEXT NOT NULL, watch_ms INTEGER NOT NULL,
        PRIMARY KEY (group_key, server_id, minute, media)) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS monitoring_user_totals (
        group_key TEXT PRIMARY KEY, total_plays INTEGER NOT NULL, watch_ms INTEGER NOT NULL) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS monitoring_library_plays (
        user_key INTEGER NOT NULL, server_id INTEGER NOT NULL, minute TEXT NOT NULL,
        section TEXT NOT NULL, media TEXT NOT NULL, watch_ms INTEGER NOT NULL,
        PRIMARY KEY (user_key, server_id, minute, section, media)) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS monitoring_library_totals (
        server_id INTEGER NOT NULL, section TEXT NOT NULL,
        total_plays INTEGER NOT NULL, played_ms INTEGER NOT NULL,
        PRIMARY KEY (server_id, section)) WITHOUT ROWID""",
    # Monitoring periods (7 days, 30 days...) read the recent plays only.
    "CREATE INDEX IF NOT EXISTS idx_monitoring_user_plays_minute ON monitoring_user_plays(minute)",
    "CREATE INDEX IF NOT EXISTS idx_monitoring_library_plays_minute ON monitoring_library_plays(minute)",
    """CREATE TABLE IF NOT EXISTS monitoring_play_changes (
        id INTEGER PRIMARY KEY AUTOINCREMENT, server_id INTEGER NOT NULL, user_key INTEGER NOT NULL,
        group_key TEXT NOT NULL, minute TEXT NOT NULL, raw_minute TEXT NOT NULL,
        UNIQUE (server_id, user_key, minute, raw_minute, group_key))""",
    """CREATE TABLE IF NOT EXISTS monitoring_play_rebuild (
        unit TEXT PRIMARY KEY, requested INTEGER NOT NULL DEFAULT 1) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS monitoring_play_state (
        id INTEGER PRIMARY KEY CHECK (id = 1), seeded INTEGER NOT NULL DEFAULT 0,
        ready INTEGER NOT NULL DEFAULT 0, ready_at TEXT)""",
)


def _group_of(alias):
    return (f"CASE WHEN {alias}.vodum_user_id IS NOT NULL THEN 'v:' || {alias}.vodum_user_id "
            f"ELSE 'm:' || {alias}.id END")


def _request_rebuild(unit_sql):
    # Trigger bodies avoid OR IGNORE / upsert: the statement that fires them
    # (or a foreign key action) may impose its own conflict policy.
    return (f"""UPDATE monitoring_play_rebuild SET requested = requested + 1 WHERE unit = {unit_sql};
        INSERT INTO monitoring_play_rebuild(unit) SELECT {unit_sql}
        WHERE NOT EXISTS (SELECT 1 FROM monitoring_play_rebuild WHERE unit = {unit_sql});""")


def ensure_schema(cursor):
    for statement in TABLES:
        cursor.execute(statement)
    cursor.execute("INSERT OR IGNORE INTO monitoring_play_state(id) VALUES(1)")

    def change(record):
        values = {
            'server_id': f'{record}.server_id',
            'user_key': f'COALESCE({record}.media_user_id, {NO_USER})',
            'group_key': f"COALESCE((SELECT {_group_of('mu')} FROM media_users mu WHERE mu.id = {record}.media_user_id), '')",
            'minute': f"COALESCE(strftime('%Y-%m-%d %H:%M', {record}.started_at), '')",
            'raw_minute': f"COALESCE(substr({record}.started_at, 1, 16), '')",
        }
        same = ' AND '.join(f'c.{column} = {value}' for column, value in values.items())
        return f"""INSERT INTO monitoring_play_changes({', '.join(values)})
            SELECT {', '.join(values.values())}
            WHERE NOT EXISTS (SELECT 1 FROM monitoring_play_changes c WHERE {same});"""

    columns = ('server_id', 'media_user_id', 'media_key', 'started_at', 'watch_ms', 'duration_ms',
               'library_section_id')
    changed = ' OR '.join(f'OLD.{column} IS NOT NEW.{column}' for column in columns)
    for event, records, condition in (('INSERT', ('NEW',), ''), ('DELETE', ('OLD',), ''),
                                      ('UPDATE', ('OLD', 'NEW'), ' WHEN ' + changed)):
        body = '\n'.join(change(record) for record in records)
        cursor.execute(f"""CREATE TRIGGER IF NOT EXISTS monitoring_play_history_{event.lower()}
            AFTER {event} ON media_session_history{condition} BEGIN {body} END""")

    # A media user joining or leaving a VODUM user moves its plays between groups.
    for event, records, condition in (
        ('INSERT', ('NEW',), ''), ('DELETE', ('OLD',), ''),
        ('UPDATE', ('OLD', 'NEW'), ' WHEN OLD.vodum_user_id IS NOT NEW.vodum_user_id OR OLD.id IS NOT NEW.id'),
    ):
        body = '\n'.join(_request_rebuild(f"'g:' || {_group_of(record)}") for record in records)
        cursor.execute(f"""CREATE TRIGGER IF NOT EXISTS monitoring_play_users_{event.lower()}
            AFTER {event} ON media_users{condition} BEGIN {body} END""")


def totals_ready(db):
    """Whether the views can read the totals (built at least once)."""
    try:
        row = db.query_one("SELECT ready FROM monitoring_play_state WHERE id = 1")
    except sqlite3.OperationalError:
        return False
    return bool(row and row["ready"])


# --- Recompute from the history ---------------------------------------------

def _minute_ranges(minute, raw_minute):
    prefixes = sorted({value for value in (minute, raw_minute) if value})
    sql = ' OR '.join('(h.started_at >= ? AND h.started_at < ?)' for _ in prefixes)
    params = [bound for prefix in prefixes for bound in (prefix, prefix + ';')]
    return f'({sql})' if sql else '1=1', params


def _user_condition(user_key):
    if int(user_key) == NO_USER:
        return 'h.media_user_id IS NULL', []
    return 'h.media_user_id = ?', [int(user_key)]


def _members(cursor, group_key):
    kind, _, value = str(group_key).partition(':')
    if kind == 'v' and value.lstrip('-').isdigit():
        rows = cursor.execute('SELECT id FROM media_users WHERE vodum_user_id = ?', (int(value),)).fetchall()
    elif kind == 'm' and value.isdigit():
        rows = cursor.execute('SELECT id FROM media_users WHERE id = ? AND vodum_user_id IS NULL',
                              (int(value),)).fetchall()
    else:
        rows = []
    return [int(row[0]) for row in rows]


def _current_group(cursor, user_key):
    if int(user_key) == NO_USER:
        return ''
    row = cursor.execute(f"SELECT {_group_of('mu')} FROM media_users mu WHERE mu.id = ?",
                         (int(user_key),)).fetchone()
    return row[0] if row else ''


def _library_rows(cursor, user_key, extra_sql='1=1', extra_params=()):
    user_sql, user_params = _user_condition(user_key)
    return cursor.execute(f"""
        SELECT h.server_id, {MINUTE} AS minute, CAST(h.library_section_id AS TEXT) AS section,
               {MEDIA} AS media, MAX({WATCH}) AS watch_ms
        FROM media_session_history h
        WHERE {user_sql} AND {extra_sql} AND {SECTION_OK}
        GROUP BY h.server_id, minute, section, media""", (*user_params, *extra_params)).fetchall()


def _user_rows(cursor, members, extra_sql='1=1', extra_params=()):
    if not members:
        return []
    marks = ','.join('?' for _ in members)
    return cursor.execute(f"""
        SELECT h.server_id, {MINUTE} AS minute, {MEDIA} AS media, MAX({WATCH}) AS watch_ms
        FROM media_session_history h
        WHERE h.media_user_id IN ({marks}) AND {extra_sql}
        GROUP BY h.server_id, minute, media""", (*members, *extra_params)).fetchall()


# --- Write plays and move totals ---------------------------------------------

def _move_user_total(cursor, group_key, plays, watch_ms):
    if not plays and not watch_ms:
        return
    cursor.execute("""INSERT INTO monitoring_user_totals(group_key, total_plays, watch_ms) VALUES(?, ?, ?)
        ON CONFLICT(group_key) DO UPDATE SET total_plays = total_plays + excluded.total_plays,
                                             watch_ms = watch_ms + excluded.watch_ms""",
                   (group_key, plays, watch_ms))
    cursor.execute("DELETE FROM monitoring_user_totals WHERE group_key = ? AND total_plays <= 0", (group_key,))


def _move_library_totals(cursor, deltas):
    for (server_id, section), (plays, played_ms) in deltas.items():
        if not plays and not played_ms:
            continue
        cursor.execute("""INSERT INTO monitoring_library_totals(server_id, section, total_plays, played_ms)
            VALUES(?, ?, ?, ?) ON CONFLICT(server_id, section) DO UPDATE SET
              total_plays = total_plays + excluded.total_plays, played_ms = played_ms + excluded.played_ms""",
                       (server_id, section, plays, played_ms))
        cursor.execute("DELETE FROM monitoring_library_totals WHERE server_id = ? AND section = ? AND total_plays <= 0",
                       (server_id, section))


def _replace_user_plays(cursor, group_key, rows, where_sql='', where_params=()):
    scope = f"group_key = ? {where_sql}"
    params = (group_key, *where_params)
    old = cursor.execute(f"SELECT COUNT(*), COALESCE(SUM(watch_ms), 0) FROM monitoring_user_plays WHERE {scope}",
                         params).fetchone()
    cursor.execute(f"DELETE FROM monitoring_user_plays WHERE {scope}", params)
    cursor.executemany("INSERT INTO monitoring_user_plays(group_key, server_id, minute, media, watch_ms) "
                       "VALUES(?, ?, ?, ?, ?)",
                       ((group_key, row[0], row[1], row[2], int(row[3] or 0)) for row in rows))
    new_watch = sum(int(row[3] or 0) for row in rows)
    _move_user_total(cursor, group_key, len(rows) - int(old[0]), new_watch - int(old[1]))


def _replace_library_plays(cursor, user_key, rows, where_sql='', where_params=()):
    scope = f"user_key = ? {where_sql}"
    params = (int(user_key), *where_params)
    deltas = {}
    for server_id, section, plays, played_ms in cursor.execute(
            f"""SELECT server_id, section, COUNT(*), COALESCE(SUM(watch_ms), 0)
                FROM monitoring_library_plays WHERE {scope} GROUP BY server_id, section""", params):
        deltas[(server_id, section)] = [-int(plays), -int(played_ms)]
    cursor.execute(f"DELETE FROM monitoring_library_plays WHERE {scope}", params)
    cursor.executemany("INSERT INTO monitoring_library_plays(user_key, server_id, minute, section, media, watch_ms) "
                       "VALUES(?, ?, ?, ?, ?, ?)",
                       ((int(user_key), row[0], row[1], row[2], row[3], int(row[4] or 0)) for row in rows))
    for row in rows:
        delta = deltas.setdefault((row[0], row[2]), [0, 0])
        delta[0] += 1
        delta[1] += int(row[4] or 0)
    _move_library_totals(cursor, deltas)


def _apply_change(cursor, change):
    server_id, user_key, group_key = change['server_id'], change['user_key'], change['group_key']
    minute, raw_minute = change['minute'], change['raw_minute']
    range_sql, range_params = _minute_ranges(minute, raw_minute)
    scope_sql = f"h.server_id = ? AND {range_sql} AND {MINUTE} = ?"
    scope_params = (server_id, *range_params, minute)
    play_scope = "AND server_id = ? AND minute = ?"
    rows = _library_rows(cursor, user_key, scope_sql, scope_params)
    _replace_library_plays(cursor, user_key, [(r[0], r[1], r[2], r[3], r[4]) for r in rows],
                           play_scope, (server_id, minute))
    for group in {group_key, _current_group(cursor, user_key)} - {''}:
        rows = _user_rows(cursor, _members(cursor, group), scope_sql, scope_params)
        _replace_user_plays(cursor, group, [(r[0], r[1], r[2], r[3]) for r in rows],
                            play_scope, (server_id, minute))


# --- Refresh -------------------------------------------------------------------

def _seed(db):
    """Queue a rebuild of every user group and every media user with history."""
    keys = []
    snapshot = getattr(db, 'readonly_snapshot', None)
    with snapshot() if snapshot else nullcontext(db) as reader:
        connection = getattr(reader, 'connection', None) or reader.conn
        last = None
        while True:
            # One index seek per distinct media user, never a full scan.
            if last is None:
                row = connection.execute("SELECT MIN(media_user_id) FROM media_session_history").fetchone()
            else:
                row = connection.execute("SELECT MIN(media_user_id) FROM media_session_history WHERE media_user_id > ?",
                                         (last,)).fetchone()
            if not row or row[0] is None:
                break
            last = int(row[0])
            keys.append(last)
        has_unknown = connection.execute(
            "SELECT 1 FROM media_session_history WHERE media_user_id IS NULL LIMIT 1").fetchone() is not None
    units = [f'u:{key}' for key in keys] + ([f'u:{NO_USER}'] if has_unknown else [])
    with db.transaction() as cursor:
        cursor.executemany("INSERT OR IGNORE INTO monitoring_play_rebuild(unit) VALUES(?)", ((unit,) for unit in units))
        cursor.execute(f"""INSERT OR IGNORE INTO monitoring_play_rebuild(unit)
            SELECT DISTINCT 'g:' || {_group_of('mu')} FROM media_users mu""")
        cursor.execute("UPDATE monitoring_play_state SET seeded = 1 WHERE id = 1")


def _fold_changes_into_rebuilds(db):
    """Too many changes (import, purge): rebuild the users concerned instead."""
    with db.transaction() as cursor:
        cursor.execute("""INSERT INTO monitoring_play_rebuild(unit)
            SELECT DISTINCT 'u:' || user_key FROM monitoring_play_changes WHERE true
            ON CONFLICT(unit) DO UPDATE SET requested = requested + 1""")
        cursor.execute(f"""INSERT INTO monitoring_play_rebuild(unit)
            SELECT unit FROM (
              SELECT 'g:' || group_key AS unit FROM monitoring_play_changes WHERE group_key <> ''
              UNION SELECT 'g:' || {_group_of('mu')} FROM monitoring_play_changes c
                JOIN media_users mu ON mu.id = c.user_key
            ) WHERE true
            ON CONFLICT(unit) DO UPDATE SET requested = requested + 1""")
        cursor.execute("DELETE FROM monitoring_play_changes")


def _process_changes(db, deadline):
    while time.monotonic() < deadline:
        with db.transaction() as cursor:
            cursor.row_factory = sqlite3.Row
            changes = cursor.execute("SELECT * FROM monitoring_play_changes ORDER BY id LIMIT ?",
                                     (CHANGES_PER_TRANSACTION,)).fetchall()
            for change in changes:
                _apply_change(cursor, change)
            if changes:
                cursor.execute("DELETE FROM monitoring_play_changes WHERE id <= ?", (changes[-1]['id'],))
        if len(changes) < CHANGES_PER_TRANSACTION:
            return True
    return False


def _rebuild_unit(db, unit, requested):
    kind, _, value = unit.partition(':')
    snapshot = getattr(db, 'readonly_snapshot', None)
    started = time.monotonic()
    with snapshot() if snapshot else nullcontext(db) as reader:
        connection = getattr(reader, 'connection', None)
        cursor = connection.cursor() if connection is not None else db.conn.cursor()
        if connection is not None:
            connection.set_progress_handler(
                lambda: int(time.monotonic() - started >= UNIT_BUDGET_SECONDS), BUDGET_CHECK_INTERVAL_OPS)
        try:
            if kind == 'g':
                rows = [tuple(row) for row in _user_rows(cursor, _members(cursor, value))]
            elif kind == 'u' and value.isdigit():
                rows = [tuple(row) for row in _library_rows(cursor, int(value))]
            else:
                rows = None
        finally:
            if connection is not None:
                connection.set_progress_handler(None, 0)
            cursor.close()
    with db.transaction() as cursor:
        if kind == 'g':
            _replace_user_plays(cursor, value, rows)
        elif rows is not None:
            _replace_library_plays(cursor, int(value), rows)
        # A request made after the snapshot keeps the unit queued.
        cursor.execute("DELETE FROM monitoring_play_rebuild WHERE unit = ? AND requested = ?", (unit, requested))


def refresh(db, *, budget_seconds=30, log=None):
    """Bring the totals up to date. Returns whether the views may read them."""
    deadline = time.monotonic() + budget_seconds
    state = db.query_one("SELECT seeded, ready FROM monitoring_play_state WHERE id = 1")
    if not state:
        return False
    if not state['seeded']:
        _seed(db)
    pending = db.query_one("SELECT COUNT(*) AS n FROM monitoring_play_changes")
    if pending and pending['n'] > MAX_PENDING_CHANGES:
        _fold_changes_into_rebuilds(db)
    changes_done = _process_changes(db, deadline)
    rebuilt = failed = 0
    while changes_done and time.monotonic() < deadline:
        row = db.query_one("SELECT unit, requested FROM monitoring_play_rebuild ORDER BY unit LIMIT 1 OFFSET ?",
                           (failed,))
        if not row:
            break
        try:
            _rebuild_unit(db, row['unit'], row['requested'])
            rebuilt += 1
        except sqlite3.OperationalError as exc:
            if str(exc).lower() != 'interrupted':
                raise
            # Too long for one run: keep it queued and go on with the others.
            failed += 1
            if log:
                log('warning', f"Monitoring play totals: rebuild of {row['unit']} exceeded "
                               f"{UNIT_BUDGET_SECONDS}s; retried on the next run")
    remaining = db.query_one("SELECT COUNT(*) AS n FROM monitoring_play_rebuild")
    if not state['ready'] and changes_done and not remaining['n']:
        db.execute("UPDATE monitoring_play_state SET ready = 1, ready_at = CURRENT_TIMESTAMP WHERE id = 1")
        return True
    return bool(state['ready'])
