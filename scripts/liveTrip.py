"""
Find the live times of a train trip from a carriage number, using the PTV (Transport Victoria) realtime api.
"""
import csv
import datetime
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

from scripts.timetable import getStopNames, getTripStops, timetableReady, updateTimetable

load_dotenv()

FEED_URL = 'https://api.opendata.transport.vic.gov.au/opendata/public-transport/gtfs/realtime/v1/{operator}/{feed}?format=json'
CACHE_SECONDS = 20  # the api is rate limited, so share responses between users
MELBOURNE = ZoneInfo('Australia/Melbourne')
VLINE_TYPES = ('Vlocity', 'VLocity', 'N Class')

# route codes used by PTV to the line names on the log form
LINES = {
    'ALM': 'Alamein', 'BEG': 'Belgrave', 'CBE': 'Cranbourne', 'CGB': 'Craigieburn',
    'FKN': 'Frankston', 'GWY': 'Glen Waverley', 'HBE': 'Hurstbridge', 'LIL': 'Lilydale',
    'MDD': 'Mernda', 'PKM': 'Pakenham', 'RCE': 'Flemington Racecourse', 'SHM': 'Sandringham',
    'STY': 'Stony Point', 'SUY': 'Sunbury', 'UFD': 'Upfield', 'WER': 'Werribee', 'WIL': 'Williamstown',
    'ABY': 'Albury', 'ART': 'Ararat', 'BAT': 'Ballarat', 'BDE': 'Bairnsdale', 'BGO': 'Bendigo',
    'ECH': 'Echuca', 'GEL': 'Geelong', 'MBY': 'Maryborough', 'SER': 'Seymour', 'SNH': 'Shepparton',
    'SWL': 'Swan Hill', 'TRN': 'Traralgon', 'WBL': 'Warrnambool',
}

_cache = {}
_cache_lock = threading.Lock()


class LiveTripError(Exception):
    """The message is shown to the user"""

    def __init__(self, message, status=404):
        super().__init__(message)
        self.status = status


def _fetch(feed):
    url = FEED_URL.format(operator=feed[0], feed=feed[1])
    try:
        response = requests.get(url, headers={'KeyID': os.getenv('TRANSPORT_VIC_API_KEY')}, timeout=15)
        response.raise_for_status()
        return response.json().get('entity', [])
    except (requests.RequestException, ValueError) as e:
        print(f'Error getting {feed[0]} {feed[1]}: {e}')
        return None


def _getFeeds(feeds):
    """Returns {feed: entities}, entities is None if the request failed"""
    with _cache_lock:
        now = time.time()
        needed = [feed for feed in feeds if feed not in _cache or now - _cache[feed][0] > CACHE_SECONDS]
        if needed:
            with ThreadPoolExecutor(len(needed)) as pool:
                for feed, entities in zip(needed, pool.map(_fetch, needed)):
                    _cache[feed] = (time.time(), entities)
        return {feed: _cache[feed][1] for feed in feeds}


def _digits(carriage):
    return re.sub(r'\D', '', carriage)


def _findSets(number):
    """
    Returns [(carriage, operator, all carriage numbers in the set)].
    Works without the M/T on the end, so there can be more than one, eg 1322 is a VLocity and an X'Trapolis
    """
    matches = []
    with open('datalists/trainsets.csv', 'r', newline='', encoding='utf-8') as file:
        for row in csv.reader(file):
            if len(row) < 7:
                continue
            for carriage in row[0].split('-'):
                if carriage and (carriage == number or carriage.rstrip('MT') == number):
                    operator = 'vline' if row[6] in VLINE_TYPES else 'metro'
                    # Sprinters run for both operators
                    operators = ('vline', 'metro') if row[6] == 'Sprinter' else (operator,)
                    cars = {_digits(car) for car in row[0].split('-') if _digits(car)}
                    matches += [(carriage, op, cars) for op in operators]
    return matches


def _stationKey(name):
    name = re.sub(r'\s*(railway station|station)\b.*$', '', name.strip(), flags=re.IGNORECASE)
    key = re.sub(r'[^a-z0-9]', '', name.lower())
    return 'jolimont' if key == 'jolimontmcg' else key


def _eventTime(update, *events):
    for event in events:
        value = update.get(event, {}).get('time')
        if value:
            return int(value)
    return None


def _tripStops(trip, update):
    """
    Combine the timetable and live times for a trip.
    """
    # gtfs times count from 12 hours before midday, which is only different to midnight when daylight savings changes
    date = datetime.datetime.strptime(trip['startDate'], '%Y%m%d')
    day_start = int(date.replace(hour=12, tzinfo=MELBOURNE).timestamp()) - 12 * 3600

    stops = {}
    for seq, stop_id, arrival, departure in getTripStops(trip['tripId']):
        arrival = departure if arrival is None else arrival
        departure = arrival if departure is None else departure
        if arrival is None:
            continue
        stops[seq] = {
            'id': stop_id, 'live': False, 'skipped': False,
            'arrival': day_start + arrival, 'departure': day_start + departure,
        }

    for stop in (update or {}).get('stopTimeUpdate', []):
        seq = stop.get('stopSequence')
        if seq is None:
            continue
        arrival = _eventTime(stop, 'arrival', 'departure')
        departure = _eventTime(stop, 'departure', 'arrival')
        skipped = stop.get('scheduleRelationship') == 'SKIPPED'
        if arrival:
            stops[seq] = {'id': stop.get('stopId'), 'live': True, 'skipped': skipped, 'arrival': arrival, 'departure': departure}
        elif seq in stops:
            stops[seq]['skipped'] = skipped

    stops = [stops[seq] for seq in sorted(stops)]
    names = getStopNames([stop['id'] for stop in stops])
    for stop in stops:
        stop['key'] = _stationKey(names.get(stop['id'], ''))
    return stops


def _findLeg(stops, start, end):
    """Returns the closest (start stop, end stop) pair that is in the right order"""
    boarded = None
    for stop in stops:
        if stop['skipped']:
            continue
        if stop['key'] == start:
            boarded = stop
        elif stop['key'] == end and boarded:
            return boarded, stop
    return None


def _formatStop(timestamp, live):
    local = datetime.datetime.fromtimestamp(timestamp, MELBOURNE)
    return {'time': local.strftime('%H:%M'), 'live': live}


def findLiveTrip(number, start, end):
    """
    Returns the live trip info for a train going between two stations, or raises a LiveTripError.
    """
    number = re.sub(r'\s', '', number or '').upper()
    vline_only = bool(re.fullmatch(r'[VS]\d{4}', number))
    if vline_only:
        number = number[1:]  # V/Line numbers as shown on the map, eg V1278
    start_key, end_key = _stationKey(start or ''), _stationKey(end or '')

    if not _digits(number) or not start_key or not end_key:
        raise LiveTripError('Enter a carriage number, start and end first.', 400)
    if start_key == end_key:
        raise LiveTripError('The start and end need to be different stations.', 400)

    updateTimetable()
    if not timetableReady():
        raise LiveTripError('The PTV timetable is still downloading, try again in a minute.', 503)

    sets = _findSets(number) or [(number, operator, {_digits(number)}) for operator in ('metro', 'vline')]
    if vline_only:
        sets = [match for match in sets if match[1] == 'vline']
    operators = sorted({operator for _, operator, _ in sets})
    feeds = _getFeeds([(operator, feed) for operator in operators for feed in ('vehicle-positions', 'trip-updates')])
    failed = any(entities is None for entities in feeds.values())

    running = False
    found = []
    for operator in operators:
        updates = {
            (update['trip'].get('tripId'), update['trip'].get('startDate')): update
            for entity in feeds[(operator, 'trip-updates')] or []
            if (update := entity.get('tripUpdate')) and update.get('trip')
        }
        for entity in feeds[(operator, 'vehicle-positions')] or []:
            vehicle = entity.get('vehicle', {})
            trip = vehicle.get('trip', {})
            consist = vehicle.get('vehicle', {}).get('id', '')
            if not trip.get('tripId') or not trip.get('startDate') or consist.startswith('train'):
                continue  # 'train123' means PTV doesn't know the carriages
            cars = {_digits(car) for car in consist.split('-')}

            carriage = next((c for c, op, set_cars in sets if op == operator and set_cars & cars), None)
            if not carriage:
                continue
            running = True

            update = updates.get((trip['tripId'], trip['startDate']))
            if update and update['trip'].get('scheduleRelationship') in ('CANCELED', 'CANCELLED'):
                continue
            leg = _findLeg(_tripStops(trip, update), start_key, end_key)
            if leg:
                found.append((leg, carriage, consist, trip))

    if not found:
        if failed:
            raise LiveTripError("Couldn't get live data from PTV, try again soon.", 502)
        if running:
            raise LiveTripError(f"{number} is running, but its current trip doesn't go from {start} to {end}, or PTV has no times for those stops.")
        raise LiveTripError(f'{number} is not on a trip PTV is tracking right now.')

    if len({carriage for _, carriage, _, _ in found}) > 1:
        raise LiveTripError(f'More than one train matches {number}. Add the M or T from the end of a Metro carriage number, or put a V in front of a VLocity one.', 409)

    # trains are listed on their next trip too, so use the one closest to now
    now = time.time()
    (board, alight), carriage, consist, trip = min(
        found, key=lambda match: max(match[0][0]['departure'] - now, now - match[0][1]['arrival'], 0)
    )
    route = re.search(r'vic-\d+-([A-Z]+)', trip.get('routeId', ''))
    return {
        'number': carriage,
        'consist': consist,
        'line': LINES.get(route.group(1)) if route else None,
        'date': datetime.datetime.fromtimestamp(board['departure'], MELBOURNE).strftime('%Y-%m-%d'),
        'start': _formatStop(board['departure'], board['live']),
        'end': _formatStop(alight['arrival'], alight['live']),
    }
