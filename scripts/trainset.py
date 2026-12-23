import csv
import io
import os

import requests

TRAINSETS = 'datalists/trainsets.csv'
TRAMSETS = 'datalists/tramsets.csv'


def tramType(name):
    '''B2-Class, B2 and B2 Class are all B-Class. C2 is the only one that's kept separate.'''
    name = (name or '').strip().upper()
    return 'C2-Class' if name.startswith('C2') else f'{name[:1]}-Class'


def parseTrams(text):
    '''
    Every (number, type, status) in the tram list. The number is either on its own with the type
    in the next column, or has the type in front of it like B2.2003.
    '''
    trams = []
    for row in csv.reader(io.StringIO(text.lstrip('\ufeff'))):
        if len(row) < 6:
            continue
        first, status = row[0].strip(), row[5].strip()
        if first.isdigit() and row[1].strip():
            trams.append((first, tramType(row[1]), status))
        elif first.count('.') == 1:
            trams.append((first.split('.')[1], tramType(first), row[4].strip()))
    return trams


def readTrams(path=TRAMSETS):
    with open(path, newline='', encoding='utf-8-sig') as file:
        return parseTrams(file.read())


def parseTrains(text):
    return [row for row in csv.reader(io.StringIO(text.lstrip('\ufeff'))) if len(row) >= 7 and row[0] and row[6]]


def updateList(path, url, parse):
    '''Download a list, keeping the old one if the new one is blank or missing most of the vehicles'''
    try:
        response = requests.get(url, timeout=20)
        response.raise_for_status()
        new = len(parse(response.content.decode('utf-8-sig')))
        try:
            with open(path, newline='', encoding='utf-8-sig') as file:
                old = len(parse(file.read()))
        except FileNotFoundError:
            old = 0
        if new < max(10, old / 2):
            print(f'Kept the old {path}, the new one only has {new} vehicles instead of {old}')
            return False
        with open(path + '.new', 'wb') as file:
            file.write(response.content)
        os.replace(path + '.new', path)
        print(f'Updated {path}')
        return True
    except (requests.RequestException, OSError, ValueError, csv.Error) as e:
        print(f'Error updating {path}: {e}')
        return False


def updateLists():
    updateList(TRAINSETS, 'https://victorianrailphotos.com/api/trainsets.csv', parseTrains)
    updateList(TRAMSETS, 'https://victorianrailphotos.com/api/tramsets.csv', parseTrams)


def setNumber(input_str):
    '''
    Determine the set number and type from the inputted carriage/loco number.
    '''
    all_sets = []
    with open('datalists/trainsets.csv', mode='r', newline='') as file:
        reader = csv.reader(file)
        for row in reader:
            all_sets.append(row)
    
    for set_str in all_sets:
        temp = set_str[0].split('-')
        if input_str in temp:
            vehicle_type = set_str[6]
            if vehicle_type == 'Vlocity':
                vehicle_type = 'VLocity'
            return set_str[0], vehicle_type
    return None, None

def findSets(input_str):
    '''
    Return every (set number, type) whose carriages/locos include the inputted number.
    Some numbers are shared (e.g. a Comeng and a heritage Tait), so there can be more than one.
    '''
    input_str = (input_str or '').strip()
    if not input_str:
        return []
    matches = []
    with open('datalists/trainsets.csv', mode='r', newline='') as file:
        for row in csv.reader(file):
            if len(row) < 7 or not row[0]:
                continue
            if input_str in [part for part in row[0].split('-') if part]:
                vehicle_type = 'VLocity' if row[6] == 'Vlocity' else row[6]
                if (row[0], vehicle_type) not in matches:
                    matches.append((row[0], vehicle_type))
    return matches


def findTramSets(input_str):
    '''
    Return every (tram number, type) matching the inputted tram number.
    '''
    input_str = (input_str or '').strip()
    return list(dict.fromkeys((number, name) for number, name, _ in readTrams() if number == input_str))


def sydneyTrainType(setNumber):
    """
    Basic way to find a nsw type, i should probably make it use apetures csv at some point
    """
    if setNumber.startswith('AM'):
        trainType = 'Alstom Metropolis'
    elif setNumber.startswith('A'):
        trainType = 'Waratah A set'
    elif setNumber.startswith('B'):
        trainType = 'Waratah B set'
    elif setNumber.startswith('H'):
        trainType = 'OSCar'
    elif setNumber.startswith('J'):
        trainType = 'Hunter'
    elif setNumber.startswith('K'):
        trainType = 'K Set'
    elif setNumber.startswith('M'):
        trainType = 'Millenium'
    elif setNumber.startswith('N'):
        trainType = 'Endeavour'
    elif setNumber.startswith('T'):
        trainType = 'Tangara'
    elif setNumber.startswith('V'):
        trainType = 'V Set'
    elif setNumber.startswith('XP'):
        trainType = 'XPT'    
    elif setNumber.startswith('P'):
        trainType = 'Xplorer'
    elif int(setNumber) >= 4801 and int(setNumber) <= 4863 or int(setNumber) >= 4865 and int(setNumber) <= 48165 or int(setNumber) >= 48208 and int(setNumber) <= 48209 or int(setNumber)== 48216:
        trainType = '48 Class'
    
    else:
        trainType = 'Unknown'
        
    return trainType

def trainInfo(number):
    """
    Get the train info from the number, returns a dict with the info
    """
    setN, trainType = setNumber(number)
    if setN is None:
        return None
    else:
        with open('datalists/trainsets.csv', mode='r', newline='') as file:
            reader = csv.reader(file)
            for row in reader:
                if row[0] == setN:
                    return {
                        'setNumber': setN,
                        'trainType': trainType,
                        'livery': row[1],
                        'inService': row[2],
                        'status': row[3],
                        'notes': row[4],
                        'name': row[5],
                        'interior': row[7],
                        'gauge': row[8],
                        'operator': row[9]
                    }