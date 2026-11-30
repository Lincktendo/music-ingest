"""Public Qobuz catalog metadata for discovery cards."""
from functools import lru_cache
from hashlib import sha256
import os
import re
import time

import requests


@lru_cache(maxsize=128)
def _read(method, params, hour):
    # Public catalog client ID used by the Qobuz web widget. Installations
    # with their own application registration can supply it here.
    params = dict(params, app_id=os.getenv('QOBUZ_APP_ID') or '735532640')
    with requests.get('https://www.qobuz.com/api.json/0.2/' + method, params=params,
                      timeout=(3, 5), allow_redirects=False) as response:
        response.raise_for_status()
        return response.json()


def catalog_data(method, **params):
    try:
        return _read(method, tuple(params.items()), int(time.time() // 3600))
    except (requests.RequestException, ValueError):
        return {}


def catalog_quality(row):
    """Describe the advertised streaming tier separately from a download plan."""
    if row.get('streamable') is not True:
        return None
    bits = row.get('maximum_bit_depth')
    rate = row.get('maximum_sampling_rate')
    if bits in (16, 24) and isinstance(rate, (int, float)) and 44.1 <= rate <= 192:
        return f'FLAC · {bits} bits / {rate:g} kHz'
    return None


def edition_title(row):
    title = row.get('title') or row.get('name') or ''
    version = (row.get('version') or '').strip()
    if title and version and not title.casefold().endswith(('(' + version.casefold() + ')', '[' + version.casefold() + ']')):
        return f'{title} ({version})'
    return title


def card(catalog, row, kind, album=None):
    ident = str(row.get('id', ''))
    if not re.fullmatch(r'[a-zA-Z0-9]{1,40}', ident):
        return None
    album = album or row.get('album') or {}
    title = edition_title(row)
    if not title:
        return None
    artist = row.get('performer') or row.get('artist') or album.get('artist') or {}
    image = row.get('image') or album.get('image') or {}
    if not isinstance(image,dict):
        image={}
    path = 'track' if kind == 'song' else kind
    url = f'https://play.qobuz.com/{path}/{ident}'
    return {'id': 'ref:' + sha256(url.encode()).hexdigest()[:32], 'url': url,
            'source': 'qobuz', 'type': kind, 'reference': True, 'title': title,
            'artist': artist.get('name', ''), 'album': edition_title(album),
            'album_id': str(album.get('id') or ''), 'duration': row.get('duration'),
            'tracks_count': row.get('tracks_count') if kind == 'album' else None,
            'track': row.get('track_number') or row.get('track_position') or 1,
            'disc': row.get('media_number') or 1,
            'catalog_quality': catalog_quality(row) if kind != 'artist' else None,
            'cover': catalog.cover([{'url': image.get('large') or image.get('small') or ''}])}


def search(catalog, query, kind):
    group = {'songs':'tracks','albums':'albums','artists':'artists'}[kind]
    data = catalog_data('catalog/search', query=query, limit=12)
    rows = data.get(group, {}).get('items', [])
    return [item for row in rows if (item := card(catalog, row, kind[:-1]))]


def detail(catalog, kind, ident, offset=0, limit=100):
    resource = 'track' if kind=='song' else kind
    if resource not in ('track','album','artist','playlist') or not re.fullmatch(r'[a-zA-Z0-9]{1,40}', ident):
        return {}
    params={resource+'_id':ident, 'limit':limit, 'offset':offset}
    if kind=='playlist':
        params['extra']='tracks'
    data=catalog_data(resource+'/get', **params)
    if str(data.get('id'))!=ident:
        return {}
    result=card(catalog,data,kind)
    if not result:
        return {}
    tracks=data.get('tracks') or {}
    rows=tracks.get('items') or []
    result['tracks']=[item for row in rows if (item:=card(catalog,row,'song',data if kind=='album' else None))]
    result['next_offset']=offset+len(rows) if rows and offset+len(rows)<tracks.get('total',0) else None
    return result


def playback_match(store, ident, detail_row=None):
    from core import UserError
    if not re.fullmatch(r'\d{1,16}', ident):
        raise UserError('El enlace de pista de Qobuz es inválido.')
    return store.sources.qobuz_track('qb:' + ident)


def download_preview(store, kind, ident, offset=0):
    from core import UserError
    from qobuz_store import QID

    # Only the authenticated download manifest can supply a native Qobuz file.
    if kind == 'track' and QID.fullmatch('qb:' + ident):
        with store.db() as db:
            row = db.execute('SELECT metadata FROM qobuz_purchases WHERE id=?', ('qb:' + ident,)).fetchone()
        if row:
            track = store.sources.purchases.public_track(row[0])
            return {**track, 'tracks': store.sources.describe([track]), 'warnings': [], 'skipped': 0}

    data = detail(store.catalog, 'song' if kind == 'track' else kind, ident, offset=offset, limit=12)
    if not data:
        raise UserError('Qobuz no pudo cargar esta ficha. Volvé a intentar.')
    from concurrent.futures import ThreadPoolExecutor
    rows = [data] if kind == 'track' else data['tracks']
    def resolve(row):
        try:
            return store.sources.qobuz_track('qb:' + row['url'].rsplit('/', 1)[-1]), None
        except UserError as error:
            return None, str(error)
    with ThreadPoolExecutor(max_workers=2) as pool:
        resolved = list(pool.map(resolve, rows))
    tracks = store.sources.describe([track for track, error in resolved if track])
    selected_ids = {t['id'] for t in tracks}
    unavailable = [row for row, (track, error) in zip(rows, resolved) if not track or track['id'] not in selected_ids]
    warnings = list(dict.fromkeys(error for track, error in resolved if error))
    if len(unavailable) > sum(track is None for track, error in resolved):
        warnings.append('Hay pistas cuyo formato está deshabilitado en esta fuente.')
    return {**data, 'tracks': tracks, 'unavailable': unavailable, 'skipped': len(unavailable), 'warnings': warnings}
