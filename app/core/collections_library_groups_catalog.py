"""Values, names and artwork keys of the genre, decade and quality collections.

Kept free of publication imports so the poster allowlist can use it.
"""
import json
import unicodedata
from pathlib import Path

LIBRARY_GROUP_MODELS = ('genres', 'decades', 'quality')
QUALITY_TIERS = ('4k', '1080', '720', 'sd')
POSTER_DECADES = tuple(range(1900, 2040, 10))


def normalized(value):
    return ''.join(char for char in unicodedata.normalize('NFKD', str(value)).casefold() if char.isalnum())


_GENRE_DATA = json.loads((Path(__file__).resolve().parents[1]/'data'/'collection_genres.json').read_text(encoding='utf-8'))
GENRE_FAMILIES = tuple(_GENRE_DATA['genres'])
GENRE_ALIASES = {normalized(alias): family for family, aliases in _GENRE_DATA['genres'].items()
                 for alias in (family, *aliases)}


# Distinct genres that only borrow a family poster: never merged with it.
GENRE_POSTER_ONLY = frozenset(normalized(alias) for alias in _GENRE_DATA.get('poster_only', []))


def genre_merge_family(key):
    """Family of a folded genre name when it is the same genre as the family (translation or spelling)."""
    return None if key in GENRE_POSTER_ONLY else GENRE_ALIASES.get(key)


def merge_genres(counts, labels, preferred=()):
    """{genre key: group key} and {group key: label}: one group per genre, whatever its language.

    The group is named after its most frequent name. Its key stays the one of an
    existing collection when there is one, so published collections are kept.
    """
    families = {}
    for key in counts:
        families.setdefault(genre_merge_family(key) or 'key:'+key, []).append(key)
    mapping, names = {}, {}
    for members in families.values():
        rank = sorted(members, key=lambda key: (-counts[key], str(labels[key]).casefold(), key))
        existing = [key for key in rank if key in preferred]
        group = (existing or rank)[0]
        names[group] = labels[rank[0]]
        mapping.update({key: group for key in members})
    return mapping, names


def genre_family(name):
    """Poster family of a server genre; None when VODUM has no dedicated artwork."""
    return GENRE_ALIASES.get(normalized(name))


def row_genres(row):
    """Distinct genres of a media, keyed by their folded form, keeping the server spelling."""
    values = {}
    for value in row.get('genres') or []:
        if isinstance(value, dict):
            value = value.get('name') or value.get('tag') or ''
        label = ' '.join(str(value).split())
        key = normalized(label)
        if key and len(label) <= 100:
            values.setdefault(key, label)
    return values


def row_decade(row):
    year = row.get('year')
    if not (isinstance(year, int) and not isinstance(year, bool)) and str(year or '').isdigit():
        year = int(year)
    if not isinstance(year, int) or isinstance(year, bool):
        released = str(row.get('release_date') or '')[:4]
        year = int(released) if released.isdigit() else None
    if not isinstance(year, int) or not 1870 <= year <= 2200:
        return None
    return year - year % 10


def _positive(value):
    try:
        value = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if value > 0 else None


def quality_tier(row):
    """4K, 1080p, 720p or SD tier; the width classifies cropped (scope) films correctly."""
    width = _positive(row.get('video_width'))
    if width:
        return '4k' if width >= 3200 else '1080' if width >= 1700 else '720' if width >= 1100 else 'sd'
    height = _positive(row.get('video_height'))
    if height:
        return '4k' if height >= 1800 else '1080' if height >= 950 else '720' if height >= 650 else 'sd'
    resolution = str(row.get('video_resolution') or '').strip().lower().removesuffix('p')
    if resolution in ('4k', '2160', 'uhd'):
        return '4k'
    if resolution in ('1080', '720'):
        return resolution
    if resolution in ('sd', '480', '576', '540', '360', '240'):
        return 'sd'
    return None


DECADE_NAMES = {
    'fr': lambda decade: 'Années ' + str(decade),
    'en': lambda decade: str(decade) + 's',
    'de': lambda decade: str(decade) + 'er',
    'es': lambda decade: 'Años ' + str(decade),
    'it': lambda decade: 'Anni ' + str(decade),
}

QUALITY_NAMES = {
    'fr': {'4k': '4K Ultra HD', '1080': 'Full HD 1080p', '720': 'HD 720p', 'sd': 'Définition standard'},
    'en': {'4k': '4K Ultra HD', '1080': 'Full HD 1080p', '720': 'HD 720p', 'sd': 'Standard definition'},
    'de': {'4k': '4K Ultra HD', '1080': 'Full HD 1080p', '720': 'HD 720p', 'sd': 'Standardauflösung'},
    'es': {'4k': '4K Ultra HD', '1080': 'Full HD 1080p', '720': 'HD 720p', 'sd': 'Definición estándar'},
    'it': {'4k': '4K Ultra HD', '1080': 'Full HD 1080p', '720': 'HD 720p', 'sd': 'Definizione standard'},
}


def decade_collection_name(decade, language='fr'):
    return DECADE_NAMES.get(language, DECADE_NAMES['en'])(int(decade))


def quality_collection_name(tier, language='fr'):
    return QUALITY_NAMES.get(language, QUALITY_NAMES['en'])[tier]


def group_poster_key(model, value):
    if model == 'genres':
        family = genre_family(value) if value else None
        return 'genre_'+family if family else 'genre'
    if model == 'decades':
        return 'decade_'+str(value) if int(value) in POSTER_DECADES else 'decade'
    return 'quality_'+str(value)


def group_values(model, row):
    """{value key: label source} of one inventory row for the model."""
    if model == 'genres':
        return row_genres(row)
    if model == 'decades':
        decade = row_decade(row)
        return {str(decade): decade} if decade is not None else {}
    tier = quality_tier(row)
    return {tier: tier} if tier else {}


def library_choices(db, model, library_ids, language='fr'):
    """Values found in the cached snapshots of the libraries, for the configuration form."""
    counts, labels = {}, {}
    row_keys = []
    ready = False
    for library_id in library_ids:
        meta = db.query_one('SELECT generation FROM collection_inventory WHERE library_id=?', (library_id,))
        if not meta or not meta['generation']:
            continue
        ready = True
        # Read only the needed fields: large libraries hold tens of thousands of snapshots.
        for item in db.query('''SELECT json_extract(data_json,'$.genres') AS genres,json_extract(data_json,'$.year') AS year,
                json_extract(data_json,'$.release_date') AS release_date,json_extract(data_json,'$.video_resolution') AS video_resolution,
                json_extract(data_json,'$.video_width') AS video_width,json_extract(data_json,'$.video_height') AS video_height
                FROM collection_inventory_media WHERE library_id=?''', (library_id,)):
            row = dict(item)
            row['genres'] = json.loads(row['genres']) if isinstance(row['genres'], str) and row['genres'].startswith('[') else []
            values = group_values(model, row)
            for key, label in values.items():
                counts[key] = counts.get(key, 0)+1
                labels.setdefault(key, label)
            if model == 'genres':
                row_keys.append(tuple(values))
    if model == 'genres':
        # Count each media once per merged genre (Musique + Musical, for example).
        mapping, names = merge_genres(counts, labels)
        counts, labels = {}, names
        for keys in row_keys:
            for group in {mapping[key] for key in keys}:
                counts[group] = counts.get(group, 0)+1
    if model == 'decades':
        rows = [{'key': key, 'label': decade_collection_name(int(key), language), 'count': counts[key]}
                for key in sorted(counts, key=int, reverse=True)]
    else:
        rows = [{'key': key, 'label': labels[key], 'count': counts[key]}
                for key in sorted(counts, key=lambda key: (-counts[key], str(labels[key]).casefold()))]
    return {'ready': ready, 'choices': rows}
