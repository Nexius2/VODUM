"""Genre, decade and video quality collections built from the local library snapshot."""
import json
import time
import uuid

from core.collection_inventory import CachedCollectionMedia
from core.collections_library_groups_catalog import (LIBRARY_GROUP_MODELS, QUALITY_TIERS,
    decade_collection_name, group_poster_key, group_values, merge_genres, quality_collection_name)
from core.collections_media import media_adapter, CollectionOwnershipError
from core.collections_ordering import order_media
from core.collections_repository import CollectionRunCancelled, collection_settings, stamp

# Leave margin under the 15-minute run limit. A large library can need several
# passes the first time; each pass resumes with the next collection.
PUBLICATION_BUDGET_SECONDS = 10 * 60


def run_library_groups(db, instance, *, kind='sync', heartbeat=lambda: None, adapter_factory=media_adapter,
                       publication_budget_seconds=PUBLICATION_BUDGET_SECONDS, clock=time.monotonic):
    started = clock()
    config = json.loads(instance['config_json'])
    # Configurations saved before the native order still carry 'added'.
    config.update(sort='release', native_release_order=True)
    model = instance['model']
    if model not in LIBRARY_GROUP_MODELS:
        raise ValueError('collections.invalid_configuration')
    if config.get('arr_enabled') or config['mode'] == 'arr':
        raise ValueError('collections.releases_no_arr')
    preview = kind == 'preview'
    language = config.get('language', 'fr')
    library = dict(db.query_one('SELECT * FROM libraries WHERE id=?', (instance['library_id'],)))
    server = dict(db.query_one('SELECT * FROM servers WHERE id=?', (library['server_id'],)))
    media_type = 'movie' if library['type'] in ('movie', 'movies', 'film', 'films') else 'tv'
    result = {'people': [], 'present': 0, 'missing': 0, 'arr_requests': 0, 'errors': [], 'warnings': [],
              'preview': preview, 'diagnostics': {}, 'stage': 'inventory'}
    adapter = None
    prefix = {'genres': 'genre:', 'decades': 'decade:', 'quality': 'quality:'}[model]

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
            for obj in objects:
                heartbeat()
                if obj['state'] != 'deleted' and not preview:
                    remove(obj)
            result.update(stage='complete', outcome='empty')
            return result
        if kind == 'expire':
            return result
        rows = get_adapter().inventory()
        progress('selection')
        grouped, labels = {}, {}
        unclassified = 0
        for row in rows:
            heartbeat()
            values = group_values(model, row)
            if not values:
                unclassified += 1
            for key, label in values.items():
                grouped.setdefault(key, []).append(row)
                labels.setdefault(key, label)
        members_of = {key: {key} for key in grouped}
        if model == 'genres':
            # One collection per genre whatever its language: Musique, Music and Musical together.
            published = {obj['person_key'][len(prefix):] for obj in objects
                         if obj['person_key'].startswith(prefix) and obj['state'] != 'deleted' and obj['remote_id']}
            mapping, labels = merge_genres({key: len(value) for key, value in grouped.items()}, labels, published)
            merged, members_of = {}, {}
            for key, value in grouped.items():
                merged.setdefault(mapping[key], []).extend(value)
                members_of.setdefault(mapping[key], set()).add(key)
            grouped = merged
        # Snapshots read before this version carry no video size: never treat
        # them as a library without any resolution, keep published members.
        partial = model == 'quality' and bool(rows) and not any(
            key in row for row in rows for key in ('video_width', 'video_height', 'video_resolution'))
        if partial:
            result['warnings'].append('collections.quality_inventory_pending')
        wanted = [str(value) for value in config.get({'genres': 'genres', 'decades': 'decades', 'quality': 'qualities'}[model]) or []]
        if model == 'quality':
            keys = [tier for tier in QUALITY_TIERS if tier in (wanted or QUALITY_TIERS)]
        else:
            keys = [key for key in grouped if not wanted or members_of[key] & set(wanted)]
            if model == 'decades':
                keys.sort(key=int, reverse=True)
            else:
                keys.sort(key=lambda key: str(labels[key]).casefold())
        result['diagnostics'].update(library_total=len(rows), unclassified=unclassified, partial=partial)
        inventory_order = {str(row['id']): index for index, row in enumerate(rows)}
        active = set()
        suppress_empty = collection_settings(db)['suppress_empty']
        cursor_key = json.dumps(['library-groups-cursor-v1', instance['id']])
        cursor = db.query_one('SELECT data_json FROM collection_discovery_cache WHERE cache_key=?', (cursor_key,))
        cursor = json.loads(cursor['data_json']).get('next_key') if cursor else None
        if not preview and cursor in keys:
            # Resume where the previous pass stopped, then come back to the start.
            start = keys.index(cursor)
            keys = keys[start:]+keys[:start]
        deferred = []
        for index, key in enumerate(keys):
            if not preview and clock()-started >= publication_budget_seconds:
                deferred = keys[index:]
                break
            progress('publish')
            members = grouped.get(key, [])
            if model == 'genres':
                title, poster_value = str(labels.get(key, key)), labels.get(key, key)
            elif model == 'decades':
                title, poster_value = decade_collection_name(int(key), language), int(key)
            else:
                title, poster_value = quality_collection_name(key, language), key
            object_key = prefix+key
            stable = sorted({str(row['id']): row for row in members}.values(), key=lambda row: inventory_order[str(row['id'])])
            selected = order_media(stable, config)
            obj = next((row for row in objects if row['person_key'] == object_key), None)
            publication = {'person_key': object_key, 'name': title, 'collection_title': title, 'published': False,
                           'selected': [row['title'] for row in selected],
                           'media': [{'title': row['title'], 'tmdb_id': row.get('tmdb'), 'media_type': media_type,
                                      'present': True, 'library_item_ids': [row['id']], 'arr_status': 'not_needed'} for row in selected]}
            if selected or obj and obj['remote_id']:
                result['people'].append(publication)
            result['present'] += len(selected)
            if selected:
                active.add(object_key)
            if preview:
                continue
            if not selected:
                exists = bool(obj and obj['remote_id'])
                if suppress_empty and not partial:
                    if exists:
                        remove(obj)
                    continue
                if exists:
                    active.add(object_key)
                if partial or not exists:
                    continue
            if obj is None:
                identifier = str(uuid.uuid4())
                db.execute('INSERT INTO collection_objects(id,instance_id,person_key,title) VALUES(?,?,?,?)',
                           (identifier, instance['id'], object_key, title))
                obj = dict(db.query_one('SELECT * FROM collection_objects WHERE id=?', (identifier,)))
                objects.append(obj)

            def created(remote_id, obj=obj):
                db.execute("UPDATE collection_objects SET remote_id=?,state='created' WHERE id=?", (remote_id, obj['id']))
            try:
                result['warnings'].extend(get_adapter().sync(obj, title, selected,
                    {**config, 'publication_budget_seconds': 30, 'collection_poster': group_poster_key(model, poster_value),
                     'summary': title+' · VODUM', 'preserve_existing': partial}, created) or [])
            except CollectionOwnershipError as exc:
                code = str(exc)
                result['warnings' if code == 'collections.title_collision' else 'errors'].append(code)
                conflict = {'title': title, 'server_name': server.get('name') or str(server['id']),
                            'library_name': library['name'], 'library_id': library['id'], **getattr(exc, 'conflict', {})}
                publication['conflict'] = conflict
                result['diagnostics'].setdefault('conflicts', []).append(conflict)
                result['diagnostics'].setdefault('providers', []).append({
                    'id': object_key, 'name': title+' · '+str(conflict['server_name'])+' / '+str(library['name']),
                    'state': 'warning' if code == 'collections.title_collision' else 'error',
                    'failure': {'country': library['name'], 'media_type': media_type, 'stage': 'publication',
                                'error_type': type(exc).__name__, 'reason': code.removeprefix('collections.')}})
                continue
            db.execute("UPDATE collection_objects SET state='synced',title=? WHERE id=?", (title, obj['id']))
            publication['published'] = True
        if deferred:
            result['warnings'].append('collections.membership_pending')
            result['diagnostics']['publication_deferred'] = len(deferred)
            db.execute('''INSERT INTO collection_discovery_cache(cache_key,data_json,updated_at) VALUES(?,?,?)
                ON CONFLICT(cache_key) DO UPDATE SET data_json=excluded.data_json,updated_at=excluded.updated_at''',
                (cursor_key, json.dumps({'next_key': deferred[0]}), stamp()))
            if any(row['published'] for row in result['people']):
                # Progress was made: continue right away instead of waiting for the schedule.
                db.execute("UPDATE collection_instances SET requested='sync' WHERE id=? AND enabled=1 AND retired=0 AND requested IS NULL",
                           (instance['id'],))
        elif not preview:
            db.execute('DELETE FROM collection_discovery_cache WHERE cache_key=?', (cursor_key,))
        if not preview and not partial and not deferred and not result['errors']:
            # A deselected value, or one without media, no longer has a collection.
            for old in objects:
                if old['person_key'] not in active and old['state'] != 'deleted':
                    heartbeat()
                    remove(old)
        result['warnings'] = list(dict.fromkeys(result['warnings']))
        result.update(outcome='preview' if preview else 'failed' if result['errors'] else
                      'published' if any(row['published'] for row in result['people']) else
                      'unchanged' if partial else 'empty')
        progress('complete')
        return result
    except (CollectionRunCancelled, CollectionOwnershipError) as exc:
        exc.result = result
        raise
    finally:
        if adapter is not None:
            adapter.close()
