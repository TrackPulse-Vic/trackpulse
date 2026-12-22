import datetime
import os
import re
from collections import Counter
from functools import lru_cache
from urllib.parse import quote_plus, urlencode
import dotenv
from flask import Flask, jsonify, redirect, render_template, request, url_for
from authlib.integrations.flask_client import OAuth
from dotenv import find_dotenv, load_dotenv
from flask import Flask, redirect, render_template, session, url_for
from flask_limiter import Limiter
import tempfile

import requests

from scripts.apiKeyManager import checkKey
from scripts.converter import convertLogs
from scripts.liveTrip import LiveTripError, findLiveTrip
from scripts.log import getOperator, logTrip
from scripts.map.main import getVehiclePositions
from scripts.reader import countLogs, deleteLog, getLogs, updateLog
from scripts.timetable import updateTimetable
from scripts.trainset import setNumber, setNumberTram, trainInfo
from scripts.userDBmanager import addUser
from scripts.vrpApi import getTrainImage


dotenv.load_dotenv()

app = Flask(__name__)
app.secret_key =os.getenv('APP_SECRET_KEY')
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 86400

# Flask-Limiter instance
limiter = Limiter(app)

# auth0 oauth
oauth = OAuth(app)

oauth.register(
    "auth0",
    client_id=os.getenv("AUTH0_CLIENT_ID"),
    client_secret=os.getenv("AUTH0_CLIENT_SECRET"),
    client_kwargs={
        "scope": "openid profile email",
    },
    server_metadata_url=f'https://{os.getenv("AUTH0_DOMAIN")}/.well-known/openid-configuration'
)

global lineColors 
lineColors = {
        'victrain': {
            'Lilydale': '#00518b',
            'Belgrave': '#00518b',
            'Alamein': '#00518b',
            'Glen Waverley': '#00518b',
            'Pakenham': '#00a8e4',
            'Cranbourne': '#00a8e4',
            'Frankston': '#009646',
            'Stony Point': '#009646',
            'Sandringham': '#f07fb3',
            'Werribee': '#009646',
            'Williamstown': '#009646',
            'Sunbury': '#00a8e4',
            'Upfield': '#fcb919',
            'Craigieburn': '#fcb919',
            'Hurstbridge': '#d0222f',
            'Mernda': '#d0222f',
            'Flemington Racecourse': '#929598',
            'Albury': '#7d4099',
            'Bairnsdale': '#7d4099',
            'Traralgon': '#7d4099',
            'Warrnambool': '#7d4099',
            'Geelong': '#7d4099',
            "Ararat": '#7d4099',
            "Ballarat": '#7d4099',
            'Maryborough': '#7d4099',
            'Swan Hill': '#7d4099',
            'Bendigo': '#7d4099',
            'Echuca': '#7d4099',
            'Seymour': '#7d4099',
            'Shepparton': '#7d4099',
        }
    }

global MODES
MODES = ['All', 'victrain', 'victram', 'vicbus', 'nswtrain', 'nswbus', 'nswferry', 'nswlightrail', 'satrain', 'satram', 'watrain', 'wabus', 'actlightrail', 'actbus']

TRANSPORT_VIC_STOPS_URL = 'https://opendata.transport.vic.gov.au/dataset/6d36dfd9-8693-4552-8a03-05eb29a391fd/resource/dc5a9bdc-b79e-4806-8288-2a983db30930/download/public_transport_stops.geojson'

MODE_STOP_GROUPS = {
    'victram': {'METRO TRAM'},
    'vicbus': {'METRO BUS', 'REGIONAL BUS', 'SKYBUS'},
}

MODE_DISPLAY_NAMES = {
    'All': 'All',
    'victrain': 'Victorian Trains',
    'victram': 'Victorian Trams',
    'vicbus': 'Victorian Buses',
    'nswtrain': 'New South Wales Trains',
    'nswbus': 'New South Wales Buses',
    'nswferry': 'New South Wales Ferries',
    'nswlightrail': 'New South Wales Light Rail',
    'satrain': 'South Australian Trains',
    'satram': 'South Australian Trams',
    'sabus': 'South Australian Buses',
    'watrain': 'Western Australian Trains',
    'wabus': 'Western Australian Buses',
    'actlightrail': 'ACT Light Rail',
    'actbus': 'ACT Buses',
}

TRAIN_INFO_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'datalists')
os.makedirs(TRAIN_INFO_ROOT, exist_ok=True)


def display_mode_name(mode):
    if not mode:
        return 'Unknown'
    return MODE_DISPLAY_NAMES.get(mode, mode.replace('_', ' ').title())


def clean_time(value):
    '''
    Returns the time as HH:MM, or an empty string if it is blank. Raises ValueError if it isn't a time.
    '''
    value = (value or '').strip()
    if not value:
        return ''
    return datetime.datetime.strptime(value[:5], '%H:%M').strftime('%H:%M')


def normalize_stop_name(stop_name):
    if not stop_name:
        return None

    cleaned_name = str(stop_name).strip()
    cleaned_name = re.sub(r'\s*(?:Railway Station|Station)\s*$', '', cleaned_name, flags=re.IGNORECASE)
    cleaned_name = re.sub(r'\s+', ' ', cleaned_name).strip()
    return cleaned_name or None


def load_geojson_stops():
    try:
        response = requests.get(TRANSPORT_VIC_STOPS_URL, timeout=30)
        response.raise_for_status()
        geojson = response.json()
    except requests.RequestException as exc:
        print(f'Error downloading transport stops geojson: {exc}')
        return {}

    stops_by_mode = {}
    for feature in geojson.get('features', []):
        properties = feature.get('properties', {})
        stop_name = normalize_stop_name(properties.get('STOP_NAME'))
        geo_mode = properties.get('MODE')
        if not stop_name or not geo_mode:
            continue

        stops_by_mode.setdefault(geo_mode, set()).add(stop_name.strip())

    return {mode: sorted(stop_names) for mode, stop_names in stops_by_mode.items()}


# Remote stop data is optional. Keep startup and the log form independent of a
# third-party request; the checked-in station lists are the fast fallback.
GEOJSON_STOPS_BY_MODE = {}


def load_station_names_from_file(mode):
    try:
        with open(f'datalists/stations/{mode}.txt', 'r', encoding='utf-8') as file:
            return sorted({normalized_name for line in file if (normalized_name := normalize_stop_name(line))})
    except FileNotFoundError:
        return []


@lru_cache(maxsize=32)
def get_stop_names_for_mode(mode):
    if not mode:
        return []

    geo_modes = MODE_STOP_GROUPS.get(mode, set())
    stop_names = []
    for geo_mode in geo_modes:
        stop_names.extend(GEOJSON_STOPS_BY_MODE.get(geo_mode, []))

    if stop_names:
        return sorted(set(stop_names))

    return load_station_names_from_file(mode)


@app.after_request
def add_cache_headers(response):
    if request.path.startswith('/static/'):
        response.headers.setdefault('Cache-Control', 'public, max-age=86400')
    elif request.path == '/api/stops':
        response.headers.setdefault('Cache-Control', 'public, max-age=86400')
    return response


def build_dashboard_data(logs):
    mode_counts = Counter()
    operator_counts = Counter()
    type_counts = Counter()
    route_counts = Counter()
    start_counts = Counter()
    end_counts = Counter()
    month_counts = Counter()
    weekday_counts = Counter()

    for log in logs:
        mode_counts[display_mode_name(log[2])] += 1
        operator_counts[log[4] or 'Unknown'] += 1
        type_counts[log[6] or 'Unknown'] += 1
        route_counts[log[7] or 'Unassigned'] += 1
        start_counts[log[8] or 'Unknown'] += 1
        end_counts[log[9] or 'Unknown'] += 1

        try:
            parsed_date = datetime.datetime.strptime(str(log[3])[:10], '%Y-%m-%d')
        except (TypeError, ValueError):
            parsed_date = None

        if parsed_date:
            month_counts[parsed_date.strftime('%Y-%m')] += 1
            weekday_counts[parsed_date.strftime('%a')] += 1

    weekday_order = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
    month_labels = sorted(month_counts.keys())
    month_chart_labels = [datetime.datetime.strptime(month, '%Y-%m').strftime('%b %Y') for month in month_labels]
    month_chart_values = [month_counts[month] for month in month_labels]

    recent_logs = []
    for log in logs[:8]:
        recent_logs.append({
            'id': log[0],
            'mode': log[2],
            'mode_display': display_mode_name(log[2]),
            'date': log[3],
            'operator': log[4],
            'number': log[5],
            'type': log[6],
            'route': log[7],
            'start': log[8],
            'end': log[9],
            'notes': log[10],
        })

    def top_entries(counter, limit=6):
        items = counter.most_common(limit)
        return {
            'labels': [item[0] for item in items],
            'values': [item[1] for item in items],
        }

    summary = {
        'total_logs': len(logs),
        'mode_count': len(mode_counts),
        'operator_count': len(operator_counts),
        'route_count': len(route_counts),
        'top_mode': mode_counts.most_common(1)[0][0] if mode_counts else 'None yet',
        'top_route': route_counts.most_common(1)[0][0] if route_counts else 'None yet',
        'latest_trip': logs[0][3] if logs else 'No logs yet',
    }

    return {
        'summary': summary,
        'monthly': {
            'labels': month_chart_labels,
            'values': month_chart_values,
        },
        'weekday': {
            'labels': weekday_order,
            'values': [weekday_counts.get(day, 0) for day in weekday_order],
        },
        'modes': top_entries(mode_counts, limit=8),
        'operators': top_entries(operator_counts, limit=8),
        'types': top_entries(type_counts, limit=8),
        'routes': top_entries(route_counts, limit=8),
        'starts': top_entries(start_counts, limit=8),
        'ends': top_entries(end_counts, limit=8),
        'recent_logs': recent_logs,
    }


@app.context_processor
def inject_mode_helpers():
    return {
        'display_mode_name': display_mode_name,
    }

# loging and callback
@app.route("/login")
def login():
    return oauth.auth0.authorize_redirect(
        redirect_uri=url_for("callback", _external=True)
    )
    
@app.route("/callback", methods=["GET", "POST"])
def callback():
    token = oauth.auth0.authorize_access_token()
    session["user"] = token
    addUser(session["user"]['userinfo']['sub'], session["user"]['userinfo']['name'], session["user"]['userinfo']['email']) # add user to database if not exists
    return redirect("/dashboard")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(
        "https://" + os.getenv("AUTH0_DOMAIN")
        + "/v2/logout?"
        + urlencode(
            {
                "returnTo": url_for("mainPage", _external=True),
                "client_id": os.getenv("AUTH0_CLIENT_ID"),
            },
            quote_via=quote_plus,
        )
    )

@app.route("/")
def mainPage():
    logCount = countLogs()
    
    if request.args.get('src') == 'nav':
        return render_template('landing.html', logCount=logCount, is_authenticated=session.get("user") is not None)
    if session.get("user"):
        return redirect('/dashboard')
    else:   
        return render_template('landing.html', logCount=logCount, is_authenticated=False)
@app.route('/tpv')
def tpvPage():
    return render_template('discordbot.html')

@app.route('/dashboard')
def dashboardPage():
    if not session.get("user"):
        return redirect('/login')
    logs = getLogs(user=session.get('user')['userinfo']['sub'])
    dashboard_data = build_dashboard_data(logs)
    return render_template('dashboard.html', session=session.get("user"), dashboard=dashboard_data)

@app.route('/stats')
def statsPage():
    if not session.get("user"):
        return redirect('/login')
    
    if not request.args.get('stat'):
        return render_template('statsselector.html', modes=MODES, selectedMode=request.args.get('mode', None))
        
    mode = request.args.get('mode', None)
    stat = request.args.get('stat', None)
    display = request.args.get('display', None)
    truncate = request.args.get('truncate', None)
    
    if mode == 'All':
        mode = None
        
    logs = getLogs(user=session.get('user')['userinfo']['sub'], mode=mode)
    
    collumMappings = {
        'line': 7,
        'start': 8,
        'end': 9,
        'number': 5,
        'type': 6,
        'date': 3,
        'operator': 4,
    }
    
    lines = []
    for log in logs:
        if stat =='station':
            lines.append(log[collumMappings['start']])
            lines.append(log[collumMappings['end']])
        else:
            lines.append(log[collumMappings[stat]])
    lineFrequency = Counter(lines)

    sorted_items = sorted(lineFrequency.items(), key=lambda x: x[1], reverse=True)
    fullLabels = [item[0] for item in sorted_items]
    fullValues = [item[1] for item in sorted_items]
    
    if truncate and truncate.isdigit():
        truncate = int(truncate)
        if truncate > 0:
            # Sort by frequency descending
            sorted_items = sorted(lineFrequency.items(), key=lambda x: x[1], reverse=True)
            top_items = sorted_items[:truncate]
            other_sum = sum(freq for _, freq in sorted_items[truncate:])
            truncatedLabels = [item[0] for item in top_items]
            truncatedValues = [item[1] for item in top_items]
            # if other_sum > 0:
            #     truncatedLabels.append('Other')
            #     truncatedValues.append(other_sum)
        else:
            truncatedLabels = fullLabels
            truncatedValues = fullValues
    else:
        truncatedLabels = fullLabels
        truncatedValues = fullValues

    return render_template('stats.html', full_labels=fullLabels, full_values=fullValues, truncated_labels=truncatedLabels, truncated_values=truncatedValues, stat=stat)

@app.route('/log')
def logPage():
    if not session.get("user"):
        return redirect('/login')
    mode = request.args.get('mode')
    message = request.args.get('message', None)

    automodes = ['victrain', 'victram']
    
    lineOptions = {
        'victrain': {
            'Metro': ["Alamein", "Belgrave", "Craigieburn", "Cranbourne", "Flemington Racecourse", "Frankston", "Glen Waverley", "Hurstbridge", "Lilydale", "Mernda", "Pakenham", "Sandringham", "Stony Point", "Sunbury", "Upfield", "Werribee", "Williamstown"],
            'V/Line': ["Albury", "Ararat", "Bairnsdale", "Ballarat", "Bendigo", "Echuca", "Geelong", "Maryborough", "Seymour", "Shepparton", "Swan Hill", "Traralgon", "Warrnambool"],
            'Heritage & Tourist': ["Puffing Billy", "Walhalla Goldfields Railway", "Yarra Valley Railway", "Mornington Railway", "Victorian Goldfields Railway", "Daylesford Spa Country Railway"],
        },
        'victram': {
            'Tram Routes': ["1", "3", "5", "6", "11", "12", "16", "19", "30", "35", "48", "57", "58", "59", "64", "64a", "67", "70", "70", "72", "75", "78", "82", "86", "96", "109"]
        },

        'nswtrain': {
            'Sydney Trains': ["T1", "T2", "T3", "T4", "T5", "T6", 'T7', "T8", ],
            'Metro': ['M1'],
            'Intercity': ["Blue Mountains", "Central Coast & Newcastle", "South Coast", "Southern Highlands"],
            'NSW TrainLink': ["Casino XPT", "Brisbane XPT", "Canberra Xplorer", "Melbourne XPT", "Griffith Xplorer", "Dubbo XPT", 'Broken Hill Xplorer', "Moree/Armidale Xplorer"]
        },
        'nswferry': {
            'Ferry Routes': ["F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10"]
        },
        'nswlightrail': {
            'Light Rail': ["L1", "L2", "L3", "L4"]
        },
        'satrain': {
            'Adelaide Metro': ["Belair", "Gawler", "Grange", "Outer Harbor", "Port Dock", "Seaford", "Flinders"],
            "Journey Beyond": ["The Overland","The Ghan", "Indian Pacific", "Great Southern"]
        },
        'satram': {
            'Tram Routes': ["GLNELG", "BTANIC", "FESTVL", "ADLOOP"]
        },
        'watrain': {
            'Transperth': ["Fremantle", "Midland", "Armadale", "Yanchep", "Thornlie-Cockburn","Mandurah","Airport","Ellenbrook"],
            'Transwa': ["Australind", "AvonLink", "MerredinLink", "The Prospector"]
        },
        'actlightrail': {
            'Light Rail': ["R1"]
        },

    }
    
    if mode == 'victrain':
        updateTimetable()  # so it's ready for the live times lookup

    stations = get_stop_names_for_mode(mode)

    displayName = display_mode_name(mode)
    categorizedLines = lineOptions.get(mode, {})
    return render_template('log.html', mode=mode, displayName=displayName, lineOptions=categorizedLines, stations=stations, message=message, automodes=automodes)


@app.route('/api/stops')
def apiStops():
    mode = request.args.get('mode', None)
    return jsonify(get_stop_names_for_mode(mode))

# live times lookup for the log form
@app.route('/api/liveTrip')
def apiLiveTrip():
    if not session.get("user"):
        return jsonify({"error": "Log in to look up live times."}), 401
    try:
        return jsonify(findLiveTrip(request.args.get('number'), request.args.get('start'), request.args.get('end')))
    except LiveTripError as e:
        return jsonify({"error": str(e)}), e.status
    except Exception as e:
        print(f"Error in /api/liveTrip: {e}")
        return jsonify({"error": "Something went wrong finding the live times."}), 500

# view log page
@app.route('/view')
def viewLogPage():
    if not session.get("user"):
        return redirect('/login')
    
    
    line = request.args.get('line', None)
    mode = request.args.get('mode', None)
    date = request.args.get('date', None)
    if mode == 'All':
        mode = None
    start= request.args.get('start', None)
    end = request.args.get('end', None)
    number = request.args.get('number', None)
    vehicle = request.args.get('vehicle', None)
    
    message = request.args.get('message', None)
    
    logs = getLogs(user=session.get('user')['userinfo']['sub'], line=line, mode=mode, start=start, end=end, number=number, type=vehicle, date=date)
    
    if request.args.get('table') == 'true':
        return render_template('logtable.html', logs=logs,lineColors=lineColors, modes=MODES, message=message)
    else:
        return render_template('viewer.html', logs=logs, lineColors=lineColors, modes=MODES, message=message)

# single log page
@app.route('/log/<int:id>')
def singleLogPage(id):
    try:
        log = getLogs(user=session.get('user')['userinfo']['sub'], id=id)
    except Exception as e:
        print(f'Error: {e}')
        return "error loading log", 500
    if not log or len(log) == 0:
        return render_template('custommessage.html', message="You do not have permission to view this trip!"), 404
    return render_template('singleLog.html', log=log, lineColors=lineColors)

# vehicle page
@app.route('/stats/<mode>/<vehicle>')
def trainPage(mode, vehicle):
    traininfo = trainInfo(vehicle)
    photoURL, photographer = getTrainImage(vehicle.split('-')[0], thumbnail=False)
    return render_template('trainpage.html',mode=mode, vehicle=vehicle, photoURL=photoURL, photographer=photographer, trainInfo=traininfo)

# log add api
@app.route('/api/addLog', methods=['POST'])
def addLogAPI():
    '''
    internal api for adding logs from the web app
    '''
    try:
        logInfo, success, message = handle_log_submission(request.form)
        if not success:
            if message == 'user not authenticated':
                return message, 401
            print(f'error adding log: {logInfo}')
            return message, 400

        return jsonify(logInfo), 200
    except Exception as e:
        print(f"Error in /api/addLog: {e}")
        return "Internal Server Error, please try again later.", 500


def handle_log_submission(form_data):
    # auth verification stuff
    logInfo = form_data
    if not session.get("user"):
        return None, False, 'user not authenticated'

    if logInfo.get('line') == 'Other':
        custom_line = logInfo.get('custom_line', '').strip()
        if not custom_line:
            return None, False, 'Please enter a custom line.'
        logInfo = dict(logInfo)
        logInfo['line'] = custom_line

    # date will be today if not provided
    if logInfo.get('date') == '':
        date = datetime.datetime.now().strftime('%Y-%m-%d')
    else:
        date = logInfo.get('date')

    try:
        start_time = clean_time(logInfo.get('start_time'))
        end_time = clean_time(logInfo.get('end_time'))
    except ValueError:
        return None, False, 'Times need to be in HH:MM format.'

    # get type and number of the vehicle
    if logInfo.get('type') != "":
        # manual
        vehicle_type = logInfo.get('type')
        number = logInfo.get('number')
    else:
        # auto detect
        if logInfo.get('mode') == 'victrain':
            number, vehicle_type = setNumber(logInfo.get('number'))
        elif logInfo.get('mode') == 'victram':
            number, vehicle_type = setNumberTram(logInfo.get('number'))

    logInfo = dict(logInfo)
    logInfo['date'] = date
    logInfo['start_time'] = start_time
    logInfo['end_time'] = end_time
    logInfo['number'] = number.strip()
    logInfo['type'] = vehicle_type.strip()
    logInfo['user'] = session.get("user")['userinfo']['sub']
    logInfo['tags'] = None
    logInfo['operator'] = getOperator(logInfo.get('mode'), logInfo.get('type'))

    success = logTrip(
        user=session.get("user")['userinfo']['sub'],
        mode=logInfo.get('mode'),
        date=logInfo.get('date'),
        vehicleNumber=logInfo.get('number'),
        vehicleType=logInfo.get('type'),
        start=logInfo.get('start').strip(),
        end=logInfo.get('end').strip(),
        line=logInfo.get('line'),
        operator=logInfo.get('operator'),
        note=logInfo.get('notes'),
        tags=logInfo.get('tags'),
        start_time=logInfo.get('start_time'),
        end_time=logInfo.get('end_time'),
    )

    if not success:
        return logInfo, False, 'Error adding trip to Database, please try again.'

    trip_message = (
        f"Trip logged! {logInfo.get('date')} | "
        f"{logInfo.get('line')} | "
        f"{logInfo.get('type')} {logInfo.get('number')} | "
        f"{logInfo.get('start')}{f' ({start_time})' if start_time else ''} to "
        f"{logInfo.get('end')}{f' ({end_time})' if end_time else ''}"
    )
    return logInfo, True, trip_message


@app.route('/log/submit', methods=['POST'])
def submitLogPage():
    try:
        logInfo, success, message = handle_log_submission(request.form)
        if not success:
            return redirect(url_for('logPage', mode=request.form.get('mode'), message=message))

        return redirect(url_for('logPage', mode=logInfo.get('mode'), message=message))
    except Exception as e:
        print(f"Error in /log/submit: {e}")
        return redirect(url_for('logPage', mode=request.form.get('mode'), message='Internal Server Error, please try again later.'))

#Log delete API
@app.route('/api/deleteLog', methods=['POST'])
@limiter.limit("10 per minute")
def deleteLogAPI():
    try:
        print("Delete log request received")
        logID = request.get_json().get('id')
        if not session.get("user"):
            return 'user not authenticated', 401
        
        logs = getLogs(user=session.get('user')['userinfo']['sub'], id=logID)
        if not logs or len(logs) == 0:
            return "Log not found or not allowed to be deleted!", 404
        
        succsess = deleteLog(logID)
        
        if succsess:
            print(f"Log ID {logID} deleted successfully")
            return 'Log deleted successfully', 200
        else:
            print(f"Error deleting log ID {logID}")
            return 'Error deleting log', 500
    except Exception as e:
        print(f"Error in /api/deleteLog: {e}")
        return "Internal Server Error, please try again later.", 500

# Log edit API
@app.route('/api/editLog', methods=['POST'])
@limiter.limit("10 per minute")
def editLogAPI():
    try:
        if not session.get("user"):
            return 'user not authenticated', 401

        data = request.get_json(silent=True) or {}
        log_id = data.get('id')
        if not log_id:
            return 'Log id is required', 400

        user_id = session.get('user')['userinfo']['sub']
        logs = getLogs(user=user_id, id=log_id)
        if not logs:
            return 'Log not found or not allowed to be edited!', 404

        try:
            # None leaves the saved time alone
            start_time = clean_time(data['start_time']) if 'start_time' in data else None
            end_time = clean_time(data['end_time']) if 'end_time' in data else None
        except ValueError:
            return 'Times need to be in HH:MM format.', 400

        updated = updateLog(
            logID=log_id,
            origin=data.get('origin', '').strip(),
            destination=data.get('destination', '').strip(),
            date=data.get('datetime', '').strip(),
            line=data.get('line', '').strip(),
            vehicle=data.get('vehicle', '').strip(),
            number=data.get('number', '').strip(),
            note=data.get('note', '').strip(),
            start_time=start_time,
            end_time=end_time,
        )
        if not updated:
            return 'Error editing log', 500

        return 'Log updated successfully', 200
    except Exception as e:
        print(f"Error in /api/editLog: {e}")
        return "Internal Server Error, please try again later.", 500

# convert page and api
@app.route('/convert')
def convertPage():
    if not session.get("user"):
        return redirect('/login')
    return render_template('convert.html')

@app.route('/api/convert', methods=['POST'])
def convertAPI():
    if not session.get("user"):
        return 'user not authenticated', 401
    data = request.form
    file = request.files.get('file')
    if file:
        temp_dir = tempfile.mkdtemp()
        file_path = os.path.join(temp_dir, data['mode'] + "_" + file.filename)
        file.save(file_path)
    else:
        return "No file uploaded", 400

    convertLogs(file_path, data['mode'], session.get("user")['userinfo']['sub'])
    
    return render_template('convert.html', success="Conversion successful!")

# TRAIN SEARCH AND MAP PAGE
@app.route('/map/<mode>')
def mapPage(mode):
    return render_template('map.html', mode=mode)

@app.route('/api/locations/<mode>')
def apiLocations(mode):
    if not request.referrer or not (request.referrer.startswith(request.host_url) or 'xm9g.net' in request.referrer):
        return jsonify({"error": "Access denied"}), 403
    return jsonify(getVehiclePositions(mode))
 

@app.route(f'/api/photo/<mode>')
def apiPhoto(mode):
    # if not request.referrer or not request.referrer.startswith(request.host_url):
    #     return jsonify({"error": "Access denied"}), 403
    number = request.args.get('number')
    if mode == 'train':
        if number.startswith('V') or number.startswith('S'):
            number = number[1:]
        images = requests.get(f'https://victorianrailphotos.com/api/photos/{number}')
        data = images.json()
        imgURL = data['photos'][0]['thumbnail']
        return redirect(imgURL)
    return jsonify({"error": "Invalid mode"}), 400

# user facing API
@app.route('/api')
def apiInfoPage():
    return render_template('apiinfo.html')

@app.route('/api/<key>/logs')
def apiUserLogs(key):
    mode = request.args.get('mode', None)
    if mode == 'All':
        mode = None
    # simple api key auth
    api_keys = {
        'your_api_key_here': 'oauth2|discord|780303451980038165',
    }
    if key not in api_keys:
        return jsonify({"error": "Invalid API key"}), 403
    user_id = api_keys[key]
    logs = getLogs(user=user_id, mode=mode)
    log_list = []
    for log in logs:
        log_data = {
            'id': log[0],
            'mode': log[2],
            'date': log[3],
            'operator': log[4],
            'number': log[5],
            'type': log[6],
            'line': log[7],
            'start': log[8],
            'end': log[9],
            'notes': log[10],
            'tags': log[11],
            'start_time': log[12],
            'end_time': log[13],
        }
        log_list.append(log_data)
    return jsonify(log_list)

@app.route('/api/<key>/logs.csv')
def apiUserLogsCSV(key):
    mode = request.args.get('mode', None)
    globalLogs = request.args.get('global', 'false').lower() == 'true'
    userid = request.args.get('userid', None)
    
    if mode == 'All':
        mode = None
    
    user_id, privileged = checkKey(key)
    if not user_id:
        return jsonify({"error": "Invalid API key"}), 403
    
    # get all logs if privileged and its in the args
    if privileged and globalLogs:
        user_id = None
    # get logs for specific userid if privileged
    elif privileged and userid:
        user_id = userid
        
    logs = getLogs(user=user_id, mode=mode)
    csv_data = "id,number,type,date,line,start,end,note,operator,mode,tag,start_time,end_time\n"
    for log in logs:
        csv_data += f'{log[0]},{log[5]},{log[6]},{log[3]},{log[7]},{log[8]},{log[9]},"{log[10]}",{log[4]},{log[2]},{log[11]},{log[12] or ""},{log[13] or ""}\n'
    return csv_data, 200, {'Content-Type': 'text/csv; charset=utf-8'}

# get single log by id user facing api
@app.route('/api/<key>/log/<int:id>')
def apiUserSingleLog(key, id):
    userid, privileged = checkKey(key)
    if not userid:
        return jsonify({"error": "Invalid API key"}), 403
    
    if privileged:
        userid = None
    
    logs = getLogs(user=userid, id=id)
    if not logs or len(logs) == 0:
        return jsonify({"error": "Log not found or not allowed to be viewed!"}), 404
    
    log = logs[0]
    log_data = {
        'user': log[1],
        'id': log[0],
        'mode': log[2],
        'date': log[3],
        'operator': log[4],
        'number': log[5],
        'type': log[6],
        'line': log[7],
        'start': log[8],
        'end': log[9],
        'notes': log[10],
        'tags': log[11],
        'start_time': log[12],
        'end_time': log[13],
    }
    return jsonify(log_data)

# csv via auth token
@app.route('/api/logs.csv')
def apiUserLogsCSVAuth():
    mode = request.args.get('mode', None)
    userid = session.get('user')['userinfo']['sub']
    
    if mode == 'All':
        mode = None
    
    if not userid:
        return jsonify({"error": "Invalid API key"}), 403
    
    logs = getLogs(user=userid, mode=mode)
    csv_data = "id,mode,date,operator,number,type,line,start,end,notes,tags\n"
    csv_data = "id,number,type,date,line,start,end,note,operator,mode,tag,start_time,end_time\n"
    for log in logs:
        csv_data += f'{log[0]},{log[5]},{log[6]},{log[3]},{log[7]},{log[8]},{log[9]},"{log[10]}",{log[4]},{log[2]},{log[11]},{log[12] or ""},{log[13] or ""}\n'
    filename = f"logs-{mode if mode else 'all'}.csv"
    headers = {
        'Content-Type': 'text/csv; charset=utf-8',
        'Content-Disposition': f'attachment; filename="{filename}"'
    }
    return csv_data, 200, headers

# user facing add log
@app.route('/api/<key>/addLog', methods=['POST'])
def apiAddLog(key):
    userid, privileged = checkKey(key)
    if not userid:
        return jsonify({"error": "Invalid API key"}), 403
    logInfo = request.form
        
    # thinh to make it so only tpv can add logs for other users
    if logInfo.get('userid') != userid:
        if privileged:
            userid = logInfo.get('userid')
        else:
            return jsonify({"error": "Not authorized to log for other users!"}), 403
    
    if logInfo.get('date') == None:
        date = datetime.datetime.now().strftime('%Y-%m-%d')
    else:
        date = logInfo.get('date')
    if logInfo.get('type') != None:
        type = logInfo.get('type')
        number = logInfo.get('number')
    else:
        if logInfo.get('mode') == 'victrain':
            number, type = setNumber(logInfo.get('number'))
            if number == None:
                number = logInfo.get('number')
            if type == None:
                type = logInfo.get('type')
                
        elif logInfo.get('mode') == 'victram':
            number, type = setNumberTram(logInfo.get('number'))
            if number == None:
                number = logInfo.get('number')
            if type == None:
                type = logInfo.get('type')
                
    # remove dashes
    if number.endswith('-'):
        number = number[:-1]
    
            
    # check date format
    try:
        datetime.datetime.strptime(date, '%Y-%m-%d')
    except ValueError:
        return jsonify({"error": "Invalid date format, should be YYYY-MM-DD"}), 400
    
    logInfo = dict(logInfo)
    try:
        logInfo['start_time'] = clean_time(logInfo.get('start_time'))
        logInfo['end_time'] = clean_time(logInfo.get('end_time'))
    except ValueError:
        return jsonify({"error": "Invalid time format, should be HH:MM"}), 400
    logInfo['user'] = userid
    logInfo['date'] = date
    logInfo['number'] = number
    logInfo['type'] = type
    logInfo['user'] = userid
    logInfo['tags'] = None
    logInfo['operator'] = getOperator(logInfo.get('mode'), logInfo.get('type'))
    
    if logInfo.get('note') == None:
        logInfo['note'] = ''
    
    success = logTrip(
        user=logInfo.get('user'),
        mode=logInfo.get('mode'),
        date=logInfo.get('date'),
        vehicleNumber=logInfo.get('number'),
        vehicleType=logInfo.get('type'),
        start=logInfo.get('start'),
        end=logInfo.get('end'),
        line=logInfo.get('line'),
        operator=logInfo.get('operator'),
        note=logInfo.get('note'),
        tags=logInfo.get('tags'),
        start_time=logInfo.get('start_time'),
        end_time=logInfo.get('end_time'),
    )
    
    if not success:
        message = "Error adding trip to Database, please try again."
        print(f'error adding log: {logInfo}')
        return jsonify({"error": message}), 500
    else:
        message = jsonify({**logInfo, 'log_id': success})
        return message, 200
    
# user facing delete log via API key
@app.route('/api/<key>/deleteLog', methods=['POST'])
@limiter.limit("10 per minute")
def apiDeleteLog(key):
    userid, privileged = checkKey(key)
    if not userid:
        return jsonify({"error": "Invalid API key"}), 403

    data = request.get_json() or request.form
    logID = data.get('id')
    useridLogToDelete = data.get('userid', userid)

    # Only privileged keys can delete logs for other users
    if useridLogToDelete != userid:
        if privileged:
            userid = useridLogToDelete
        else:
            return jsonify({"error": "Not authorized to delete logs for other users!"}), 403

    logs = getLogs(user=userid, id=logID)
    if not logs or len(logs) == 0:
        return jsonify({"error": "Log not found or not allowed to be deleted!"}), 404

    success = deleteLog(logID)
    if success:
        return jsonify({"success": True, "message": "Log deleted successfully"}), 200
    else:
        return jsonify({"error": "Error deleting log"}), 500

# function to download csvs from victorianrailphotos.com
def updateCSVs():
    try:
        csv_urls = {
            'trainsets.csv': 'https://victorianrailphotos.com/api/trainsets.csv',
            'tramsets.csv': 'https://victorianrailphotos.com/api/tramsets.csv'
        }
        for filename, url in csv_urls.items():
            response = requests.get(url)
            if response.status_code == 200:
                with open(os.path.join(TRAIN_INFO_ROOT, filename), 'wb') as f:
                    f.write(response.content)
                print(f"Updated {filename} successfully.")
            else:
                print(f"Failed to update {filename}. Status code: {response.status_code}")
    except Exception as e:
        print(f"Error updating CSVs: {e}")

# run ts
if __name__ == "__main__":
    updateCSVs()  # Update CSVs on startup
    app.run(debug=True, port=5002)