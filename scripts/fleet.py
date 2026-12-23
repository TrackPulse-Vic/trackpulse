'''Works out which Victorian trains and trams someone has ridden, from the lists in datalists and their logs.'''
import csv
from collections import Counter, defaultdict

from scripts.trainset import TRAINSETS, readTrams

# the regular passenger trains, these make up the total
MAIN_TYPES = ["X'Trapolis 100", "X'Trapolis 2.0", 'HCMT', 'Siemens Nexas', 'EDI Comeng', 'Alstom Comeng', 'VLocity', 'Sprinter', 'N Class']
TRAM_TYPES = ['W-Class', 'Z-Class', 'A-Class', 'B-Class', 'C-Class', 'C2-Class', 'D-Class', 'E-Class', 'G-Class']
# trains nobody can ride
WORK_TYPES = {'Infrastructure evaluation vehicle', 'Overhead inspection carriage', 'Track evaluation vehicle'}
RUNNING = {'in service', 'operational'}


def _carriages(number):
    # A2 986 and A2986 are the same loco, and some sets in the list end in a dash
    return tuple(part for part in (number or '').upper().replace(' ', '').split('-') if part)


def _typeName(name):
    name = (name or '').strip()
    return 'VLocity' if name.lower() == 'vlocity' else name


def _isRunning(status):
    return status.lower().replace('-', ' ') in RUNNING


def readFleet(path=TRAINSETS):
    '''Every set as {type: {carriages: {'number', 'status', 'running'}}}.'''
    fleet = defaultdict(dict)
    with open(path, newline='', encoding='utf-8-sig') as file:
        for row in csv.reader(file):
            if len(row) < 7 or row[0] == 'Set':
                continue
            carriages, trainType, status = _carriages(row[0]), _typeName(row[6]), row[3].strip()
            if not carriages or not trainType or trainType in WORK_TYPES:
                continue
            running = _isRunning(status)
            # a few sets are listed twice
            if carriages not in fleet[trainType] or running:
                fleet[trainType][carriages] = {'number': row[0].strip().strip('-'), 'status': status, 'running': running}
    return fleet


def readTramFleet():
    '''The same as readFleet, for trams'''
    fleet = defaultdict(dict)
    for number, tramType, status in readTrams():
        fleet[tramType][(number,)] = {'number': number, 'status': status, 'running': _isRunning(status)}
    return fleet


def _findSets(sets, carriages):
    if carriages in sets:
        return [carriages]
    # only some carriages were logged, or the train has swapped carriages since
    logged = set(carriages)
    return [
        candidate for candidate in sets
        if logged <= set(candidate) or len(logged & set(candidate)) * 2 > len(candidate)
    ]


def fleetChecklist(fleet, trains, mainTypes=MAIN_TYPES, uniqueNumbers=False):
    '''
    fleet is from readFleet, trains is the (number, type) of each logged trip.
    mainTypes make up the total. uniqueNumbers is for when no two types share a number.
    '''
    trips = defaultdict(Counter)
    unmatched = Counter()
    for (number, trainType), count in Counter(trains).items():
        trainType = _typeName(trainType)
        carriages = _carriages(number)
        if not carriages or carriages == ('UNKNOWN',):
            continue
        found = _findSets(fleet.get(trainType, {}), carriages)
        if not found and (len(carriages) > 1 or uniqueNumbers):
            # logged as the wrong type, a full set number or a unique one is still clear enough
            trainType = next((name for name, sets in fleet.items() if carriages in sets), trainType)
            found = [carriages] if carriages in fleet.get(trainType, {}) else []
        for match in found:
            trips[trainType][match] += count
        if not found:
            unmatched[f'{trainType} {number}'.strip()] += count

    groups = {'main': [], 'other': []}
    for trainType, sets in fleet.items():
        running, extra = [], []
        for carriages, train in sorted(sets.items()):
            count = trips[trainType][carriages]
            item = {
                'number': train['number'],
                # HCMT numbers are 7 carriages long
                'label': train['number'] if len(carriages) <= 3 else carriages[0],
                'vehicle': train['number'].split('-')[0],
                'status': train['status'],
                'trips': count,
            }
            if train['running']:
                running.append(item)
            elif count:
                extra.append(item)
        if running or extra:
            groups['main' if trainType in mainTypes else 'other'].append({
                'type': trainType,
                'trains': running,
                'extra': extra,
                'ridden': sum(1 for item in running if item['trips']),
            })

    groups['main'].sort(key=lambda group: mainTypes.index(group['type']))
    groups['other'].sort(key=lambda group: group['type'])
    return {
        **groups,
        'ridden': sum(group['ridden'] for group in groups['main']),
        'total': sum(len(group['trains']) for group in groups['main']),
        'unmatched': unmatched.most_common(),
    }
