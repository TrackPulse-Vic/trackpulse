"""
Someone's year in trips, for the wrapped page.
"""
import datetime
import math

from scripts.stats import MONTHS, _count, _date, _distances, _known, LISTS, makeStats
from scripts.trainNetwork import LINES, stationKey, travelledNetwork

MONTH_NAMES = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December']
DAY_NAMES = {'Mon': 'Monday', 'Tue': 'Tuesday', 'Wed': 'Wednesday', 'Thu': 'Thursday', 'Fri': 'Friday', 'Sat': 'Saturday', 'Sun': 'Sunday'}
MELBOURNE = (-38.42, 144.5, -37.5, 145.62)  # south, west, north, east
MAX_TIES = 6


def _shortDate(date):
    return f'{date.day} {MONTHS[date.month - 1]}'


def _top(count):
    '''Everything in first place, as (names, trips)'''
    most = max(count.values(), default=0)
    return sorted(name for name, trips in count.items() if trips == most), most


def _stations(network, logs):
    '''{station: name} in the order they were visited. Typos are left out, which are stations that aren't on the line's map.'''
    known = network[0] if network else {}
    found = {}
    for log in sorted(logs, key=lambda log: log[3]):
        for name in LISTS['station'](log):
            key = stationKey(name)
            if not key:
                continue
            if log[2] != 'victrain':
                found.setdefault((log[2], key), name)
            elif key in known:
                found.setdefault((log[2], key), known[key][0])
            elif not known or log[7] not in LINES.values():  # heritage railways aren't on the map
                found.setdefault((log[2], key), name)
    return found


def _map(network, logs, colours):
    '''The network as svg paths, 1 unit is about 100 m. None if none of the trips are on it.'''
    if not network:
        return None
    trips = [(log[8], log[9], log[7], log[3]) for log in logs if log[2] == 'victrain']
    travelled = travelledNetwork(network, trips)['edges']
    if not travelled:
        return None

    squash = math.cos(math.radians(37.8))  # a degree across is shorter than a degree up
    def place(lat, lon):
        return (lon - 144) * squash * 1113, (-37 - lat) * 1113

    def box(points, space):
        xs, ys = zip(*points)
        left, top = min(xs) - space, min(ys) - space
        return [round(n) for n in (left, top, max(xs) + space - left, max(ys) + space - top)]

    paths = []
    ridden = []
    for i, edge in enumerate(network[1]):
        points = [place(*point) for point in edge['path']]
        colour = colours.get(travelled[i]['line'], '#555555') if i in travelled else None
        if colour:
            ridden += points
        paths.append({'d': 'M' + 'L'.join(f'{x:.1f} {y:.1f}' for x, y in points), 'colour': colour})
    paths.sort(key=lambda path: path['colour'] is not None)  # ridden ones on top

    south, west, north, east = MELBOURNE
    corners = [place(north, west), place(south, east)]
    inside = [all(corners[0][n] <= point[n] <= corners[1][n] for n in (0, 1)) for point in ridden]
    return {
        'paths': paths,
        'melbourne': box(corners, 0) if any(inside) else None,
        'state': box(ridden, 60) if not all(inside) else None,
    }


def makeWrapped(allLogs, network, year, colours, today=None):
    '''allLogs is every log of one person. Returns None if they have no trips that year.'''
    today = today or datetime.date.today()
    logs = [log for log in allLogs if (date := _date(log[3])) and date.year == year]
    if not logs:
        return None
    stats = makeStats(allLogs, network, year)
    counts = {name: _count(logs, values) for name, values in LISTS.items()}
    records = {name: (value, detail) for name, value, detail, _ in stats['records']}
    before = [log for log in allLogs if (date := _date(log[3])) and date.year < year]

    longest = None
    distances = _distances(network, logs)
    if distances:
        date, km, start, end = max(distances, key=lambda trip: (trip[1], trip[0]))
        longest = {'km': km, 'start': start, 'end': end, 'date': _shortDate(date)}

    numbers, times = _top(counts['number'])
    trains = []
    for number in numbers[:MAX_TIES] if times > 1 else []:
        log = next(log for log in logs if _known(log[5]) == number)
        trains.append({'number': number, 'type': _known(log[6]), 'mode': log[2]})

    months, monthTrips = _top({month['label']: month['count'] for month in stats['months']})
    weekdays, _ = _top({day['label']: day['count'] for day in stats['weekdays']})

    stations = _stations(network, logs)
    seen = _stations(network, before)
    newStations = [name for key, name in stations.items() if key not in seen] if before else []

    lines = counts['line'].most_common(6)
    return {
        'year': year,
        'soFar': _shortDate(today) if year == today.year else None,
        'trips': len(logs),
        'lastYear': sum(_date(log[3]).year == year - 1 for log in before),
        'days': stats['days'],
        'km': round(stats['km']),
        'longest': longest,
        'furthestDay': records.get('Furthest in a day'),
        'map': _map(network, logs, colours),
        'lines': [{'name': name, 'trips': trips, 'size': round(trips / lines[0][1] * 100, 1), 'colour': colours.get(name, '#555555')} for name, trips in lines],
        'lineCount': len(counts['line']),
        'types': counts['type'].most_common(4),
        'vehicles': len(counts['number']),
        'newVehicles': stats['new'].get('number'),
        'trains': trains,
        'trainTies': len(numbers),
        'trainTrips': times,
        'months': stats['months'],
        'topMonth': MONTH_NAMES[MONTHS.index(months[0])] if len(months) == 1 else None,
        'monthTrips': monthTrips,
        'topWeekday': DAY_NAMES[weekdays[0]] if len(weekdays) == 1 else None,
        'busiest': records.get('Busiest day'),
        'streak': records.get('Most days in a row'),
        'commonTrip': counts['trip'].most_common(1)[0] if counts['trip'] else None,
        'stations': len(stations),
        'newStations': newStations,
        'onlyTrains': stats['onlyTrains'],
        'onlyVictoria': all(log[2] == 'victrain' for log in logs),
        'years': stats['years'],
    }
