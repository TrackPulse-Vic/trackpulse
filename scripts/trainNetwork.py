"""
The Victorian train network as sections of track between neighbouring stations,
and working out which of those sections someone has travelled on.
"""
import csv
import heapq
import io
import json
import re
from collections import Counter, defaultdict

# Metro Tunnel stations and the day it opened, so older trips aren't drawn through it
METRO_TUNNEL = {'arden', 'parkville', 'statelibrary', 'townhall', 'anzac'}
METRO_TUNNEL_OPENED = '2025-11-30'
OTHER_LINE_PENALTY = 1.3  # prefer the tracks of the line that was logged

# route codes used by PTV to the line names on the log form
LINES = {
    'ALM': 'Alamein', 'BEG': 'Belgrave', 'CBE': 'Cranbourne', 'CGB': 'Craigieburn', 'CCL': 'City Circle',
    'FKN': 'Frankston', 'GWY': 'Glen Waverley', 'HBE': 'Hurstbridge', 'LIL': 'Lilydale',
    'MDD': 'Mernda', 'PKM': 'Pakenham', 'RCE': 'Flemington Racecourse', 'SHM': 'Sandringham',
    'STY': 'Stony Point', 'SUY': 'Sunbury', 'UFD': 'Upfield', 'WER': 'Werribee', 'WIL': 'Williamstown',
    'ABY': 'Albury', 'ART': 'Ararat', 'BAT': 'Ballarat', 'BDE': 'Bairnsdale', 'BGO': 'Bendigo',
    'ECH': 'Echuca', 'GEL': 'Geelong', 'MBY': 'Maryborough', 'SER': 'Seymour', 'SNH': 'Shepparton',
    'SWL': 'Swan Hill', 'TRN': 'Traralgon', 'WBL': 'Warrnambool',
}


def stationName(name):
    name = re.sub(r'\s*(railway station|station)\b.*$', '', (name or '').strip(), flags=re.IGNORECASE)
    return 'Jolimont' if name.lower() == 'jolimont-mcg' else name


def stationKey(name):
    return re.sub(r'[^a-z0-9]', '', stationName(name).lower())


def readRows(feed, filename, *columns):
    with feed.open(filename) as file:
        reader = csv.reader(io.TextIOWrapper(file, 'utf-8-sig', newline=''))
        header = next(reader)
        indexes = [header.index(column) for column in columns]
        for row in reader:
            yield [row[i] for i in indexes]


def _shortestPath(graph, start, end, limit=float('inf'), cost=lambda edge: edge['length'], skip=None):
    """graph is {station: {neighbour: edge}}. Returns the list of edges, or None"""
    queue = [(0, start)]
    best = {start: 0}
    previous = {}
    while queue:
        distance, station = heapq.heappop(queue)
        if station == end:
            path = []
            while station != start:
                station, edge = previous[station]
                path.append(edge)
            return path[::-1]
        if distance > best[station]:
            continue
        for neighbour, edge in graph.get(station, {}).items():
            if edge is skip:
                continue
            total = distance + cost(edge)
            if total <= limit and total < best.get(neighbour, float('inf')):
                best[neighbour] = total
                previous[neighbour] = (station, edge)
                heapq.heappush(queue, (total, neighbour))
    return None


def _makeGraph(edges):
    graph = defaultdict(dict)
    for edge in edges:
        graph[edge['a']][edge['b']] = edge
        graph[edge['b']][edge['a']] = edge
    return graph


def _simplify(points, tolerance=0.00008):
    """Douglas-Peucker, the default tolerance is about 8 metres"""
    if len(points) < 3:
        return points
    keep = {0, len(points) - 1}
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        (y1, x1), (y2, x2) = points[first], points[last]
        dx, dy = x2 - x1, y2 - y1
        size = dx * dx + dy * dy
        furthest, index = 0, None
        for i in range(first + 1, last):
            y, x = points[i]
            t = max(0, min(1, ((x - x1) * dx + (y - y1) * dy) / size)) if size else 0
            distance = (x - x1 - t * dx) ** 2 + (y - y1 - t * dy) ** 2
            if distance > furthest:
                furthest, index = distance, i
        if index is not None and furthest > tolerance ** 2:
            keep.add(index)
            stack += [(first, index), (index, last)]
    return [points[i] for i in sorted(keep)]


def _cutShape(shape, first, last):
    """The part of a shape between two distances along it"""
    def at(distance):
        for (d1, lat1, lon1), (d2, lat2, lon2) in zip(shape, shape[1:]):
            if d1 <= distance <= d2:
                part = (distance - d1) / (d2 - d1) if d2 > d1 else 0
                return lat1 + (lat2 - lat1) * part, lon1 + (lon2 - lon1) * part
        return shape[-1][1:]
    middle = [(lat, lon) for distance, lat, lon in shape if first < distance < last]
    return [[round(lat, 5), round(lon, 5)] for lat, lon in _simplify([at(first), *middle, at(last)])]


def buildNetwork(feeds):
    """
    Work out the network from the gtfs timetables.
    Returns ({station key: [name, lat, lon]}, [edge])
    """
    stations = {}
    edges = {}
    shape_users = [defaultdict(list) for _ in feeds]

    for feed_index, feed in enumerate(feeds):
        stops = {}
        for stop_id, name, lat, lon in readRows(feed, 'stops.txt', 'stop_id', 'stop_name', 'stop_lat', 'stop_lon'):
            stops[stop_id] = (stationKey(name), stationName(name), float(lat), float(lon))

        trips = {}
        for trip_id, route_id, shape_id in readRows(feed, 'trips.txt', 'trip_id', 'route_id', 'shape_id'):
            route = re.search(r'vic-\d+-([A-Z]+):', route_id)  # doesn't match replacement buses, eg ALM-R
            if route and shape_id:
                trips[trip_id] = (shape_id, LINES.get(route.group(1), route.group(1)))

        seen = set()
        last_trip = last_stop = last_distance = None
        for trip_id, stop_id, distance in readRows(feed, 'stop_times.txt', 'trip_id', 'stop_id', 'shape_dist_traveled'):
            if trip_id not in trips or not distance:
                last_trip = None
                continue
            shape_id, line = trips[trip_id]
            if trip_id == last_trip and (shape_id, last_stop, stop_id) not in seen:
                seen.add((shape_id, last_stop, stop_id))
                start, end = stops[last_stop], stops[stop_id]
                first, last = float(last_distance), float(distance)
                if start[0] != end[0] and last > first:
                    for key, name, lat, lon in (start, end):
                        stations.setdefault(key, [name, lat, lon])
                    pair = tuple(sorted((start[0], end[0])))
                    edge = edges.setdefault(pair, {'a': pair[0], 'b': pair[1], 'length': float('inf'), 'lines': set()})
                    edge['lines'].add(line)
                    if last - first < edge['length']:
                        edge['length'] = last - first
                        edge['source'] = (feed_index, shape_id, first, last)
            last_trip, last_stop, last_distance = trip_id, stop_id, distance

    # express trains skip stations, so replace those edges with the ones in between
    graph = _makeGraph(edges.values())
    for edge in sorted(edges.values(), key=lambda edge: -edge['length']):
        path = _shortestPath(graph, edge['a'], edge['b'], limit=edge['length'] * 1.03 + 200, skip=edge)
        if path:
            for part in path:
                part['lines'] |= edge['lines']
            del graph[edge['a']][edge['b']], graph[edge['b']][edge['a']]
            del edges[(edge['a'], edge['b'])]

    for edge in edges.values():
        feed_index, shape_id, first, last = edge.pop('source')
        shape_users[feed_index][shape_id].append((edge, first, last))
    for feed, users in zip(feeds, shape_users):
        shapes = defaultdict(list)
        for shape_id, lat, lon, distance in readRows(feed, 'shapes.txt', 'shape_id', 'shape_pt_lat', 'shape_pt_lon', 'shape_dist_traveled'):
            if shape_id in users:
                shapes[shape_id].append((float(distance or 0), float(lat), float(lon)))
        for shape_id, parts in users.items():
            shape = sorted(shapes[shape_id], key=lambda point: point[0])
            for edge, first, last in parts:
                edge['path'] = _cutShape(shape, first, last)

    for edge in edges.values():
        edge['lines'] = sorted(edge['lines'])
        edge['length'] = round(edge['length'])
    return stations, list(edges.values())


def travelledNetwork(network, trips, replay=False):
    """
    network is the (stations, edges) from buildNetwork, trips is [(start, end, line, date)].
    Returns the trip count and most used line of each travelled edge, by its position in edges.
    stations are only the ones a trip started or ended at.
    replay adds the edges and stations of each day: {'paths': [[edge]], 'stops': [[start, end]], 'days': [[date, [path]]]}.
    """
    stations, edges = network
    graph = _makeGraph(edges)
    positions = {id(edge): i for i, edge in enumerate(edges)}
    counts = defaultdict(Counter)
    visited = set()
    unmatched = Counter()

    keys = [
        (stationKey(start), stationKey(end), line, (date or '') >= METRO_TUNNEL_OPENED, start, end)
        for start, end, line, date in trips
    ]
    grouped = Counter(keys)
    paths = {}
    for (start, end, line, tunnel_open, start_name, end_name), count in grouped.items():
        def cost(edge):
            if not tunnel_open and (edge['a'] in METRO_TUNNEL or edge['b'] in METRO_TUNNEL):
                return float('inf')
            return edge['length'] * (1 if line in edge['lines'] else OTHER_LINE_PENALTY)

        path = None
        if start in stations and end in stations and start != end:
            path = _shortestPath(graph, start, end, limit=10 ** 9, cost=cost)
        if not path:
            unmatched[f'{start_name} to {end_name}'] += count
            continue
        paths[start, end, line, tunnel_open, start_name, end_name] = [positions[id(edge)] for edge in path]
        visited |= {start, end}
        for edge in path:
            counts[positions[id(edge)]][line] += count

    travelled = {
        'edges': {i: {'trips': sum(lines.values()), 'line': lines.most_common(1)[0][0]} for i, lines in counts.items()},
        'stations': sorted(visited),
        'unmatched': [{'trip': trip, 'count': count} for trip, count in unmatched.most_common()],
    }
    if replay:
        numbers = {key: i for i, key in enumerate(paths)}
        days = defaultdict(list)
        for key, trip in zip(keys, trips):
            if key in numbers and re.fullmatch(r'\d{4}-\d\d-\d\d', trip[3] or ''):
                days[trip[3]].append(numbers[key])
        travelled['replay'] = {
            'paths': list(paths.values()),
            'stops': [key[:2] for key in paths],
            'days': sorted(days.items()),
        }
    return travelled
