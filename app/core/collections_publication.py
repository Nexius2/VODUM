"""Persist publication inputs so automatic continuations never rediscover media."""
import hashlib
import time
import json
from datetime import timedelta
from core.collection_inventory import CachedCollectionMedia, serializable_media, scope_key
from core.collections_repository import stamp,utcnow
from core.collections_library_groups_catalog import (LIBRARY_GROUP_MODELS, QUALITY_TIERS, decade_collection_name,
    quality_collection_name)

PENDING={'collections.membership_pending','collections.order_pending'}


def signature(instance):
    config=json.loads(instance['config_json'])
    for key in ('visibility','priority','mode','arr_enabled','arr_server','poster_style'):config.pop(key,None)
    inputs=[instance['model'],instance['library_id'],config]
    if instance['model']=='streaming_country':
        inputs.append('regional-tmdb-charts-v3')
    return hashlib.sha256(json.dumps(inputs,sort_keys=True).encode()).hexdigest()


def record_plan(db,record,title,matches,config):
    if not record.get('instance_id') or not record.get('id'):return
    db.execute("""INSERT INTO collection_publication_plans VALUES(?,?,?,?,?)
        ON CONFLICT(object_id) DO UPDATE SET title=excluded.title,media_json=excluded.media_json,config_json=excluded.config_json""",
        (record['id'],record['instance_id'],title,json.dumps([serializable_media(row) for row in matches]),json.dumps(config)))



def current_group_presentation(record,title,config):
    from core.collections_posters import object_poster_key
    key=str(record.get('person_key') or '')
    tail=key.split(':',1)[-1]
    language=config.get('language','fr')
    if key.startswith('decade:') and tail.isdigit():
        title=decade_collection_name(int(tail),language)
    elif key.startswith('quality:') and tail in QUALITY_TIERS:
        title=quality_collection_name(tail,language)
    poster=object_poster_key(record,{name:value for name,value in config.items() if name!='collection_poster'})
    config={**config,'sort':'release','native_release_order':True}
    return title,{**config,'collection_poster':poster} if poster else config


def finish_plan(db,object_id,warnings):
    if not PENDING.intersection(warnings or []):
        db.execute('DELETE FROM collection_publication_plans WHERE object_id=?',(object_id,))


def prepare_batch(db,instance,result):
    # Sagas checks the server option and origin collections on every run.
    if instance['model']=='sagas':return
    # Unfinished acquisition and discovery still need their own engine.
    config=json.loads(instance['config_json']);diagnostics=result.get('diagnostics',{})
    arr_complete=(result.get('stage')=='complete' and not diagnostics.get('catalog_acquisition_pending')
        and not any(warning.startswith(('collections.arr_pending','collections.arr_blocked','collections.arr_server_offline','collections.arr_media_failed'))
            for warning in result.get('warnings',[])))
    if config.get('arr_enabled') and not arr_complete:return
    if result.get('errors') or any(
        diagnostics.get(key) for key in ('availability_deferred','origin_deferred','publication_deferred')):return
    if not db.query_one('SELECT object_id FROM collection_publication_plans WHERE instance_id=? LIMIT 1',(instance['id'],)):return
    inventory=db.query_one('SELECT generation FROM collection_inventory WHERE library_id=?',(instance['library_id'],))
    result.setdefault('diagnostics',{})['publication_arr_complete']=bool(config.get('arr_enabled') and arr_complete)
    result['diagnostics']['publication_arr_server']=config.get('arr_server')
    db.execute("""INSERT OR REPLACE INTO collection_publication_batches VALUES(?,?,?,?)""",
        (instance['id'],signature(instance),inventory['generation'] if inventory else None,json.dumps(result)))


def resume_batch(db,instance,*,heartbeat,budget_seconds=600,clock=time.monotonic):
    batch=db.query_one('SELECT * FROM collection_publication_batches WHERE instance_id=?',(instance['id'],))
    if not batch:return None
    result=json.loads(batch['result_json'])
    current_config=json.loads(instance['config_json'])
    acquisition_valid=(not current_config.get('arr_enabled') or result.get('diagnostics',{}).get('publication_arr_complete')
        and result.get('diagnostics',{}).get('publication_arr_server')==current_config.get('arr_server'))
    inventory=db.query_one('SELECT * FROM collection_inventory WHERE library_id=?',(instance['library_id'],))
    library=dict(db.query_one('SELECT * FROM libraries WHERE id=?',(instance['library_id'],)))
    server=dict(db.query_one('SELECT * FROM servers WHERE id=?',(library['server_id'],)))
    valid=(inventory and inventory['generation'] and not inventory['last_error']
        and inventory['completed_at']
        and inventory['completed_at']>=stamp(utcnow()-timedelta(hours=36))
        and inventory['scope']==scope_key(server,library)
        and batch['signature']==signature(instance) and batch['generation']==inventory['generation']
        and acquisition_valid
        and (not instance['next_run'] or instance['next_run']>stamp()))
    if not valid:
        discard_batch(db,instance['id']);return None
    adapter=CachedCollectionMedia(db,server,library);adapter.heartbeat=heartbeat
    result['warnings']=[warning for warning in result.get('warnings',[]) if warning not in PENDING]
    result['stage']='publish';result.setdefault('diagnostics',{})['publication_resumed']=True
    plans=db.query("""SELECT p.*,o.remote_id,o.person_key,o.state FROM collection_publication_plans p
        JOIN collection_objects o ON o.id=p.object_id WHERE p.instance_id=? ORDER BY p.object_id""",(instance['id'],))
    groups=instance['model'] in LIBRARY_GROUP_MODELS
    cursor_key=json.dumps(['publication-resume-cursor-v1',instance['id']])
    if groups:
        # Whole-library groups can hold thousands of members per collection:
        # bound each continuation and resume after the last collection reached.
        plans=list(plans)
        cursor=db.query_one('SELECT data_json FROM collection_discovery_cache WHERE cache_key=?',(cursor_key,))
        after=json.loads(cursor['data_json']).get('after') if cursor else None
        start=next((index for index,plan in enumerate(plans) if plan['object_id']>str(after)),0) if after else 0
        plans=plans[start:]+plans[:start]
    started=clock()
    try:
        for plan in plans:
            heartbeat()
            if groups and clock()-started>=budget_seconds:
                result['warnings'].append('collections.membership_pending')
                db.execute("UPDATE collection_instances SET requested='sync' WHERE id=? AND enabled=1 AND retired=0 AND requested IS NULL",
                           (instance['id'],))
                break
            if groups:
                db.execute('''INSERT INTO collection_discovery_cache(cache_key,data_json,updated_at) VALUES(?,?,?)
                    ON CONFLICT(cache_key) DO UPDATE SET data_json=excluded.data_json,updated_at=excluded.updated_at''',
                    (cursor_key,json.dumps({'after':plan['object_id']}),stamp()))
            config=json.loads(plan['config_json'])
            matches=adapter.restore_items(json.loads(plan['media_json']))
            record={'id':plan['object_id'],'instance_id':instance['id'],'remote_id':plan['remote_id'],
                'person_key':plan['person_key'],'state':plan['state'],'title':plan['title']}
            title=plan['title']
            if instance['model'] in LIBRARY_GROUP_MODELS:
                # A plan saved by an earlier version keeps its old name and
                # artwork: always continue with the current ones.
                title,config=current_group_presentation(record,title,config)
            def created(remote_id):
                db.execute("UPDATE collection_objects SET remote_id=?,state='created' WHERE id=?",(remote_id,record['id']))
            try:
                result['warnings'].extend(adapter.sync(record,title,matches,config,created) or [])
            except Exception as exc:
                from core.collections_media import CollectionOwnershipError
                if instance['model']!='franchises' or not isinstance(exc,CollectionOwnershipError) or str(exc)!='collections.title_collision':
                    raise
                # Old batches may still contain blocked franchises. Treat these
                # exactly as discovery does, and continue the other child plans.
                finish_plan(db,record['id'],[])
                result['errors']=[code for code in result.get('errors',[]) if code!='collections.title_collision']
                result['warnings'].extend(['collections.title_collision','collections.title_collision:'+str(plan['title'])])
                providers=result['diagnostics'].setdefault('providers',[])
                if not any(row.get('id')==record['person_key'] and row.get('failure',{}).get('stage')=='title_collision' for row in providers):
                    providers.append({'id':record['person_key'],'name':plan['title'],'state':'error',
                        'source_kind':'collection_publication','failure':{'stage':'title_collision'}})
                continue
            db.execute("UPDATE collection_objects SET state='synced' WHERE id=?",(record['id'],))
        result['warnings']=list(dict.fromkeys(result['warnings']))
        result['stage']='complete'
        if db.query_one('SELECT object_id FROM collection_publication_plans WHERE instance_id=? LIMIT 1',(instance['id'],)):
            db.execute('UPDATE collection_publication_batches SET result_json=? WHERE instance_id=?',(json.dumps(result),instance['id']))
        else:discard_batch(db,instance['id'])
        return result
    except Exception as exc:
        exc.result=result
        raise
    finally:adapter.close()


def discard_batch(db,instance_id):
    with db.transaction() as cursor:
        cursor.execute('DELETE FROM collection_publication_batches WHERE instance_id=?',(instance_id,))
        cursor.execute('DELETE FROM collection_publication_plans WHERE instance_id=?',(instance_id,))
