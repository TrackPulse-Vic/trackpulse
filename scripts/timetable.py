"""
Local copy of the PTV (Transport Victoria) train timetable.

The live feed only has stops the train hasn't reached yet, and only has stop ids.
The timetable gives us the stop names and the times of the stops already passed.
"""
import io
import json
import os
import sqlite3
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor

import requests

from scripts.trainNetwork import buildNetwork, readRows

GTFS_URL = 'https://opendata.transport.vic.gov.au/dataset/3f4e292e-7f8a-4ffe-831f-1953be0fe448/resource/8af7737c-5c9e-4022-aa98-911aa04370a7/download/gtfs.zip'
DB_PATH = 'databases/timetable.db'
CHECK_INTERVAL = 24 * 60 * 60   # how often to check for a new timetable
SCHEMA = '2'                    # change this when _build changes, so old copies get rebuilt
RETRY_INTERVAL = 10 * 60        # wait this long after a failed download
TRAIN_FEEDS = ('1', '2')        # folders in the zip: 1 = V/Line trains, 2 = Metro trains

_lock = threading.Lock()
_last_attempt = 0


class _RemoteFile(io.RawIOBase):
    """Reads parts of a remote file, so we don't download the bus and tram timetables."""

    def __init__(self, url):
        self.session = requests.Session()
        self.url = url
        self.pos = 0
        response = self._get(0, 0)
        self.size = int(response.headers['Content-Range'].split('/')[1])
        self.version = response.headers.get('ETag') or response.headers.get('Last-Modified') or ''

    def _get(self, first, last):
        response = self.session.get(self.url, headers={'Range': f'bytes={first}-{last}'}, timeout=60, stream=True)
        response.raise_for_status()
        if response.status_code != 206:
            response.close()
            raise requests.RequestException('timetable server ignored the range request')
        return response

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=io.SEEK_SET):
        self.pos = offset + {io.SEEK_SET: 0, io.SEEK_CUR: self.pos, io.SEEK_END: self.size}[whence]
        return self.pos

    def readinto(self, buffer):
        last = min(self.pos + len(buffer), self.size) - 1
        if last < self.pos:
            return 0
        data = self._get(self.pos, last).content
        buffer[:len(data)] = data
        self.pos += len(data)
        return len(data)


def _download_feed(folder):
    remote = io.BufferedReader(_RemoteFile(GTFS_URL), 4 * 1024 * 1024)
    with zipfile.ZipFile(remote) as archive:
        return zipfile.ZipFile(io.BytesIO(archive.read(f'{folder}/google_transit.zip')))


def _seconds(value):
    # can be past 24:00:00 for trips that run after midnight
    if not value:
        return None
    hours, minutes, seconds = value.split(':')
    return int(hours) * 3600 + int(minutes) * 60 + int(seconds)


def _build(version):
    temp_path = f'{DB_PATH}.{os.getpid()}.tmp'
    if os.path.exists(temp_path):
        os.remove(temp_path)
    with ThreadPoolExecutor(len(TRAIN_FEEDS)) as pool:
        feeds = list(pool.map(_download_feed, TRAIN_FEEDS))

    conn = sqlite3.connect(temp_path)
    try:
        conn.executescript('''
            PRAGMA journal_mode=OFF;
            PRAGMA synchronous=OFF;
            CREATE TABLE meta (version TEXT);
            CREATE TABLE network (data TEXT);
            CREATE TABLE stops (id TEXT PRIMARY KEY, name TEXT) WITHOUT ROWID;
            CREATE TABLE stop_times (
                trip_id TEXT, seq INTEGER, stop_id TEXT, arrival INTEGER, departure INTEGER,
                PRIMARY KEY (trip_id, seq)
            ) WITHOUT ROWID;
        ''')
        conn.execute('INSERT INTO meta VALUES (?)', (version,))
        for feed in feeds:
            conn.executemany('INSERT OR REPLACE INTO stops VALUES (?, ?)', readRows(feed, 'stops.txt', 'stop_id', 'stop_name'))
            conn.executemany('INSERT OR REPLACE INTO stop_times VALUES (?, ?, ?, ?, ?)', (
                (trip_id, int(seq), stop_id, _seconds(arrival), _seconds(departure))
                for trip_id, seq, stop_id, arrival, departure
                in readRows(feed, 'stop_times.txt', 'trip_id', 'stop_sequence', 'stop_id', 'arrival_time', 'departure_time')
            ))
        conn.execute('INSERT INTO network VALUES (?)', (json.dumps(buildNetwork(feeds)),))
        conn.commit()
    finally:
        conn.close()

    # on Windows this fails while another request is reading the old copy
    for attempt in range(10):
        try:
            os.replace(temp_path, DB_PATH)
            return
        except PermissionError:
            time.sleep(0.5)
    os.remove(temp_path)
    raise OSError('timetable database is in use')


def _current_version():
    conn = sqlite3.connect(DB_PATH)
    try:
        return conn.execute('SELECT version FROM meta').fetchone()[0]
    finally:
        conn.close()


def _update():
    try:
        version = f'{SCHEMA}:{_RemoteFile(GTFS_URL).version}'
        if timetableReady() and _current_version() == version:
            os.utime(DB_PATH)
            return
        print('Downloading PTV train timetable...')
        _build(version)
        print('PTV train timetable updated.')
    except Exception as e:
        print(f'Error updating PTV train timetable: {e}')
    finally:
        _lock.release()


def timetableReady():
    return os.path.exists(DB_PATH)


def updateTimetable():
    """
    Update the timetable in the background if it is missing or due for a check. Returns straight away.
    """
    global _last_attempt
    if (timetableReady() and time.time() - os.path.getmtime(DB_PATH) < CHECK_INTERVAL
            and _current_version().startswith(f'{SCHEMA}:')):
        return
    if not _lock.acquire(blocking=False):
        return  # already updating
    if time.time() - _last_attempt < RETRY_INTERVAL:
        _lock.release()
        return
    _last_attempt = time.time()
    threading.Thread(target=_update, daemon=True).start()


def getStopNames(stop_ids):
    """Returns {stop id: stop name}"""
    stop_ids = list(set(stop_ids))
    conn = sqlite3.connect(DB_PATH)
    try:
        marks = ','.join('?' * len(stop_ids))
        return dict(conn.execute(f'SELECT id, name FROM stops WHERE id IN ({marks})', stop_ids))
    finally:
        conn.close()


def getTripStops(trip_id):
    """Returns [(sequence, stop id, arrival, departure)], times are seconds since the start of the service day"""
    conn = sqlite3.connect(DB_PATH)
    try:
        return conn.execute(
            'SELECT seq, stop_id, arrival, departure FROM stop_times WHERE trip_id=? ORDER BY seq', (trip_id,)
        ).fetchall()
    finally:
        conn.close()


def getNetwork():
    """Returns the (stations, edges) from buildNetwork, or None if it hasn't been downloaded yet"""
    if not timetableReady() or not _current_version().startswith(f'{SCHEMA}:'):
        return None
    conn = sqlite3.connect(DB_PATH)
    try:
        return json.loads(conn.execute('SELECT data FROM network').fetchone()[0])
    finally:
        conn.close()
