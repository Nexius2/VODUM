"""Bundled posters, resolved from an allowlist without public-server URLs."""
from pathlib import Path
from core.collections_platforms_catalog import PLATFORMS
from core.collections_awards_catalog import AWARDS
from core.collections_anime_catalog import CHARTS as ANIME_CHARTS
from core.collections_imdb_catalog import CHARTS as IMDB_CHARTS
from core.collections_tmdb_catalog import CHARTS as TMDB_CHARTS
from core.collections_seasonal_calendar import EVENT_IDS
from core.collections_universes_catalog import UNIVERSES
from core.collections_library_groups_catalog import GENRE_FAMILIES, POSTER_DECADES, QUALITY_TIERS, genre_family

POSTER_DIR=Path(__file__).parent/'assets'/'collection_posters'

# One canonical file per poster, without a version suffix. A new artwork
# replaces the file in place: publication compares file digests
# (collection_object_artwork), so Plex/Jellyfin receive the new image on the
# next run without any reference to migrate.
POSTERS={**{f'{provider}_{chart}':f'{provider}-{chart}.png' for provider in ('myanimelist','anilist') for chart in ANIME_CHARTS},**{'platform_'+key:'platform-'+key+'.png' for key in PLATFORMS},**{'continent_'+region:'continent-'+region+'.png' for region in ('africa','americas','asia','europe','oceania')},**{'tmdb_'+chart:('tmdb-trending.png' if chart.startswith('trending_') else 'tmdb-'+chart+'.png') for chart in TMDB_CHARTS},**{'awards_'+award:'awards-'+award+'.png' for award in AWARDS},**{'imdb_'+chart:'imdb-'+chart+'.png' for chart in IMDB_CHARTS},**{'seasonal_'+event:'seasonal-'+event+'.png' for event in EVENT_IDS},
         'hidden_gems':'hidden-gems.png',
         'streaming_country':'top-streaming-country.png',
         'kids':'kids.png', 'family':'family.png', 'recently_added':'recently-added.png',
         'memoria':'memoria.png', 'franchises':'franchises.png',
         **{'universe_'+key:('universe-'+key+'.png' if (POSTER_DIR/('universe-'+key+'.png')).is_file() else 'franchises.png') for key in UNIVERSES},
         'top_country_popular':'top-country-most-popular.png',
         'top_country_top':'top-country-top-rated.png',
         'spotlight':'spotlight.png', 'recent_releases':'latest-releases-country.png',
         **{'streaming_'+region:'top-streaming-'+region+'.png' for region in
            ('worldwide','africa','americas','asia','europe','oceania')}}
# Genre, decade and quality artwork is optional: a missing file leaves the
# server's own artwork instead of failing the publication.
POSTERS.update({key:filename for key,filename in {
    'genre':'genre.png',**{'genre_'+family:'genre-'+family+'.png' for family in GENRE_FAMILIES},
    'decade':'decade.png',**{'decade_'+str(decade):'decade-'+str(decade)+'.png' for decade in POSTER_DECADES},
    **{'quality_'+tier:'quality-'+tier+'.png' for tier in QUALITY_TIERS}}.items() if (POSTER_DIR/filename).is_file()})


def streaming_poster_key(model, config):
    if model=='hidden_gems':return 'hidden_gems'
    if model=='top_country':
        return {'top':'top_country_top','popular':'top_country_popular'}.get(config.get('country_chart','top'))
    if model=='streaming_country':return 'streaming_country'
    if model=='streaming_worldwide':
        key='streaming_'+str(config.get('region','worldwide'))
        return key if key in POSTERS and key!='streaming_country' else None
    return None


def collection_poster(key):
    filename=POSTERS.get(key) if isinstance(key,str) else None
    if not filename:return None
    path=POSTER_DIR/filename
    if not path.is_file():raise ValueError('collections.poster_failed')
    return path


def publication_poster(key,config,title):
    """Bundled artwork, or the plain poster when the collection asks for it."""
    path=collection_poster(key)
    if not path:return None
    from core.collections_basic_posters import poster_style, basic_poster
    if poster_style(config)=='basic':
        return basic_poster(key,title,config.get('language','fr'))
    return path


def object_poster_key(record,config):
    """Resolve existing child artwork without running its discovery engine."""
    explicit=config.get('collection_poster')
    if explicit in POSTERS:return explicit
    child=str(record.get('person_key') or '')
    tail=child.rsplit(':',1)[-1]
    if child.startswith('franchise:') and tail.startswith('universe_v2_'):
        key='universe_'+tail.removeprefix('universe_v2_')
        if key not in POSTERS:key='franchises'
    elif child.startswith('platform:'):key='platform_'+tail
    elif child.startswith('continent:'):key='continent_'+tail
    elif child.startswith('seasonal:'):key='seasonal_'+tail
    elif child.startswith('genre:'):key='genre_'+(genre_family(tail) or '') if genre_family(tail) else 'genre'
    elif child.startswith('decade:'):key='decade_'+tail if tail.isdigit() and int(tail) in POSTER_DECADES else 'decade'
    elif child.startswith('quality:'):key='quality_'+tail
    else:
        model=config.get('_collection_model') or child
        key=streaming_poster_key(model,config)
        if not key:
            key={'imdb':'imdb_'+config.get('imdb_chart','top'),
                 'myanimelist':'myanimelist_'+config.get('myanimelist_chart','tv'),
                 'anilist':'anilist_'+config.get('anilist_chart','tv'),
                 'tmdb':'tmdb_'+config.get('tmdb_chart','top_movies'),
                 'awards':'awards_'+config.get('award','oscars')}.get(model,model)
    return key if key in POSTERS else None


def plex_has_custom_poster(obj):
    for poster in obj.posters():
        if poster.selected is True:
            key=str(getattr(poster,'key','') or '').lower()
            provider=str(getattr(poster,'provider','') or '').lower()
            if 'composite' not in key and provider not in ('composite','generated'):
                return True
    return False
