import re
import time

import requests

CACHE_SECONDS = 60 * 60
_cache = {}


def getPhotos(kind, number):
    '''
    Tram and bus photos from Victorian Rail Photos. Browsers can only ask it for trains directly.
    Returns None if the site couldn't be reached.
    '''
    if kind not in ('tram', 'bus') or not re.fullmatch(r'[A-Za-z0-9]{1,12}', number or ''):
        return []
    number = number.upper()
    saved = _cache.get((kind, number))
    if saved and time.time() - saved[0] < CACHE_SECONDS:
        return saved[1]

    try:
        response = requests.get(f'https://victorianrailphotos.com/api/photos/{kind}/{number}', timeout=5)
        if response.status_code == 404:
            photos = []  # it sends 404 when there are none
        else:
            response.raise_for_status()
            photos = [
                {key: photo.get(key) for key in ('id', 'type', 'featured', 'photographer')}
                for photo in response.json().get('photos', [])
            ]
    except (requests.RequestException, ValueError, AttributeError) as error:
        print(f'Could not get {kind} photos: {error}')
        return None

    if len(_cache) > 2000:
        _cache.clear()
    _cache[(kind, number)] = (time.time(), photos)
    return photos
