"""
Everything on the stats page, worked out from someone's logs.
"""
import datetime
from collections import Counter, defaultdict

from scripts.trainNetwork import travelledNetwork

UNKNOWN = {'', 'unknown', 'none', 'n/a'}
AROUND_THE_WORLD = 40075  # km
MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
CALENDAR_LEVELS = 5
DAY_STARTS = 4  # a trip at 1 am is a late one, not an early one
LONGEST_RIDE = 16 * 60  # minutes, anything over this is the times typed in backwards


def _known(value):
    value = str(value or '').strip()
    return '' if value.lower() in UNKNOWN else value


def _date(value):
    try:
        return datetime.date.fromisoformat(str(value or ''))
    except ValueError:
        return None


def niceDate(date):
    return f'{date.day} {MONTHS[date.month - 1]} {date.year}'


def _trip(log):
    '''The two ends of a trip in alphabetical order, so both directions count as the same trip'''
    ends = sorted({_known(log[8]), _known(log[9])} - {''})
    return ' ↔ '.join(ends) if len(ends) == 2 else ''


# what the lists count: name of the list, and the values a log adds to it
LISTS = {
    'line': lambda log: [_known(log[7])],
    'station': lambda log: [_known(log[8]), _known(log[9])],
    'number': lambda log: [_known(log[5])],
    'type': lambda log: [_known(log[6])],
    'trip': lambda log: [_trip(log)],
    'operator': lambda log: [_known(log[4])],
}


def _count(logs, values):
    return Counter(value for log in logs for value in values(log) if value)


def _bars(counts):
    '''[(label, count)] with how tall each bar is, out of 100'''
    most = max((count for _, count in counts), default=0) or 1
    return [{'label': label, 'count': count, 'size': round(count / most * 100, 1)} for label, count in counts]


def _longestStreak(dates):
    '''The most days in a row, as (days, first, last)'''
    best = (0, None, None)
    first = last = None
    for date in sorted(dates):
        if last is None or date - last != datetime.timedelta(days=1):
            first = date
        last = date
        days = (last - first).days + 1
        if days > best[0]:
            best = (days, first, last)
    return best


def _distances(network, logs):
    '''The km of every Victorian train trip that can be found on the map, as [(date, km, start, end)]'''
    if not network:
        return []
    stations, edges = network
    trips = [(log[8], log[9], log[7], log[3]) for log in logs if log[2] == 'victrain']
    replay = travelledNetwork(network, trips, replay=True)['replay']
    lengths = [sum(edges[i]['length'] for i in path) / 1000 for path in replay['paths']]
    return [
        (_date(date), lengths[path], *(stations[key][0] for key in replay['stops'][path]))
        for date, paths in replay['days'] for path in paths if _date(date)
    ]


def _calendar(year, days):
    '''Every day of a year, placed by week (column) and weekday (row). The levels are the same for every year.'''
    most = max(days.values(), default=1)
    first = datetime.date(year, 1, 1)
    cells = []
    months = []
    for i in range((datetime.date(year + 1, 1, 1) - first).days):
        date = first + datetime.timedelta(days=i)
        week = (i + first.weekday()) // 7 + 1
        trips = days.get(date, 0)
        level = 0
        if trips:
            level = max(n for n in range(1, CALENDAR_LEVELS + 1) if trips >= round(most ** ((n - 1) / CALENDAR_LEVELS)))
        cells.append({'date': date.isoformat(), 'name': niceDate(date), 'week': week, 'day': date.weekday() + 1, 'trips': trips, 'level': level})
        if date.day == 1:
            months.append({'name': MONTHS[date.month - 1], 'week': week})
    return {'year': year, 'cells': cells, 'months': months}


def _around(km):
    times = km / AROUND_THE_WORLD
    return f'{times:.1f} times around the world' if times >= 1 else f'{times * 100:.0f}% of the way around the world'


def _records(logs, days, streak, distances, counts):
    '''[(name, value, detail, date or None)]'''
    records = []
    if days:
        date, trips = max(days.items(), key=lambda day: (day[1], day[0]))
        records.append(('Busiest day', f'{trips} trip{"s" if trips != 1 else ""}', niceDate(date), date.isoformat()))
        length, first, last = streak
        records.append(('Most days in a row', f'{length} day{"s" if length != 1 else ""}',
                        niceDate(first) if first == last else f'{niceDate(first)} to {niceDate(last)}', None))
        months = Counter()
        for date, trips in days.items():
            months[date.year, date.month] += trips
        (year, month), trips = max(months.items(), key=lambda item: (item[1], item[0]))
        records.append(('Biggest month', f'{MONTHS[month - 1]} {year}', f'{trips} trip{"s" if trips != 1 else ""}', None))
    if distances:
        date, km, start, end = max(distances, key=lambda trip: (trip[1], trip[0]))
        records.append(('Longest train trip', f'{km:,.0f} km', f'{start} to {end}, {niceDate(date)}', date.isoformat()))
        byDay = Counter()
        for date, km, *_ in distances:
            byDay[date] += km
        date, km = max(byDay.items(), key=lambda day: (day[1], day[0]))
        records.append(('Furthest in a day', f'{km:,.0f} km', niceDate(date), date.isoformat()))
    for name, key in (('Most ridden', 'number'), ('Most common trip', 'trip')):
        if counts[key]:
            value, trips = counts[key].most_common(1)[0]
            records.append((name, value, f'{trips} trip{"s" if trips != 1 else ""}', None))
    return records


def _minutes(value):
    '''Minutes since midnight from HH:MM, or None if it isn't a time'''
    try:
        time = datetime.datetime.strptime(str(value or '').strip()[:5], '%H:%M')
    except ValueError:
        return None
    return time.hour * 60 + time.minute


def _length(minutes):
    hours, minutes = divmod(round(minutes), 60)
    return ' '.join(([f'{hours:,} h'] if hours else []) + ([f'{minutes} min'] if minutes or not hours else []))


def _times(logs):
    '''The stats about when trips were and how long they took. Only some trips have times saved.'''
    starts = []  # (minutes since the day started, time, log)
    rides = []  # (minutes, log)
    for log in logs:
        start, end = _minutes(log[12]), _minutes(log[13])
        if start is not None:
            starts.append(((start - DAY_STARTS * 60) % 1440, f'{start // 60:02}:{start % 60:02}', log))
            if end is not None and 0 < (minutes := (end - start) % 1440) <= LONGEST_RIDE:
                rides.append((minutes, log))

    def about(log):
        ends = ' to '.join(name for name in (_known(log[8]), _known(log[9])) if name)
        date = _date(log[3])
        return ', '.join(part for part in (ends, niceDate(date) if date else '') if part), date.isoformat() if date else None

    facts = []
    if rides:
        total = sum(minutes for minutes, _ in rides)
        facts.append(('Time on board', _length(total), f'{total / 1440:.1f} days' if total >= 1440 else '', None))
        if len(rides) > 1:
            facts.append(('Average trip', _length(total / len(rides)), '', None))
        for name, pick in (('Longest ride', max), ('Shortest ride', min))[:len(rides)]:  # one trip can't be both
            minutes, log = pick(rides, key=lambda ride: ride[0])
            facts.append((name, _length(minutes), *about(log)))
    if starts:
        for name, pick in (('Earliest start', min), ('Latest start', max))[:len(starts)]:
            _, time, log = pick(starts, key=lambda start: start[0])
            facts.append((name, time, *about(log)))
    if rides:
        byDay = Counter()
        byLine = Counter()
        for minutes, log in rides:
            if date := _date(log[3]):
                byDay[date] += minutes
            if line := _known(log[7]):
                byLine[line] += minutes
        if byDay:
            date, minutes = max(byDay.items(), key=lambda day: (day[1], day[0]))
            facts.append(('Most time in a day', _length(minutes), niceDate(date), date.isoformat()))
        if byLine:
            line, minutes = byLine.most_common(1)[0]
            facts.append(('Most time on a line', line, _length(minutes), None))

    byHour = Counter(since // 60 for since, *_ in starts)
    return {
        'trips': len(starts),
        'facts': facts,
        'hours': _bars([(f'{(hour + DAY_STARTS) % 24:02}:00', byHour[hour]) for hour in range(24)]),
    }


def makeStats(allLogs, network=None, year=None):
    '''
    allLogs is every log for the chosen mode, year is a year to only show or None for all of them.
    '''
    years = sorted({date.year for log in allLogs if (date := _date(log[3]))}, reverse=True)
    if year not in years:
        year = None
    logs = [log for log in allLogs if year is None or ((date := _date(log[3])) and date.year == year)]

    allDays = Counter(date for log in allLogs if (date := _date(log[3])))
    days = Counter({date: trips for date, trips in allDays.items() if year is None or date.year == year})
    distances = [trip for trip in _distances(network, allLogs) if year is None or trip[0].year == year]
    counts = {name: _count(logs, values) for name, values in LISTS.items()}

    # things that hadn't been logged before this year
    new = {}
    if year is not None:
        before = [log for log in allLogs if (date := _date(log[3])) and date.year < year]
        if before:
            new = {name: len(counts[name].keys() - _count(before, LISTS[name]).keys()) for name in ('station', 'line', 'number')}

    byMonth = Counter()
    byYear = Counter()
    byWeekday = Counter()
    for date, trips in days.items():
        byMonth[date.month] += trips
        byYear[date.year] += trips
        byWeekday[date.weekday()] += trips

    km = sum(trip[1] for trip in distances)
    return {
        'years': years,
        'year': year,
        'trips': len(logs),
        'days': len(days),
        'km': km,
        'around': _around(km),
        'new': new,
        'totals': {name: len(count) for name, count in counts.items()},
        'records': _records(logs, days, _longestStreak(days), distances, counts),
        'times': _times(logs),
        'calendars': [_calendar(shown, allDays) for shown in ([year] if year else years)],
        'months': _bars([(month, byMonth[i]) for i, month in enumerate(MONTHS, 1)]),
        'byYear': _bars([(shown, byYear[shown]) for shown in range(years[-1], years[0] + 1)]) if years else [],
        'weekdays': _bars([(day, byWeekday[i]) for i, day in enumerate(WEEKDAYS)]),
        'lists': {name: _bars(count.most_common()) for name, count in counts.items()},
        'onlyTrains': all(str(log[2]).endswith('train') for log in logs),
    }
