from core.collections_franchise_lists import definitions as franchise_list_definitions
from core.collections_page_data import load_collections_page_data
from core.auth_principal import admin_required
from core.collections_repository import hidden_gems_name
from core.collections_platforms_catalog import PLATFORMS
from core.collections_diagnostics import normalize_collection_result, collection_count_snapshots
from core.collections_awards_catalog import awards_options, awards_collection_name, AWARDS
from core.collections_repository import family_collection_name
from core.collections_repository import top_country_name
from core.collections_tmdb_catalog import tmdb_charts
"""Read-only workspace for designing collections before their engines are added."""
import json
import os
from functools import lru_cache
from db_manager import isolated_read_operation
from flask import render_template, request, jsonify, Response, abort

from core.collections_repository import recently_added_name, kids_collection_name
from core.collections_anime_catalog import anime_charts
from core.collections_imdb_catalog import imdb_charts, CHART_LABELS
from core.collections_streaming_options import EXTRA_COUNTRIES, CONTENT_LANGUAGES, CONTENT_LANGUAGE_NAMES, content_language_name
from core.i18n import resolve_active_language, _load_request_language_settings
from core.collection_catalog import FUTURE_MODELS, collection_catalog
from core.server_page_queries import LIBRARY_TYPE_SQL
from web.helpers import get_db
from core.collections_repository import list_instances, load_instance, save_instance, request_run, collection_settings, save_collection_settings, group_members, stop_collection, recover_stale_collection_runs, stamp, seasonal_collection_name, global_timezone, utcnow, recent_collection_name, WORLDWIDE_TITLES, STREAMING_REGIONS, worldwide_collection_name, STREAMING_COUNTRY_NAMES, streaming_collection_name
from core.collections_people import list_people, members, exclude_person, add_manual_person
from core.collections_memoria_source import MemoriaSource
from core.collection_inventory import inventory_status
from core.collections_seasonal_calendar import EVENT_IDS, seasonal_calendar
from dateutil.tz import gettz
from core.error_reporting import log_handled_failure
from logging_utils import get_logger, is_debug_mode_enabled
from secret_store import SecretDecryptionError, decrypt_secret


def collection_request_payload():
    payload=request.get_json(silent=True)
    if payload is None:return {}
    if not isinstance(payload,dict):raise ValueError('collections.invalid_configuration')
    return payload


def publication_snapshot(db, instance_id, person_key):
    snapshot=db.query_one("""SELECT p.run_id,p.publication_json FROM collection_publication_snapshots p
        JOIN collection_objects o ON o.id=p.object_id
        WHERE o.instance_id=? AND o.person_key=? AND o.remote_id IS NOT NULL AND o.state!='deleted'""",
        (instance_id,person_key))
    if snapshot:
        return snapshot['run_id'],json.loads(snapshot['publication_json'])
    compacted=db.query_one("SELECT history_compacted FROM collection_instances WHERE id=?",(instance_id,))
    if compacted and compacted['history_compacted']:
        return None,None
    return _legacy_publication_snapshot(db, instance_id, person_key)


def _legacy_publication_snapshot(db, instance_id, person_key):
    # Select only the latest successful publication for this object. Do not
    # replay all historical library-sized snapshots on every browser poll.
    row=db.query_one("""SELECT r.id,p.value FROM collection_runs r,
        json_each(r.result_json,'$.people') p
        WHERE r.instance_id=? AND r.kind!='preview'
          AND json_extract(p.value,'$.person_key')=?
          AND json_extract(p.value,'$.published')=1
        ORDER BY r.id DESC LIMIT 1""",(instance_id,person_key))
    return (row['id'],json.loads(row['value'])) if row else (None,None)


def compact_preview_person(person):
    media=person.get('media') or [{'title':title,'present':True,'arr_status':'not_needed'} for title in person.get('selected',[])]
    return {'person_key':person.get('person_key'),'title':person.get('collection_title') or person.get('name') or '',
        'profile_path':person.get('profile_path'),'media':media[:5],'media_total':len(media),'media_compact':len(media)>5,
        'present':person.get('present',sum(row.get('present') is True or row.get('arr_status')=='not_needed' for row in media)),
        'missing':person.get('missing',sum(row.get('present') is not True and row.get('arr_status')!='not_needed' for row in media)),
        'arr_requests':sum(row.get('arr_status')=='added' for row in media)}


def collection_previews(db):
    """Last result of each configuration when it was a preview or a dry run:
    what would have been published. A later real run replaces it."""
    previews=[]
    for row in db.query('''SELECT r.id,r.instance_id,r.kind,r.state,r.started_at,r.finished_at,r.result_json,i.model,
            i.name AS configuration_name,COALESCE(i.group_id,i.id) AS group_id,l.name AS library_name
            FROM collection_instances i JOIN libraries l ON l.id=i.library_id
            JOIN collection_runs r ON r.id=(SELECT x.id FROM collection_runs x WHERE x.instance_id=i.id
                AND x.finished_at IS NOT NULL AND x.kind IN ('sync','preview') ORDER BY x.id DESC LIMIT 1)
            WHERE i.retired=0 AND (r.kind='preview' OR json_extract(r.result_json,'$.diagnostics.dry_run')=1)
            ORDER BY i.created_at,i.id'''):
        item=dict(row)
        try:result=json.loads(item.pop('result_json') or '{}')
        except ValueError:continue
        people=[compact_preview_person(person) for person in (result.get('people') or []) if isinstance(person,dict)]
        if not people:continue
        item.update(dry_run=item['kind']!='preview',people=people)
        previews.append(item)
    return previews


@isolated_read_operation
def load_collections_poll_data(db, compact=False):
    runs = []
    for row in db.query('''SELECT r.id,r.instance_id,r.kind,r.state,r.started_at,r.finished_at,r.error_type,
            '''+("json_remove(r.result_json,'$.people')" if compact else 'r.result_json')+''' AS result_json,
            i.name, i.model, COALESCE(i.group_id,i.id) AS group_id, l.name AS library_name FROM collection_runs r JOIN collection_instances i ON i.id=r.instance_id
            JOIN libraries l ON l.id=i.library_id
            ORDER BY r.id DESC LIMIT 100'''):
        row = dict(row)
        row['result'] = normalize_collection_result(json.loads(row.pop('result_json')),row['model'])
        runs.append(row)
    task = db.query_one("SELECT * FROM tasks WHERE name='refresh_collection_inventory'")
    objects = []
    source_objects = db.query('''SELECT o.*,i.model,i.name AS configuration_name,COALESCE(i.group_id,i.id) AS group_id,
            l.name AS library_name,p.name,p.data_json,p.expires_at,
            i.history_compacted AS publication_history_compacted,
            snapshot.object_id AS publication_object_id,
            snapshot.run_id AS publication_snapshot_run_id,
            snapshot.publication_json AS publication_snapshot_json FROM collection_objects o
            JOIN collection_instances i ON i.id=o.instance_id JOIN libraries l ON l.id=i.library_id
            LEFT JOIN collection_people p ON p.instance_id=o.instance_id AND p.person_key=o.person_key
            LEFT JOIN collection_publication_snapshots snapshot ON snapshot.object_id=o.id
            WHERE o.remote_id IS NOT NULL AND o.state!='deleted' ORDER BY i.created_at,o.title,l.id''')
    for row in source_objects:
        item = dict(row)
        item['profile_path'] = json.loads(item.pop('data_json') or '{}').get('profile_path')
        snapshot_id = item.pop('publication_object_id')
        snapshot_run_id = item.pop('publication_snapshot_run_id')
        snapshot_json = item.pop('publication_snapshot_json')
        history_compacted = item.pop('publication_history_compacted')
        if snapshot_id is not None:
            publication_id, publication = snapshot_run_id, json.loads(snapshot_json)
        elif history_compacted:
            publication_id, publication = None, None
        else:
            publication_id, publication = _legacy_publication_snapshot(db,item['instance_id'],item['person_key'])
        item['publication_run_id']=publication_id
        if compact and publication:
            media=publication.get('media') or [{'title':title,'present':True,'arr_status':'not_needed'} for title in publication.get('selected',[])]
            publication={**publication,'media':media[:5],
                'present':publication.get('present',sum(row.get('present') is True or row.get('arr_status')=='not_needed' for row in media)),
                'missing':publication.get('missing',sum(row.get('present') is not True and row.get('arr_status')!='not_needed' for row in media)),
                'arr_requests':sum(row.get('arr_status')=='added' for row in media),
                'media_total':len(media),'media_compact':len(media)>5}
            publication.pop('selected',None)
        item['publication'] = publication
        objects.append(item)
    return dict(ok=True,instances=list_instances(db),counts=collection_count_snapshots(db),settings=collection_settings(db),runs=runs,objects=objects,
        previews=collection_previews(db),
        inventory={'libraries':inventory_status(db),'task':{key:dict(task).get(key) for key in ('status','next_run')} if task else {},
            'last_run':dict(row) if (row:=db.query_one('SELECT * FROM collection_inventory_runs ORDER BY id DESC LIMIT 1')) else None})


@lru_cache(maxsize=1)
def collection_page_names():
    """Fixed names and catalogs of the Collections page, built once per process.

    They only depend on the code (every language and country), not on the database.
    """
    return dict(
        hidden_gems_names={language:hidden_gems_name(language) for language in CHART_LABELS},
        family_names={language:family_collection_name(language) for language in CHART_LABELS},
        top_country_names={language:{chart:{country:top_country_name(country,language,chart) for country in countries} for chart in ('top','popular')} for language,countries in STREAMING_COUNTRY_NAMES.items()},
        recently_added_names={language:recently_added_name('recently_added',language) for language in CHART_LABELS},
        kids_names={language:{chart:{country:kids_collection_name(country,language,chart) for country in countries} for chart in ('top','latest')} for language,countries in STREAMING_COUNTRY_NAMES.items()},
        awards_options=awards_options(),
        awards_names={language:{award:awards_collection_name(award,'latest',language).split(' · ')[0] for award in AWARDS} for language in CHART_LABELS},
        tmdb_charts={language:tmdb_charts(language) for language in CHART_LABELS},
        anime_charts={language:anime_charts(language) for language in CHART_LABELS},
        imdb_charts={language:imdb_charts(language) for language in CHART_LABELS},
        streaming_countries=EXTRA_COUNTRIES, content_language_names=CONTENT_LANGUAGE_NAMES,
        platform_options={key:spec['name'] for key,spec in PLATFORMS.items()},
        catalog=collection_catalog(), future_models=FUTURE_MODELS,
        worldwide_names=WORLDWIDE_TITLES, region_names={language:{region:worldwide_collection_name(region,language) for region in STREAMING_REGIONS} for language in WORLDWIDE_TITLES}, seasonal_events=EVENT_IDS,
        seasonal_names={language:{country:seasonal_collection_name(country,language) for country in countries} for language,countries in STREAMING_COUNTRY_NAMES.items()},
        recent_names={language:{country:recent_collection_name(country,language) for country in countries} for language,countries in STREAMING_COUNTRY_NAMES.items()},
        streaming_names={language:{country:streaming_collection_name(country,language) for country in countries} for language,countries in STREAMING_COUNTRY_NAMES.items()},
    )


@lru_cache(maxsize=8)
def content_language_choices(ui_language):
    return {code:content_language_name(code,ui_language) for code in CONTENT_LANGUAGES}


def register(app):
    @app.get("/collections")
    def collections_page():
        db = get_db()
        page_data = load_collections_page_data(db)
        ui_language = resolve_active_language(_load_request_language_settings())
        return render_template(
            "collections/collections.html", active_page="collections",
            **collection_page_names(),
            franchise_lists=franchise_list_definitions(db),
            award_years=list(range(utcnow().year,1899,-1)),
            content_languages=content_language_choices(ui_language),
            collection_debug=is_debug_mode_enabled(),
            libraries=page_data["libraries"], arr_servers=page_data["arr_servers"],
            instances=page_data["instances"], collection_settings=page_data["collection_settings"],
        )

    def failure(exc):
        if isinstance(exc,SecretDecryptionError):
            log_handled_failure('collections.secret_store',level='error')
            return jsonify(ok=False,error='collections.secret_store_unavailable'),500
        log_handled_failure('collections.admin_action')
        key = str(exc)
        if not key.startswith('collections.') or len(key)>100:
            key = 'collections.invalid_configuration'
        return jsonify(ok=False,error=key), 409 if key in ('collections.busy','collections.task_disabled') else 400

    from routes.collection_lists import register as register_lists
    register_lists(app, failure, collection_request_payload)

    @app.get('/api/collections/seasonal/calendar')
    def collections_seasonal_calendar_api():
        try:
            zone=global_timezone(get_db())
            today=utcnow().astimezone(gettz(zone)).date()
            country=str(request.args.get('country') or 'FR').upper()
            language=str(request.args.get('language') or 'fr')
            return jsonify(ok=True,timezone=zone,today=today.isoformat(),events=seasonal_calendar(country,language,today))
        except (ValueError,TypeError) as exc:
            return failure(exc)

    @app.get('/api/collections/library-values')
    def collection_library_values():
        from core.collections_library_groups_catalog import library_choices
        model=request.args.get('model')
        language=request.args.get('language','fr')
        try:
            libraries=[int(value) for value in request.args.getlist('library')]
        except (TypeError,ValueError):
            return failure(ValueError('collections.invalid_library'))
        if model not in ('genres','decades','quality') or language not in ('fr','en','de','es','it') or not 1<=len(libraries)<=2:
            return failure(ValueError('collections.invalid_configuration'))
        return jsonify(ok=True,**library_choices(get_db(),model,libraries,language))

    @app.get('/api/collections/platform-options')
    def collection_platform_options():
        from core.collections_streaming_source import COUNTRIES
        from core.collections_platforms import PlatformAvailabilitySource
        from secret_store import decrypt_secret
        country=str(request.args.get('country','FR')).upper()
        media_type=request.args.get('media_type','movie')
        if country not in COUNTRIES or media_type not in ('movie','tv','both'):
            return jsonify(ok=False,error='collections.invalid_country'),400
        db=get_db()
        settings=db.query_one('SELECT secret_tmdb FROM collection_settings WHERE id=1')
        key=decrypt_secret(settings['secret_tmdb']) if settings and settings['secret_tmdb'] else os.environ.get('TMDB_API_KEY')
        if not key:return jsonify(ok=False,error='collections.tmdb_key_required'),400
        source=PlatformAvailabilitySource(key,'en');source.db=db
        try:
            available={key:set() for key in PLATFORMS}
            for kind in ('movie','tv') if media_type=='both' else (media_type,):
                for platform,ids in source.provider_ids(country,kind,list(PLATFORMS)).items():
                    available[platform].update(ids)
            return jsonify(ok=True,platforms=[{'id':key,'name':spec['name'],'available':bool(available[key])} for key,spec in PLATFORMS.items()])
        except Exception:
            return jsonify(ok=False,error='collections.platforms_source_failed'),502
        finally:source.close()

    @app.get('/api/collections')
    def collections_list_api():
        db = get_db()
        recover_stale_collection_runs(db)
        compact=request.args.get('compact')=='1'
        return jsonify(load_collections_poll_data(db, compact))

    @app.get('/api/collections/objects/<object_id>/publication')
    def collections_publication_api(object_id):
        db=get_db()
        obj=db.query_one("SELECT instance_id,person_key FROM collection_objects WHERE id=? AND remote_id IS NOT NULL AND state!='deleted'",(object_id,))
        if not obj:abort(404)
        run_id,publication=publication_snapshot(db,obj['instance_id'],obj['person_key'])
        return jsonify(ok=True,run_id=run_id,publication=publication)

    @app.get('/api/collections/runs/<int:run_id>/preview')
    def collections_preview_person_api(run_id):
        db=get_db()
        key=request.args.get('person','')
        run=db.query_one("SELECT result_json FROM collection_runs WHERE id=? AND finished_at IS NOT NULL",(run_id,))
        if not run:abort(404)
        person=next((row for row in (json.loads(run['result_json'] or '{}').get('people') or [])
                     if isinstance(row,dict) and row.get('person_key')==key),None)
        if person is None:abort(404)
        media=person.get('media') or [{'title':title,'present':True,'arr_status':'not_needed'} for title in person.get('selected',[])]
        return jsonify(ok=True,run_id=run_id,media=media)

    @app.post('/api/collections/inventory/refresh')
    def collections_inventory_refresh_api():
        try:
            task = get_db().query_one("SELECT * FROM tasks WHERE name='refresh_collection_inventory'")
            if not task or not task['enabled']:
                raise ValueError('collections.task_disabled')
            if task['status'] not in ('running','queued') and not task['queued_count']:
                from tasks_engine import enqueue_task
                if not enqueue_task(task['id']): raise ValueError('collections.task_disabled')
            return jsonify(ok=True)
        except ValueError as exc:
            return failure(exc)

    def people_payload(db, group_id):
        rows = members(db,group_id)
        return {'people':list_people(db,group_id),
                'editable':not any(row['lease_until'] and row['lease_until']>stamp() for row in rows),
                'max_people':json.loads(rows[0]['config_json']).get('max_people',4),
                'min_popularity':json.loads(rows[0]['config_json']).get('min_popularity',25)}

    @app.get('/api/collections/portrait')
    def collections_portrait_api():
        from core.collections_portraits import portrait_path, fetch_portrait
        path = portrait_path(request.args.get('path'))
        if not path:
            abort(404)
        try:
            result = fetch_portrait(path)
        except Exception:
            log_handled_failure('collections.portrait')
            abort(502)
        if not result:
            abort(404)
        data,content_type = result
        return Response(data,mimetype=content_type,headers={'Cache-Control':'private, max-age=3600','X-Content-Type-Options':'nosniff'})

    def person_source(db, group_id):
        rows = members(db,group_id)
        config = json.loads(rows[0]['config_json'])
        shared = db.query_one('SELECT secret_tmdb FROM collection_settings WHERE id=1')
        key = decrypt_secret(shared['secret_tmdb']) if shared and shared['secret_tmdb'] else os.environ.get('TMDB_API_KEY')
        return MemoriaSource(key,config['language'])

    @app.post('/api/collections/<instance_id>/stop')
    def collections_stop_api(instance_id):
        try:
            stop_collection(get_db(),instance_id)
            get_logger('collections').info('Collection stop requested group=%s',instance_id)
            return jsonify(ok=True)
        except (ValueError,TypeError) as exc:
            return failure(exc)

    @app.get('/api/collections/<instance_id>/people')
    def collections_people_api(instance_id):
        try:
            recover_stale_collection_runs(get_db())
            return jsonify(ok=True,**people_payload(get_db(),instance_id))
        except (ValueError,TypeError) as exc:
            return failure(exc)

    @app.post('/api/collections/<instance_id>/people/search')
    def collections_people_search_api(instance_id):
        source = None
        try:
            payload = collection_request_payload()
            source = person_source(get_db(),instance_id)
            return jsonify(ok=True,people=source.search_people(payload.get('query')))
        except (ValueError,TypeError) as exc:
            return failure(exc)
        except Exception:
            log_handled_failure('collections.people_search',level='error')
            return jsonify(ok=False,error='collections.people_source_failed'),502
        finally:
            if source is not None:
                source.close()

    @app.post('/api/collections/<instance_id>/people')
    def collections_people_update_api(instance_id):
        source = None
        try:
            db = get_db()
            payload = collection_request_payload()
            tmdb_id = int(payload.get('tmdb_id') or 0)
            action = payload.get('action')
            if action=='add':
                source = person_source(db,instance_id)
                add_manual_person(db,instance_id,source.manual_person(tmdb_id))
            elif action in ('exclude','restore'):
                exclude_person(db,instance_id,tmdb_id,action=='exclude')
            else:
                raise ValueError('collections.invalid_configuration')
            get_logger('collections').info('Person selection changed group=%s tmdb_id=%s action=%s',instance_id,tmdb_id,action)
            warnings = []
            try:
                from tasks_engine import enqueue_task
                from core.collections_repository import wake_due_collections
                wake_due_collections(db,enqueue_task)
            except Exception:
                log_handled_failure('collections.people_schedule_pending',level='error')
                warnings.append('collections.saved_schedule_pending')
            return jsonify(ok=True,warnings=warnings,**people_payload(db,instance_id))
        except (ValueError,TypeError) as exc:
            return failure(exc)
        except Exception:
            log_handled_failure('collections.people_update',level='error')
            return jsonify(ok=False,error='collections.people_source_failed'),502
        finally:
            if source is not None:
                source.close()

    @app.post('/api/collections/settings/secret/<provider>')
    @admin_required
    def collections_reveal_secret(provider):
        secret_columns = {'tmdb': 'secret_tmdb', 'myanimelist': 'secret_myanimelist'}
        column = secret_columns.get(provider)
        if column is None:
            abort(404)
        try:
            row = get_db().query_one('SELECT secret_tmdb,secret_myanimelist FROM collection_settings WHERE id=1')
            stored = row[column] if row else None
            value = decrypt_secret(stored) if stored else os.environ.get('TMDB_API_KEY') if provider == 'tmdb' else None
            response = jsonify(ok=True, value=value or '')
        except SecretDecryptionError as exc:
            response, status = failure(exc)
            response.status_code = status
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.post('/api/collections/settings')
    def collections_settings_api():
        try:
            settings = save_collection_settings(get_db(),request.get_json(silent=True))
            get_logger('collections').info('Shared collection settings saved')
            return jsonify(ok=True,settings=settings)
        except (ValueError,TypeError) as exc:
            return failure(exc)

    @app.post('/api/collections')
    @app.post('/api/collections/<instance_id>/save')
    def collections_save_api(instance_id=None):
        try:
            payload = request.get_json(silent=True)
            if isinstance(payload,dict) and payload.get('model')=='sagas' and payload.get('enabled') is True:
                # Never manage sagas while Plex or Jellyfin still creates its own collections.
                from core.collections_sagas import ensure_auto_collections_off
                for value in payload.get('libraries') or [payload.get('library') or payload.get('library_id')]:
                    ensure_auto_collections_off(get_db(),int(value))
            instance = save_instance(get_db(),payload,instance_id)
            get_logger('collections').info('Collection configuration saved instance=%s library=%s model=%s',instance['id'],instance['library_id'],instance['model'])
            from core.collections_repository import wake_due_collections
            from tasks_engine import enqueue_task
            warnings = []
            try:
                from core.collections_control import start_controls
                start_controls(get_db())
                wake_due_collections(get_db(),enqueue_task)
            except Exception:
                # The configuration is already committed. A scheduler outage
                # must not turn that successful save into a misleading failure.
                log_handled_failure('collections.saved_schedule_pending',level='error')
                warnings.append('collections.saved_schedule_pending')
            return jsonify(ok=True,instance=instance,warnings=warnings)
        except (ValueError,TypeError) as exc:
            return failure(exc)

    @app.get('/api/collections/sagas/status')
    def collections_sagas_status_api():
        from concurrent.futures import ThreadPoolExecutor, wait
        from core.collections_media import media_adapter
        from core.collections_sagas import auto_collections_status, load_plan
        db=get_db()
        libraries=[dict(row) for row in db.query(f'''SELECT l.*,s.name AS server_name,LOWER(TRIM(s.type)) AS provider,
            s.status AS server_status FROM libraries l JOIN servers s ON s.id=l.server_id
            WHERE LOWER(TRIM(s.type)) IN ('plex','jellyfin') AND {LIBRARY_TYPE_SQL}='movie'
            ORDER BY s.name COLLATE NOCASE,l.name COLLATE NOCASE''')]
        wanted=request.args.get('library',type=int)
        if wanted is not None:libraries=[row for row in libraries if row['id']==wanted]
        servers={row['id']:dict(row) for row in db.query('SELECT * FROM servers')}
        instances={}
        for row in db.query("SELECT * FROM collection_instances WHERE model='sagas' AND retired=0 ORDER BY created_at,id"):
            instances.setdefault(row['library_id'],dict(row))

        def read(library):
            adapter=None
            try:
                adapter=media_adapter(servers[library['server_id']],library)
                return auto_collections_status(adapter)
            except Exception as exc:
                log_handled_failure('collections.sagas.status',level='warning',library_id=library['id'])
                return {'state':'unknown','setting':None,'value':None,'error':'collections.sagas_status_failed','error_type':type(exc).__name__}
            finally:
                if adapter is not None:
                    try:adapter.close()
                    except Exception:pass
        reachable=[row for row in libraries if str(row.get('server_status') or '').strip().lower()=='up']
        executor=ThreadPoolExecutor(max_workers=4)
        futures={row['id']:executor.submit(read,row) for row in reachable}
        wait(list(futures.values()),timeout=12)
        executor.shutdown(wait=False,cancel_futures=True)
        rows=[]
        for library in libraries:
            future=futures.get(library['id'])
            status=(future.result() if future is not None and future.done() and not future.cancelled() else
                    {'state':'unknown','setting':None,'value':None,
                     'error':'collections.sagas_status_timeout' if future is not None else 'collections.sagas_server_offline'})
            instance=instances.get(library['id'])
            config=json.loads(instance['config_json']) if instance else {}
            plan=load_plan(db,instance['id']) if instance else None
            rows.append({'library_id':library['id'],'library_name':library['name'],'server_name':library['server_name'],
                'provider':library['provider'],'status':status,
                'instance':{'id':instance.get('group_id') or instance['id'],'enabled':bool(instance['enabled']),
                            'dry_run':config.get('dry_run',True) is not False,'state':instance['state'],
                            'last_error':instance['last_error'],
                            'plan_updated_at':plan['updated_at'] if plan else None} if instance else None})
        response=jsonify(ok=True,libraries=rows)
        response.headers['Cache-Control']='no-store'
        return response

    def sagas_instance(db,instance_id):
        rows=[row for row in group_members(db,instance_id) if row['model']=='sagas' and not row['retired']]
        if not rows:raise ValueError('collections.not_found')
        return rows[0]

    @app.get('/api/collections/<instance_id>/sagas-plan')
    def collections_sagas_plan_api(instance_id):
        from core.collections_sagas import load_plan
        try:
            db=get_db()
            instance=sagas_instance(db,instance_id)
            config=json.loads(instance['config_json'])
            response=jsonify(ok=True,plan=load_plan(db,instance['id']),
                choices={'keep':config.get('origin_keep',[]),'remove':config.get('origin_remove',[])},
                dry_run=config.get('dry_run',True) is not False,enabled=bool(instance['enabled']))
            response.headers['Cache-Control']='no-store'
            return response
        except (ValueError,TypeError) as exc:
            return failure(exc)

    @app.post('/api/collections/<instance_id>/sagas-choices')
    def collections_sagas_choices_api(instance_id):
        from core.collections_sagas import choice_ids
        try:
            db=get_db()
            payload=collection_request_payload()
            keep=choice_ids(payload.get('keep'));remove=[value for value in choice_ids(payload.get('remove')) if value not in keep]
            with db.transaction() as cur:
                row=cur.execute("SELECT * FROM collection_instances WHERE (group_id=? OR id=?) AND model='sagas' AND retired=0",
                    (instance_id,instance_id)).fetchone()
                if not row:raise ValueError('collections.not_found')
                config=json.loads(row['config_json'])
                config.update(origin_keep=keep,origin_remove=remove)
                cur.execute('UPDATE collection_instances SET config_json=?,updated_at=? WHERE id=?',(json.dumps(config),stamp(),row['id']))
            get_logger('collections').info('Sagas origin choices saved instance=%s keep=%s remove=%s',row['id'],len(keep),len(remove))
            return jsonify(ok=True,choices={'keep':keep,'remove':remove})
        except (ValueError,TypeError) as exc:
            return failure(exc)

    @app.post('/api/collections/<instance_id>/sagas-apply')
    def collections_sagas_apply_api(instance_id):
        """Leave the dry run: the next runs change the server."""
        from core.collections_sagas import ensure_auto_collections_off
        from tasks_engine import enqueue_task
        try:
            db=get_db()
            instance=sagas_instance(db,instance_id)
            if not instance['enabled']:raise ValueError('collections.collection_disabled')
            settings=db.query_one('SELECT enable_cron_jobs FROM settings WHERE id=1')
            task=db.query_one("SELECT id,enabled FROM tasks WHERE name='run_collections'")
            if not task or not task['enabled'] or not settings or not settings['enable_cron_jobs']:
                raise ValueError('collections.task_disabled')
            ensure_auto_collections_off(db,instance['library_id'])
            previous=instance['config_json']
            config=json.loads(previous);config['dry_run']=False
            db.execute('UPDATE collection_instances SET config_json=?,updated_at=? WHERE id=?',(json.dumps(config),stamp(),instance['id']))
            try:
                request_run(db,instance['id'],'sync')
            except Exception:
                db.execute('UPDATE collection_instances SET config_json=? WHERE id=?',(previous,instance['id']))
                raise
            get_logger('collections').info('Sagas dry run turned off instance=%s library=%s',instance['id'],instance['library_id'])
            from core.collections_control import start_controls
            start_controls(db)
            enqueue_task(int(task['id']))
            return jsonify(ok=True,queued=True),202
        except (ValueError,TypeError) as exc:
            return failure(exc)

    @app.post('/api/collections/<instance_id>/duplicate')
    def collections_duplicate_api(instance_id):
        from secret_store import decrypt_secret
        try:
            db = get_db()
            source = next(iter(group_members(db,instance_id)),None)
            payload = request.get_json(silent=True)
            if not source or not isinstance(payload,dict):
                raise ValueError('collections.not_found')
            if payload.get('model') != source['model']:
                raise ValueError('collections.duplicate_library_hint')
            instance = save_instance(db,payload)
            return jsonify(ok=True,instance=instance)
        except (ValueError,TypeError) as exc:
            return failure(exc)

    @app.post('/api/collections/<instance_id>/run')
    def collections_run_api(instance_id):
        from tasks_engine import enqueue_task
        try:
            db = get_db()
            settings = db.query_one('SELECT enable_cron_jobs FROM settings WHERE id=1')
            task = db.query_one("SELECT id,enabled FROM tasks WHERE name='run_collections'")
            if not task or not task['enabled'] or not settings or not settings['enable_cron_jobs']:
                raise ValueError('collections.task_disabled')
            payload = collection_request_payload()
            request_run(db,instance_id,payload.get('kind','sync'))
            from core.collections_control import start_controls
            start_controls(db)
            if not enqueue_task(int(task['id'])):
                # Persisted request remains visible and can be picked up after re-enabling cron.
                raise ValueError('collections.task_disabled')
            return jsonify(ok=True,queued=True),202
        except (ValueError,TypeError) as exc:
            return failure(exc)
