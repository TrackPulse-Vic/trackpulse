"""
Ranks people by something from their logs. Counts everything the same way as the stats page.
"""
import datetime
import os
from functools import lru_cache

from scripts.reader import getLogs
from scripts.stats import LISTS, _count, _date, _distances
from scripts.timetable import DB_PATH, getNetwork

BOARDS = {
    'trips': 'Trips',
    'km': 'Distance',
    'days': 'Days out',
    'station': 'Stations',
    'line': 'Lines',
    'number': 'Vehicles',
}
TIMES = {'month': 'This month', 'year': 'This year', 'all': 'All time'}


@lru_cache(maxsize=1)
def _network(changed):
    return getNetwork()


@lru_cache(maxsize=500)
def _km(changed, trips):
    return sum(trip[1] for trip in _distances(_network(changed), trips))


def _score(logs, board, changed):
    if board == 'trips':
        return len(logs)
    if board == 'days':
        return len({date for log in logs if (date := _date(log[3]))})
    if board == 'km':
        # only what the distance depends on, so it isn't worked out again for nothing
        trips = tuple((None, None, log[2], log[3], None, None, None, log[7], log[8], log[9]) for log in logs if log[2] == 'victrain')
        return round(_km(changed, trips))
    return len(_count(logs, LISTS[board]))


def makeLeaderboard(people, board, time, today=None):
    '''[{'user', 'score', 'place'}], people with the same score get the same place'''
    today = today or datetime.date.today()
    start = {'month': f'{today:%Y-%m}-', 'year': f'{today:%Y}-'}.get(time, '')
    changed = os.path.getmtime(DB_PATH) if os.path.exists(DB_PATH) else 0  # the distances depend on the map of the network
    rows = []
    for user in people:
        logs = [log for log in getLogs(user=user['sub']) if str(log[3] or '').startswith(start)]
        rows.append({'user': user, 'score': _score(logs, board, changed)})
    rows.sort(key=lambda row: (-row['score'], (row['user']['username'] or '').lower()))
    for i, row in enumerate(rows):
        same = i and row['score'] == rows[i - 1]['score']
        row['place'] = rows[i - 1]['place'] if same else i + 1
    return rows
