"""
Someone's month in trips, a small version of wrapped.
"""
import datetime
import re
from collections import Counter

from scripts.stats import LISTS, _count, _date, _distances, _longestStreak, _records
from scripts.wrapped import MONTH_NAMES, _map, _shortDate, _stations


def monthName(month):
    '''November 2026 from 2026-11'''
    year, number = month.split('-')
    return f'{MONTH_NAMES[int(number) - 1]} {year}'


def monthBefore(month):
    first = datetime.date.fromisoformat(f'{month}-01')
    return f'{first - datetime.timedelta(days=1):%Y-%m}'


def recapMonths(logs):
    '''Every month with a trip, newest first, like 2026-11'''
    return sorted({f'{date:%Y-%m}' for log in logs if (date := _date(log[3]))}, reverse=True)


def newRecap(logs, today):
    '''The month to point out on the dashboard: this one in its last 3 days, the last one for the first week. None the rest of the time.'''
    month = f'{today:%Y-%m}'
    if today.day <= 7:
        month = monthBefore(month)
    elif (today + datetime.timedelta(days=3)).month == today.month:
        return None
    return month if month in recapMonths(logs) else None


def _box(paths):
    '''The part of the map with the trips on it, at least 25 km wide so a short one isn't huge'''
    points = [float(number) for path in paths if path['colour'] for number in re.findall(r'-?[\d.]+', path['d'])]
    box = []
    for values in (points[::2], points[1::2]):
        size = max((max(values) - min(values)) * 1.15, 250)
        box.append((round((max(values) + min(values) - size) / 2), round(size)))
    (left, width), (top, height) = box
    return [left, top, width, height]


def makeRecap(allLogs, network, month, colours, today):
    '''allLogs is every log of one person. Returns None if they have no trips that month.'''
    dated = [(f'{date:%Y-%m}', log) for log in allLogs if (date := _date(log[3]))]
    logs = [log for when, log in dated if when == month]
    if not logs:
        return None
    before = [log for when, log in dated if when < month]
    last = monthBefore(month)

    counts = {name: _count(logs, values) for name, values in LISTS.items()}
    days = Counter(_date(log[3]) for log in logs)
    distances = _distances(network, logs)
    # once isn't the most of anything, and there's only one month
    records = [
        (name, value, detail, date) for name, value, detail, date in _records(logs, days, _longestStreak(days), distances, counts)
        if name != 'Biggest month' and not (name in ('Most ridden', 'Most common trip') and detail == '1 trip')
    ]

    new = {}
    stations = _stations(network, logs)
    if before:
        seen = _stations(network, before)
        new = {
            'station': [name for key, name in stations.items() if key not in seen],
            **{key: sorted(counts[key].keys() - _count(before, LISTS[key]).keys()) for key in ('line', 'number')},
        }

    lines = counts['line'].most_common(6)
    travelMap = _map(network, logs, colours)
    return {
        'trips': len(logs),
        'days': len(days),
        'km': round(sum(trip[1] for trip in distances)),
        'stations': len(stations),
        'lineCount': len(counts['line']),
        'vehicles': len(counts['number']),
        'lastTrips': sum(when == last for when, _ in dated),
        'lastName': monthName(last).split()[0],
        'lines': [{'name': name, 'trips': trips, 'size': round(trips / lines[0][1] * 100, 1), 'colour': colours.get(name)} for name, trips in lines],
        'records': records,
        'new': new if any(new.values()) else None,
        'map': travelMap and {'paths': travelMap['paths'], 'box': _box(travelMap['paths'])},
        'soFar': _shortDate(today) if month == f'{today:%Y-%m}' else None,
        'onlyTrains': all(str(log[2]).endswith('train') for log in logs),
    }
