"""
First times and on this day, worked out from someone's logs.
"""
from scripts.fleet import _carriages, _typeName
from scripts.stats import _date, _known


def _same(a, b):
    return a.lower() == b.lower()


def _sameVehicle(a, b):
    '''Only some carriages might have been logged, or the train has swapped carriages since'''
    a, b = set(_carriages(a)), set(_carriages(b))
    return bool(a and b) and (a <= b or b <= a or len(a & b) * 2 > min(len(a), len(b)))


def _lineName(mode, line):
    if mode == 'victrain' and not line.endswith('Railway'):
        return f'the {line}' if line.lower().endswith(' line') else f'the {line} line'
    if mode.endswith(('tram', 'bus')):
        return f'route {line}'
    return line


def firstTimes(log, logs, modeName):
    '''
    What was new about a trip, as short sentences. Only looks at the trips logged before it on the same mode.
    '''
    mode = log[2] or ''
    before = [other for other in logs if other[2] == log[2] and other[0] < log[0]]
    if not before:
        return [f'First trip on {modeName}']

    firsts = []
    line, number, vehicle = _known(log[7]), _known(log[5]), _typeName(_known(log[6]))
    if line and not any(_same(line, _known(other[7])) for other in before):
        firsts.append(f'First time on {_lineName(mode, line)}')
    stations = {_known(other[i]).lower() for other in before for i in (8, 9)}
    for station in dict.fromkeys((_known(log[8]), _known(log[9]))):
        if station and station.lower() not in stations:
            firsts.append(f'First time at {station}')
    if vehicle and not any(_same(vehicle, _typeName(_known(other[6]))) for other in before):
        firsts.append(f'First {vehicle}')
    if number and not any(_sameVehicle(number, _known(other[5])) for other in before):
        firsts.append(f'First time on {number}')
    return firsts


def onThisDay(logs, today):
    '''[(year, trips)] for the same day in other years, newest first'''
    years = {}
    for log in sorted(logs, key=lambda log: log[0]):
        date = _date(log[3])
        if date and date.year < today.year and (date.month, date.day) == (today.month, today.day):
            years.setdefault(date.year, []).append(log)
    return sorted(years.items(), reverse=True)
