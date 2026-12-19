"""Plain collection posters: a coloured background and the collection's own name.

Drawn on demand (Pillow, imported lazily) and kept in the local poster cache.
The file name depends on the drawn content, so a renamed collection gets a new
image whose digest differs, and Plex/Jellyfin receive it on the next run.
"""
import hashlib
import os
import threading
import time
from pathlib import Path

STYLES=('ai','basic')
_VERSION='basic-v1'
_SIZE=(1000,1500)
_FONT_DIR=Path(__file__).parent/'assets'/'fonts'
_LOCK=threading.Lock()
_last_prune=float('-inf')
_CACHE_TTL=90*24*3600

# (family, top colour, bottom colour)
_FAMILIES={
    'decade':('#b7791f','#3a2410'), 'genre':('#9b2c6f','#2e0f22'), 'quality':('#4a5568','#171b22'),
    'platform':('#6b46c1','#21173d'), 'streaming':('#6b46c1','#21173d'), 'continent':('#2c7a7b','#0f2a2b'),
    'awards':('#a8841a','#2d2408'), 'chart':('#c05621','#341709'), 'anime':('#d53f8c','#3a1027'),
    'seasonal':('#c53030','#350e0e'), 'family':('#2b6cb0','#1a2a4a'), 'new':('#2f855a','#13261d'),
    'franchise':('#2a4365','#0e1726'), 'spotlight':('#b83280','#33102a'), 'hidden_gems':('#319795','#0d2a29'),
    'memoria':('#4a5568','#15181d'), 'collection':('#3c4a63','#141a24'),
}
_LABELS={
    'fr':{'decade':'Décennie','genre':'Genre','quality':'Qualité','platform':'Plateforme','streaming':'Streaming',
          'continent':'Continent','awards':'Récompenses','chart':'Classement','anime':'Animation','seasonal':'Saison',
          'family':'Famille','new':'Nouveautés','franchise':'Franchise','spotlight':'À la une',
          'hidden_gems':'Pépites','memoria':'Hommage','collection':'Collection'},
    'en':{'decade':'Decade','genre':'Genre','quality':'Quality','platform':'Platform','streaming':'Streaming',
          'continent':'Continent','awards':'Awards','chart':'Chart','anime':'Anime','seasonal':'Season',
          'family':'Family','new':'New','franchise':'Franchise','spotlight':'Spotlight',
          'hidden_gems':'Hidden gems','memoria':'Tribute','collection':'Collection'},
    'de':{'decade':'Jahrzehnt','genre':'Genre','quality':'Qualität','platform':'Plattform','streaming':'Streaming',
          'continent':'Kontinent','awards':'Preise','chart':'Charts','anime':'Anime','seasonal':'Saison',
          'family':'Familie','new':'Neu','franchise':'Franchise','spotlight':'Im Fokus',
          'hidden_gems':'Geheimtipps','memoria':'Hommage','collection':'Sammlung'},
    'es':{'decade':'Década','genre':'Género','quality':'Calidad','platform':'Plataforma','streaming':'Streaming',
          'continent':'Continente','awards':'Premios','chart':'Ranking','anime':'Anime','seasonal':'Temporada',
          'family':'Familia','new':'Novedades','franchise':'Franquicia','spotlight':'Destacado',
          'hidden_gems':'Joyas ocultas','memoria':'Homenaje','collection':'Colección'},
    'it':{'decade':'Decennio','genre':'Genere','quality':'Qualità','platform':'Piattaforma','streaming':'Streaming',
          'continent':'Continente','awards':'Premi','chart':'Classifica','anime':'Anime','seasonal':'Stagione',
          'family':'Famiglia','new':'Novità','franchise':'Franchise','spotlight':'In primo piano',
          'hidden_gems':'Gemme nascoste','memoria':'Omaggio','collection':'Collezione'},
}


def poster_style(config):
    return 'basic' if isinstance(config,dict) and config.get('poster_style')=='basic' else 'ai'


def poster_family(key):
    key=str(key or '')
    for prefix,family in (('decade','decade'),('genre','genre'),('quality_','quality'),('platform_','platform'),
                          ('streaming_','streaming'),('continent_','continent'),('awards_','awards'),
                          ('imdb_','chart'),('tmdb_','chart'),('top_country_','chart'),('myanimelist_','anime'),
                          ('anilist_','anime'),('seasonal_','seasonal'),('universe_','franchise'),('franchises','franchise')):
        if key.startswith(prefix):return family
    return {'kids':'family','family':'family','recently_added':'new','recent_releases':'new','spotlight':'spotlight',
            'hidden_gems':'hidden_gems','memoria':'memoria'}.get(key,'collection')


def _cache_root():
    base=os.environ.get('VODUM_COLLECTION_POSTER_CACHE_DIR') or str(
        Path(os.environ.get('DATABASE_PATH','/appdata/database.db')).parent/'collection_posters')
    return Path(base)/'basic'


def _prune(root):
    global _last_prune
    if time.monotonic()-_last_prune<3600:return
    _last_prune=time.monotonic()
    limit=time.time()-_CACHE_TTL
    for path in root.glob('*.png'):
        try:
            if path.stat().st_mtime<limit:path.unlink()
        except OSError:pass


def _wrap(draw,text,font,width):
    lines,current=[],''
    for word in text.split():
        candidate=(current+' '+word).strip()
        if current and draw.textlength(candidate,font=font)>width:
            lines.append(current);current=word
        else:current=candidate
    if current:lines.append(current)
    return lines


def _title_layout(draw,title,width):
    from PIL import ImageFont
    for size in range(150,47,-6):
        font=ImageFont.truetype(str(_FONT_DIR/'Inter-ExtraBold.otf'),size)
        lines=_wrap(draw,title,font,width)
        if len(lines)<=4 and all(draw.textlength(line,font=font)<=width for line in lines):
            return font,lines
    return font,lines


def render_basic_poster(title,family,language='fr'):
    """Return PNG bytes for a plain poster."""
    from PIL import Image, ImageDraw, ImageFont
    top,bottom=_FAMILIES.get(family,_FAMILIES['collection'])
    width,height=_SIZE
    mask=Image.linear_gradient('L').resize((width,height))
    image=Image.composite(Image.new('RGB',_SIZE,bottom),Image.new('RGB',_SIZE,top),mask)
    draw=ImageDraw.Draw(image)
    margin=int(width*0.12);text_width=width-2*margin
    label=_LABELS.get(language,_LABELS['en']).get(family,_LABELS['en']['collection']).upper()
    label_font=ImageFont.truetype(str(_FONT_DIR/'Inter-SemiBold.otf'),34)
    title_font,lines=_title_layout(draw,title.strip() or '·',text_width)
    line_height=int(title_font.size*1.08)
    label_height,gap,bar_gap,bar_height=34,30,44,8
    block=label_height+gap+line_height*len(lines)+bar_gap+bar_height
    y=(height-block)//2
    x=margin
    for char in label:
        draw.text((x,y),char,font=label_font,fill=(222,227,236))
        x+=draw.textlength(char,font=label_font)+6
    y+=label_height+gap
    for line in lines:
        draw.text((margin,y),line,font=title_font,fill=(255,255,255))
        y+=line_height
    y+=bar_gap
    draw.rectangle((margin,y,margin+int(width*0.28),y+bar_height),fill=(236,238,242))
    from io import BytesIO
    out=BytesIO();image.save(out,'PNG',optimize=True)
    return out.getvalue()


def basic_poster(key,title,language='fr'):
    """Cached path of the plain poster for this collection name."""
    family=poster_family(key)
    language=language if language in _LABELS else 'en'
    title=str(title or '').strip()
    digest=hashlib.sha256('\x1f'.join((_VERSION,family,language,title)).encode()).hexdigest()[:32]
    root=_cache_root()
    path=root/(digest+'.png')
    with _LOCK:
        if path.is_file():
            try:os.utime(path)
            except OSError:pass
            return path
        root.mkdir(parents=True,exist_ok=True)
        data=render_basic_poster(title,family,language)
        temporary=path.with_suffix('.tmp')
        temporary.write_bytes(data)
        os.replace(temporary,path)
        _prune(root)
    return path
