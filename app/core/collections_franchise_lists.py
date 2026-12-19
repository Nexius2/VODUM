"""Local franchise lists. Local membership and protected bundled defaults."""
import json
import re
from pathlib import Path

CATALOG=json.loads((Path(__file__).resolve().parents[1]/'data'/'franchise_lists.json').read_text(encoding='utf-8'))
SELECTION_VERSION = 4
LEGACY_DEFAULT_IDS = {'dcu', 'avp', 'fast', 'mcu', 'starwars', 'trek',
                      'stargate', 'wizarding_world', 'middle_earth'}
# Complete bundled default before the 2026-12-03 additions (selection version 2).
V2_DEFAULT_IDS = LEGACY_DEFAULT_IDS | {
    'jurassic', 'terminator', 'matrix', 'james_bond', 'mission_impossible', 'conjuring',
    'indiana_jones', 'pirates_caribbean', 'planet_apes', 'ghostbusters', 'transformers',
    'rocky_creed', 'john_wick', 'resident_evil', 'godzilla_kong', 'narnia', 'dune', 'shrek',
    'walking_dead', 'game_thrones', 'yellowstone', 'doctor_who', 'dragon_ball'}
# Complete bundled default before the Marvel and DC sub-lists (selection version 3).
V3_DEFAULT_IDS = V2_DEFAULT_IDS | {
    'twilight', 'reacher', 'pretty_little_liars', 'power', 'chicago', 'ncis', 'law_order', 'csi', 'fbi',
    'breaking_bad', 'dexter', 'vampire_diaries', 'the_boys', 'greys_anatomy', 'sons_anarchy', 'karate_kid',
    'madagascar', 'despicable_me', 'nine_one_one', 'vikings'}
SCHEMA="""
CREATE TABLE IF NOT EXISTS franchise_lists (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
 is_vodum INTEGER NOT NULL DEFAULT 1,
 order_mode TEXT NOT NULL DEFAULT 'auto',
 parent_id TEXT
);
CREATE TABLE IF NOT EXISTS franchise_list_items (
 list_id TEXT NOT NULL REFERENCES franchise_lists(id) ON DELETE CASCADE,
 provider TEXT NOT NULL CHECK(provider IN ('tmdb','imdb','tvdb')),
 media_type TEXT NOT NULL CHECK(media_type IN ('movie','tv')),
 external_id TEXT NOT NULL, title TEXT, year TEXT,
 poster_path TEXT, metadata_state TEXT NOT NULL DEFAULT 'pending',
 metadata_error TEXT, metadata_checked_at TEXT,
 enabled INTEGER NOT NULL DEFAULT 1, is_vodum INTEGER NOT NULL DEFAULT 1,
 chronology INTEGER,
 PRIMARY KEY(list_id,provider,media_type,external_id)
);
"""


def seed_lists(cursor):
    for row in CATALOG['lists']:
        if not re.fullmatch(r'[a-z0-9_]+',row['id']) or not row['name']:
            raise ValueError('Invalid local franchise list')
        cursor.execute('INSERT OR IGNORE INTO franchise_lists(id,name) VALUES(?,?)',(row['id'],row['name']))
        for item in row['items']:
            provider,kind,identifier=item['provider'],item['media_type'],str(item['external_id'])
            if provider not in ('tmdb','imdb','tvdb') or kind not in ('movie','tv') or not re.fullmatch(r'tt[0-9]+' if provider=='imdb' else r'[1-9][0-9]*',identifier):
                raise ValueError('Invalid local franchise identity')
            cursor.execute('INSERT OR IGNORE INTO franchise_list_items(list_id,provider,media_type,external_id,title,year) VALUES(?,?,?,?,?,?)',(row['id'],provider,kind,identifier,item.get('title'),item.get('year')))
    sync_bundled_parents(cursor)
    rename_bundled_lists(cursor)
    remove_withdrawn_items(cursor)


def _catalog_parents():
    ids={row['id'] for row in CATALOG['lists']}
    parents={row['id']:row.get('parent') for row in CATALOG['lists']}
    for key,parent in parents.items():
        # One level only: a parent list contains sub-lists, never another parent.
        if parent is not None and (parent not in ids or parent==key or parents.get(parent)):
            raise ValueError('Invalid local franchise parent')
    return parents


def sync_bundled_parents(cursor):
    """Keep the bundled parent/sub-list links in step with the catalog."""
    for key,parent in _catalog_parents().items():
        cursor.execute('UPDATE franchise_lists SET parent_id=? WHERE id=? AND is_vodum=1',(parent,key))


def rename_bundled_lists(cursor):
    """Apply catalog renames once; a name the admin changed is kept."""
    for entry in CATALOG.get('renamed_lists', []):
        cursor.execute('UPDATE franchise_lists SET name=? WHERE id=? AND is_vodum=1 AND name=?',
                       (entry['to'],entry['id'],entry['from']))


def remove_withdrawn_items(cursor):
    """Withdraw bundled entries removed from the catalog after an audit.

    Seeding only inserts, so a correction would otherwise never reach existing
    installations. Only bundled rows are removed: an entry the admin added
    themselves (is_vodum=0) is their choice and is kept.
    """
    for item in CATALOG.get('removed_items', []):
        cursor.execute('DELETE FROM franchise_list_items WHERE list_id=? AND provider=? AND media_type=? AND external_id=? AND is_vodum=1',
                       (item['list_id'],item['provider'],item['media_type'],str(item['external_id'])))


def catalog_title(list_id, provider, kind, identifier):
    """Display fallback from the bundled catalog; never stored over local metadata."""
    return _CATALOG_TITLES.get((list_id,provider,kind,str(identifier)))


# reference_title documents the catalog (IMDb title checked during the audit). It
# is only displayed: storing it would block the localized TMDb title.
_CATALOG_TITLES={(row['id'],item['provider'],item['media_type'],str(item['external_id'])):item.get('title') or item['reference_title']
                 for row in CATALOG['lists'] for item in row['items'] if item.get('title') or item.get('reference_title')}


# Story order of the main continuity, bundled per list. Entries without a
# position (LEGO, Elseworlds, separate continuities, specials) follow by release.
_CATALOG_CHRONOLOGY={(row['id'],item['provider'],item['media_type'],str(item['external_id'])):item['chronology']
                     for row in CATALOG['lists'] for item in row['items'] if type(item.get('chronology')) is int}
ORDER_MODES=('auto','release')


def bundled_chronology(list_id, provider, kind, identifier):
    return _CATALOG_CHRONOLOGY.get((list_id,provider,kind,str(identifier)))


def has_bundled_chronology(list_id):
    return any(key[0]==list_id for key in _CATALOG_CHRONOLOGY)


def order_source(db, list_id):
    """'custom' (saved by the admin) > 'vodum' (bundled story order) > 'release'."""
    row=db.query_one('SELECT order_mode FROM franchise_lists WHERE id=?',(list_id,))
    if row is not None and row['order_mode']=='release':
        return 'release'
    if db.query_one('SELECT 1 FROM franchise_list_items WHERE list_id=? AND chronology IS NOT NULL LIMIT 1',(list_id,)):
        return 'custom'
    return 'vodum' if has_bundled_chronology(list_id) else 'release'


def apply_order(source, list_id, items):
    """Set each item's effective 'chronology' for the given order source."""
    for item in items:
        if source=='release':
            item['chronology']=None
        elif source=='vodum':
            item['chronology']=bundled_chronology(list_id,item['provider'],item['media_type'],item['external_id'])
    return items


def definitions(db=None):
    if db is None:
        rows=[{'id':row['id'],'name':row['name'],'enabled':1,'is_vodum':1,'parent_id':row.get('parent')} for row in CATALOG['lists']]
        kinds={row['id']:{item['media_type'] for item in row['items']} for row in CATALOG['lists']}
    else:
        rows=[dict(row) for row in db.query('SELECT id,name,enabled,is_vodum,parent_id FROM franchise_lists ORDER BY rowid')]
        kinds={}
        for row in db.query('SELECT DISTINCT list_id,media_type FROM franchise_list_items WHERE enabled=1'):
            kinds.setdefault(row['list_id'],set()).add(row['media_type'])
    # Media types shown by the list picker; a parent list also covers its sub-lists.
    for row in rows:
        types=set(kinds.get(row['id'],()))
        for child in rows:
            if child.get('parent_id')==row['id'] and child['id']!=row['id'] and child['enabled']:
                types|=kinds.get(child['id'],set())
        row['media_types']=sorted(types)
    return rows


def default_list_ids(db=None):
    return [row['id'] for row in definitions(db) if row.get('is_vodum')]


def upgrade_franchise_selections(cursor):
    """Expand a former complete default once; preserve deliberate subsets."""
    defaults = [row['id'] for row in CATALOG['lists']]
    rows = list(cursor.execute("SELECT id,config_json FROM collection_instances WHERE model='franchises'"))
    for identifier, raw in rows:
        config = json.loads(raw or '{}')
        version = config.get('franchise_selection_version', 0)
        if version >= SELECTION_VERSION:
            continue
        selected = config.get('franchise_lists')
        if isinstance(selected, list) and set(selected) == LEGACY_DEFAULT_IDS:
            config['franchise_lists'] = defaults
        elif isinstance(selected, list) and ((version == 2 and V2_DEFAULT_IDS <= set(selected))
                                             or (version == 3 and V3_DEFAULT_IDS <= set(selected))):
            # Every bundled list was selected: add the new bundled lists, keep custom ones.
            config['franchise_lists'] = list(dict.fromkeys([*selected, *defaults]))
        config['franchise_selection_version'] = SELECTION_VERSION
        cursor.execute('UPDATE collection_instances SET config_json=? WHERE id=?',
                       (json.dumps(config), identifier))


def own_list_items(db,key,kind):
    if db is None:
        row=next(row for row in CATALOG['lists'] if row['id']==key)
        return [dict(item) for item in row['items'] if item['media_type']==kind]
    items=[dict(row) for row in db.query('SELECT * FROM franchise_list_items WHERE list_id=? AND media_type=? AND enabled=1 ORDER BY rowid',(key,kind))]
    return apply_order(order_source(db,key),key,items)


def child_list_ids(db,key):
    """Enabled sub-lists whose titles a parent list also contains."""
    if db is None:
        return [row['id'] for row in CATALOG['lists'] if row.get('parent')==key and row['id']!=key]
    return [row['id'] for row in db.query('SELECT id FROM franchise_lists WHERE parent_id=? AND id<>? AND enabled=1 ORDER BY rowid',(key,key))]


def list_items(db,key,kind):
    """A list's own titles, then the titles of its sub-lists (computed, never copied).

    The parent keeps its own order; sub-list titles it does not already hold
    follow by release date.
    """
    items=own_list_items(db,key,kind)
    seen={(item['provider'],str(item['external_id'])) for item in items}
    for child in child_list_ids(db,key):
        for item in own_list_items(db,child,kind):
            identity=(item['provider'],str(item['external_id']))
            if identity in seen:
                continue
            seen.add(identity)
            items.append({**item,'chronology':None})
    return items
