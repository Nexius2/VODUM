"""Sagas: one collection per TMDb collection, replacing the server's own ones.

Plex (Plex Movie agent) and Jellyfin can create their own collections from
TMDb. They often leave duplicates ("Agatha" and "Agatha - Saga"). This model
regroups the films of the library by TMDb collection and, only once the admin
has turned the server option off, replaces those origin collections.

Safety rules:
- the run stops before any change while the server option is on, or unread;
- a dry run (the default) and a preview only describe what would happen;
- an origin collection is deleted only when all its films belong to the saga
  VODUM publishes and its name matches that saga, or when the admin ticked it;
  smart collections, VODUM collections and Jellyfin collections shared with
  other libraries are never deleted;
- only collection objects are deleted, never media.
"""
import json
import os
import re
import time
import unicodedata
import uuid

import requests

from core.collection_inventory import CachedCollectionMedia
from core.collections_media import media_adapter, CollectionOwnershipError
from core.collections_ordering import order_media
from core.collections_portraits import portrait_path
from core.collections_repository import CollectionRunCancelled, collection_settings, stamp
from core.collections_streaming_source import StreamingSource
from secret_store import decrypt_secret

PUBLICATION_BUDGET_SECONDS = 10 * 60
LOOKUP_BUDGET_SECONDS = 120
MIN_ITEMS_DEFAULT = 2
PLAN_CACHE_PREFIX = 'sagas-plan-v1'
MAX_CHOICES = 5000
OFF, ON, UNKNOWN = 'off', 'on', 'unknown'

# Words that only say "this is a collection" in the languages VODUM supports.
GENERIC_WORDS = {
    'saga', 'sagas', 'collection', 'collections', 'coffret', 'integrale', 'trilogie', 'trilogy', 'trilogia',
    'quadrilogie', 'tetralogie', 'serie', 'series', 'film', 'films', 'movie', 'movies', 'reihe', 'filmreihe',
    'sammlung', 'filmsammlung', 'kollektion', 'coleccion', 'colecciones', 'collezione', 'raccolta',
    'the', 'la', 'le', 'les', 'l', 'de', 'du', 'des', 'd', 'of', 'die', 'der', 'das', 'el', 'los', 'las',
    'il', 'lo', 'gli', 'i', 'a', 'and', 'et', 'und', 'y', 'e',
}


class SagaLookupDeferred(Exception):
    """Only uncached network lookups are subject to the per-run budget."""


def title_words(value):
    text = ''.join(char for char in unicodedata.normalize('NFKD', str(value or '')).casefold()
                   if not unicodedata.combining(char))
    # "A.R.C.H.I.E." and "L'Âge de glace": dots and apostrophes join letters.
    text = re.sub(r"[.'’`]", '', text)
    return {word for word in re.split(r'[^0-9a-z]+', text) if word and word not in GENERIC_WORDS}


def names_match(origin_title, saga_title):
    """'Agatha', 'Agatha - Saga' and 'Agatha Christie - Saga' name the same saga."""
    origin, saga = title_words(origin_title), title_words(saga_title)
    return bool(origin and saga) and (origin <= saga or saga <= origin)


def plan_cache_key(instance_id):
    return json.dumps([PLAN_CACHE_PREFIX, str(instance_id)])


def load_plan(db, instance_id):
    row = db.query_one('SELECT data_json,updated_at FROM collection_discovery_cache WHERE cache_key=?',
                       (plan_cache_key(instance_id),))
    if not row:
        return None
    return {**json.loads(row['data_json']), 'updated_at': row['updated_at']}


def save_plan(db, instance_id, plan):
    db.execute('''INSERT INTO collection_discovery_cache(cache_key,data_json,updated_at) VALUES(?,?,?)
        ON CONFLICT(cache_key) DO UPDATE SET data_json=excluded.data_json,updated_at=excluded.updated_at''',
               (plan_cache_key(instance_id), json.dumps(plan), stamp()))


def choice_ids(values):
    if values is None:
        return []
    if not isinstance(values, list) or len(values) > MAX_CHOICES:
        raise ValueError('collections.invalid_configuration')
    result = []
    for value in values:
        if not isinstance(value, (str, int)) or isinstance(value, bool):
            raise ValueError('collections.invalid_configuration')
        value = str(value).strip()
        if not value or len(value) > 100:
            raise ValueError('collections.invalid_configuration')
        result.append(value)
    return list(dict.fromkeys(result))


def auto_collections_status(adapter):
    status = adapter.auto_collections()
    if not isinstance(status, dict) or status.get('state') not in (OFF, ON, UNKNOWN):
        return {'state': UNKNOWN, 'setting': None, 'value': None}
    return status


def blocking_error(status):
    return None if status.get('state') == OFF else (
        'collections.sagas_auto_collections_on' if status.get('state') == ON
        else 'collections.sagas_auto_collections_unknown')


def read_library_status(db, library_id, adapter_factory=media_adapter):
    """Live read of the server option for one library. Never raises."""
    library = db.query_one('SELECT * FROM libraries WHERE id=?', (library_id,))
    if not library:
        return {'state': UNKNOWN, 'setting': None, 'value': None, 'error': 'collections.invalid_library'}
    library = dict(library)
    server = dict(db.query_one('SELECT * FROM servers WHERE id=?', (library['server_id'],)))
    adapter = None
    try:
        adapter = adapter_factory(server, library)
        return auto_collections_status(adapter)
    except Exception as exc:
        from core.error_reporting import log_handled_failure
        log_handled_failure('collections.sagas.status', level='warning', library_id=library['id'])
        return {'state': UNKNOWN, 'setting': None, 'value': None, 'error': 'collections.sagas_status_failed',
                'error_type': type(exc).__name__}
    finally:
        if adapter is not None:
            try:
                adapter.close()
            except Exception:
                pass


def ensure_auto_collections_off(db, library_id, adapter_factory=media_adapter):
    status = read_library_status(db, library_id, adapter_factory)
    code = blocking_error(status)
    if code:
        raise ValueError(code)
    return status


class SagaSource(StreamingSource):
    deadline = float('inf')
    lookups = 0

    def before_lookup(self):
        if time.monotonic() >= self.deadline:
            raise SagaLookupDeferred()

    def saga(self, tmdb_id):
        """TMDb collection of a film, named in the configured language. {} when none."""
        def load():
            self.before_lookup()
            try:
                data = self.tmdb('/movie/' + str(int(tmdb_id)))
            except requests.HTTPError as exc:
                if getattr(getattr(exc, 'response', None), 'status_code', None) == 404:
                    return {'missing': True}
                raise
            if data.get('id') != int(tmdb_id):
                raise ValueError('collections.sagas_lookup_invalid')
            self.lookups += 1
            part = data.get('belongs_to_collection')
            if not isinstance(part, dict) or type(part.get('id')) is not int or part['id'] <= 0:
                return {}
            return {'id': part['id'], 'name': str(part.get('name') or '').strip(),
                    'poster_path': portrait_path(part.get('poster_path'))}
        return self.cached(['saga-membership-v1', int(tmdb_id), self.language], 24 * 30, load)


def run_sagas(db, instance, *, kind='sync', heartbeat=lambda: None, adapter_factory=media_adapter,
              source_factory=SagaSource, lookup_budget_seconds=LOOKUP_BUDGET_SECONDS,
              publication_budget_seconds=PUBLICATION_BUDGET_SECONDS, clock=time.monotonic):
    started = clock()
    config = json.loads(instance['config_json'])
    config.update(sort='release', native_release_order=True, limit=0)
    if config.get('arr_enabled') or config['mode'] == 'arr':
        raise ValueError('collections.releases_no_arr')
    preview = kind == 'preview'
    dry_run = config.get('dry_run', True) is not False
    simulate = preview or dry_run
    minimum = max(2, int(config.get('min_items') or MIN_ITEMS_DEFAULT))
    replace_origin = config.get('replace_origin', True) is not False
    keep_ids = set(choice_ids(config.get('origin_keep')))
    remove_ids = set(choice_ids(config.get('origin_remove'))) - keep_ids
    library = dict(db.query_one('SELECT * FROM libraries WHERE id=?', (instance['library_id'],)))
    server = dict(db.query_one('SELECT * FROM servers WHERE id=?', (library['server_id'],)))
    if library['type'] not in ('movie', 'movies', 'film', 'films'):
        raise ValueError('collections.invalid_library')
    result = {'people': [], 'present': 0, 'missing': 0, 'arr_requests': 0, 'errors': [], 'warnings': [],
              'preview': preview, 'diagnostics': {'dry_run': dry_run and not preview}, 'stage': 'inventory'}
    adapter = source = None

    def get_adapter():
        nonlocal adapter
        if adapter is None:
            adapter = CachedCollectionMedia(db, server, library) if adapter_factory is media_adapter else adapter_factory(server, library)
            adapter.heartbeat = heartbeat
        return adapter

    def progress(stage):
        result['stage'] = stage
        heartbeat()
        report = getattr(heartbeat, 'report', None)
        if callable(report):
            report(result)

    def remove(obj):
        if obj['remote_id']:
            get_adapter().delete(obj)
        db.execute("UPDATE collection_objects SET remote_id=NULL,state='deleted' WHERE id=?", (obj['id'],))
        obj.update(remote_id=None, state='deleted')

    try:
        objects = [dict(row) for row in db.query('SELECT * FROM collection_objects WHERE instance_id=?', (instance['id'],))]
        if kind in ('cleanup', 'delete'):
            # VODUM's own saga collections only: origin collections are gone or kept.
            for obj in objects:
                heartbeat()
                if obj['state'] != 'deleted' and not preview:
                    remove(obj)
            result.update(stage='complete', outcome='empty')
            return result
        if kind == 'expire':
            return result
        # 1. The server must have stopped creating its own collections.
        progress('check_server')
        status = auto_collections_status(get_adapter())
        result['diagnostics']['auto_collections'] = status
        blocked = blocking_error(status)
        if blocked:
            if not preview:
                raise ValueError(blocked)
            result['warnings'].append(blocked)
        # 2. Group the films of the library by TMDb collection.
        rows = get_adapter().inventory()
        progress('selection')
        shared = db.query_one('SELECT secret_tmdb FROM collection_settings WHERE id=1')
        key = decrypt_secret(shared['secret_tmdb']) if shared and shared['secret_tmdb'] else os.environ.get('TMDB_API_KEY')
        if not key:
            raise ValueError('collections.tmdb_key_required')
        source = source_factory(key, config.get('language', 'fr'))
        source.db = db
        source.heartbeat = heartbeat
        source.deadline = time.monotonic() + lookup_budget_seconds
        grouped, sagas = {}, {}
        film_saga = {}
        no_tmdb = unknown = deferred = 0
        for row in rows:
            heartbeat()
            identifier = str(row.get('tmdb') or '')
            if not identifier.isdigit() or int(identifier) <= 0:
                no_tmdb += 1
                film_saga[str(row['id'])] = None
                continue
            try:
                saga = source.saga(identifier)
            except (CollectionRunCancelled, KeyboardInterrupt):
                raise
            except SagaLookupDeferred:
                deferred += 1
                continue
            except Exception:
                unknown += 1
                continue
            if not saga.get('id'):
                film_saga[str(row['id'])] = 0
                continue
            film_saga[str(row['id'])] = saga['id']
            grouped.setdefault(saga['id'], []).append(row)
            sagas.setdefault(saga['id'], saga)
        complete = not deferred and not unknown
        wanted = {saga_id: members for saga_id, members in grouped.items() if len(members) >= minimum}
        titles = {saga_id: sagas[saga_id]['name'] or str(saga_id) for saga_id in wanted}
        # 3. Classify the server's own collections.
        progress('origin_collections')
        vodum_ids = {str(row['remote_id']) for row in db.query(
            "SELECT o.remote_id FROM collection_objects o JOIN collection_instances i ON i.id=o.instance_id "
            "WHERE i.library_id=? AND o.remote_id IS NOT NULL", (library['id'],))}
        library_ids = {str(row['id']) for row in rows}
        origin = [entry for entry in get_adapter().origin_collections(vodum_ids, library_ids) if not entry.get('vodum')]
        plan_sagas = {saga_id: {'key': 'saga:' + str(saga_id), 'tmdb_collection': saga_id, 'title': titles[saga_id],
                                'count': len(members), 'films': sorted(row['title'] for row in members)[:50],
                                'origin': [], 'published': False}
                      for saga_id, members in wanted.items()}
        kept = []
        for entry in origin:
            heartbeat()
            members = [member for member in entry.get('members') or [] if member in library_ids]
            owners = {film_saga.get(member, 'unknown') for member in members}
            saga_id = next(iter(owners)) if len(owners) == 1 else None
            row = {'id': str(entry['id']), 'title': entry.get('title') or '', 'count': len(entry.get('members') or [])}
            if entry.get('smart'):
                reason = 'smart'
            elif entry.get('other_libraries'):
                reason = 'other_libraries'
            elif not members:
                reason = 'empty'
            elif 'unknown' in owners:
                reason = 'unknown'
            elif saga_id in (None, 0) or len(owners) != 1:
                reason = 'mixed'
            elif saga_id not in wanted:
                reason = 'below_minimum'
            elif not replace_origin:
                reason = 'replace_disabled'
            elif not names_match(row['title'], titles[saga_id]):
                reason = 'name_differs'
            else:
                reason = 'replaced'
            protected = reason in ('smart', 'other_libraries')
            # 'reason' is VODUM's own classification; 'action' includes the admin's choice.
            row['reason'] = reason
            if reason == 'replaced':
                row['action'] = 'keep' if row['id'] in keep_ids else 'delete'
            else:
                row['action'] = 'delete' if row['id'] in remove_ids and not protected else 'keep'
            row['saga'] = saga_id if saga_id in wanted else None
            if row['saga'] is not None:
                plan_sagas[saga_id]['origin'].append(row)
            else:
                kept.append(row)
        plan = {'library_id': library['id'], 'dry_run': dry_run and not preview, 'preview': preview,
                'auto_collections': status, 'complete': complete, 'minimum': minimum,
                'library_total': len(rows), 'no_tmdb': no_tmdb, 'lookup_unknown': unknown, 'lookup_deferred': deferred,
                'sagas': sorted(plan_sagas.values(), key=lambda row: str(row['title']).casefold()),
                'others': sorted(kept, key=lambda row: str(row['title']).casefold()), 'deleted': [], 'failed': []}
        origin_rows = [row for saga in plan['sagas'] for row in saga['origin']] + plan['others']
        plan['counts'] = {
            'origin': len(origin_rows),
            'duplicates': sum(1 for saga in plan['sagas'] if len(saga['origin']) > 1),
            'sagas': len(plan['sagas']),
            'delete': sum(1 for row in origin_rows if row['action'] == 'delete'),
            'keep': sum(1 for row in origin_rows if row['action'] == 'keep'),
        }
        result['diagnostics'].update(library_total=len(rows), saga_count=len(wanted), no_tmdb=no_tmdb,
                                     origin_unknown=unknown, origin_deferred=deferred, partial=not complete,
                                     origin_counts=plan['counts'])
        if deferred:
            result['warnings'].append('collections.sagas_lookup_pending')
        if unknown:
            result['warnings'].append('collections.sagas_lookup_unknown')
        if simulate:
            for saga in plan['sagas']:
                result['people'].append({'person_key': saga['key'], 'name': saga['title'], 'collection_title': saga['title'],
                                         'published': False, 'selected': saga['films'],
                                         'media': [{'title': title, 'media_type': 'movie', 'present': True,
                                                    'arr_status': 'not_needed'} for title in saga['films']]})
                result['present'] += saga['count']
            save_plan(db, instance['id'], plan)
            result['warnings'] = list(dict.fromkeys(result['warnings']))
            result.update(outcome='preview' if preview else 'dry_run')
            progress('complete')
            return result
        # 4. Real run: origin collections first (a same-named one would block
        # VODUM's), then VODUM's saga collection.
        deleted = set()

        def delete_origin(row):
            heartbeat()
            try:
                if get_adapter().delete_origin(row['id']):
                    deleted.add(row['id'])
                    plan['deleted'].append(row['id'])
                row['done'] = True
            except (CollectionRunCancelled, KeyboardInterrupt):
                raise
            except CollectionOwnershipError:
                plan['failed'].append(row['id'])
                result['warnings'].append('collections.sagas_origin_rejected')
        for row in plan['others']:
            if row['action'] == 'delete':
                delete_origin(row)
        inventory_order = {str(row['id']): index for index, row in enumerate(rows)}
        keys = sorted(wanted, key=lambda saga_id: str(titles[saga_id]).casefold())
        cursor_key = json.dumps(['sagas-cursor-v1', instance['id']])
        cursor = db.query_one('SELECT data_json FROM collection_discovery_cache WHERE cache_key=?', (cursor_key,))
        cursor = json.loads(cursor['data_json']).get('next_key') if cursor else None
        if cursor in keys:
            start = keys.index(cursor)
            keys = keys[start:] + keys[:start]
        by_id = {saga['tmdb_collection']: saga for saga in plan['sagas']}
        published_keys = set()
        pending = []
        for index, saga_id in enumerate(keys):
            if clock() - started >= publication_budget_seconds:
                pending = keys[index:]
                break
            progress('publish')
            entry = by_id[saga_id]
            for row in entry['origin']:
                if row['action'] == 'delete':
                    delete_origin(row)
            title = titles[saga_id]
            object_key = 'saga:' + str(saga_id)
            stable = sorted({str(row['id']): row for row in wanted[saga_id]}.values(),
                            key=lambda row: inventory_order[str(row['id'])])
            selected = order_media(stable, config)
            obj = next((row for row in objects if row['person_key'] == object_key), None)
            publication = {'person_key': object_key, 'name': title, 'collection_title': title, 'published': False,
                           'selected': [row['title'] for row in selected],
                           'media': [{'title': row['title'], 'tmdb_id': row.get('tmdb'), 'media_type': 'movie',
                                      'present': True, 'library_item_ids': [row['id']], 'arr_status': 'not_needed'}
                                     for row in selected]}
            result['people'].append(publication)
            result['present'] += len(selected)
            published_keys.add(object_key)
            if obj is None:
                identifier = str(uuid.uuid4())
                db.execute('INSERT INTO collection_objects(id,instance_id,person_key,title) VALUES(?,?,?,?)',
                           (identifier, instance['id'], object_key, title))
                obj = dict(db.query_one('SELECT * FROM collection_objects WHERE id=?', (identifier,)))
                objects.append(obj)

            def created(remote_id, obj=obj):
                db.execute("UPDATE collection_objects SET remote_id=?,state='created' WHERE id=?", (remote_id, obj['id']))
            options = {**config, 'publication_budget_seconds': 30, 'summary': title + ' · VODUM',
                       'preserve_existing': not complete}
            if not obj.get('remote_id') and sagas[saga_id].get('poster_path'):
                # TMDb artwork once, when the collection is created.
                options['profile_path'] = sagas[saga_id]['poster_path']
            try:
                result['warnings'].extend(get_adapter().sync(obj, title, selected, options, created) or [])
            except CollectionOwnershipError as exc:
                code = str(exc)
                result['warnings' if code == 'collections.title_collision' else 'errors'].append(code)
                conflict = {'title': title, 'server_name': server.get('name') or str(server['id']),
                            'library_name': library['name'], 'library_id': library['id'], **getattr(exc, 'conflict', {})}
                publication['conflict'] = conflict
                result['diagnostics'].setdefault('conflicts', []).append(conflict)
                continue
            db.execute("UPDATE collection_objects SET state='synced',title=? WHERE id=?", (title, obj['id']))
            publication['published'] = True
            entry['published'] = True
        if pending:
            result['warnings'].append('collections.membership_pending')
            result['diagnostics']['publication_deferred'] = len(pending)
            db.execute('''INSERT INTO collection_discovery_cache(cache_key,data_json,updated_at) VALUES(?,?,?)
                ON CONFLICT(cache_key) DO UPDATE SET data_json=excluded.data_json,updated_at=excluded.updated_at''',
                       (cursor_key, json.dumps({'next_key': pending[0]}), stamp()))
            if any(row['published'] for row in result['people']):
                db.execute("UPDATE collection_instances SET requested='sync' WHERE id=? AND enabled=1 AND retired=0 AND requested IS NULL",
                           (instance['id'],))
        else:
            db.execute('DELETE FROM collection_discovery_cache WHERE cache_key=?', (cursor_key,))
        if complete and not pending and not result['errors']:
            # A saga with too few films left loses its VODUM collection.
            for old in objects:
                if old['person_key'] not in published_keys and old['state'] != 'deleted':
                    heartbeat()
                    remove(old)
        plan['deleted'] = sorted(deleted)
        result['diagnostics']['origin_deleted'] = len(deleted)
        save_plan(db, instance['id'], plan)
        result['warnings'] = list(dict.fromkeys(result['warnings']))
        result.update(outcome='failed' if result['errors'] else
                      'published' if any(row['published'] for row in result['people']) else 'empty')
        progress('complete')
        return result
    except (CollectionRunCancelled, CollectionOwnershipError) as exc:
        exc.result = result
        raise
    finally:
        if source is not None:
            source.close()
        if adapter is not None:
            adapter.close()
