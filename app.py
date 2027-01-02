import datetime
import csv
import hashlib
import io
import os
import re
import sqlite3
from collections import Counter
from functools import lru_cache
from urllib.parse import quote_plus, urlencode
import dotenv
from flask import Flask, jsonify, redirect, render_template, request, url_for
from authlib.integrations.flask_client import OAuth
from dotenv import find_dotenv, load_dotenv
from flask import Flask, redirect, render_template, session, url_for
from flask_limiter import Limiter
from werkzeug.exceptions import RequestEntityTooLarge
import tempfile

import requests

from scripts.apiKeyManager import checkKey, countKeys, deleteKeys, generateKey
from scripts.converter import convertLogs
from scripts.friends import FriendError, acceptFriend, addFriend, countRequests, friendStatus, getFriends, publicUsers, removeFriend
from scripts.fleet import TRAM_TYPES, fleetChecklist, readFleet, readTramFleet
from scripts.leaderboard import BOARDS, TIMES, makeLeaderboard
from scripts.liveTrip import MELBOURNE, LiveTripError, findLiveTrip
from scripts.log import getOperator, logTrip
from scripts.map.main import getVehiclePositions
from scripts.mcpServer import INVALID_REQUEST, MAX_BODY, RateLimit, errorBody, handle
from scripts.mcpTools import Tools
from scripts.memories import firstTimes, onThisDay
from scripts.reader import countLogs, deleteLog, getLogs, updateLog
from scripts.recap import makeRecap, monthName, newRecap, recapMonths
from scripts.stats import makeStats
from scripts.timetable import getNetwork, updateTimetable
from scripts.trainNetwork import travelledNetwork
from scripts.trainset import findSets, findTramSets, trainInfo, updateListsDaily
from scripts.userDBmanager import UsernameError, addUser, getUser, setPrivacy, setUsername
from scripts.vrpApi import getPhotos
from scripts.wrapped import makeWrapped


dotenv.load_dotenv()

app = Flask(__name__)
app.secret_key =os.getenv('APP_SECRET_KEY')
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 86400
# stay logged in for this long after the last visit, keepLoggedIn() renews it
app.config['PERMANENT_SESSION_LIFETIME'] = datetime.timedelta(days=90)
app.config['SESSION_REFRESH_EACH_REQUEST'] = False
# other websites can't send forms here as whoever is logged in
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'


def whoIsAsking():
    '''Limits are per account or API key, everyone can look like the same address behind Cloudflare'''
    user = session.get('user')
    if user:
        return f"user {user['userinfo']['sub']}"
    key = (request.view_args or {}).get('key')
    owner = checkKey(key)[0] if key else None
    return f'user {owner}' if owner else f'address {request.remote_addr}'


# Flask-Limiter instance
limiter = Limiter(whoIsAsking, app=app, storage_uri='memory://')


@app.errorhandler(429)
def tooMany(error):
    message = "That's a lot at once, wait a minute and try again"
    if 'key' in (request.view_args or {}):
        return jsonify({"error": message}), 429
    return message, 429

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


@app.before_request
def keepListsNew():
    updateListsDaily()


@app.before_request
def keepLoggedIn():
    '''Renews the login once a day. Skips publicly cached files so the login cookie is never cached with them.'''
    if request.path.startswith('/static/') or request.path in ('/api/stops', '/service-worker.js'):
        return
    today = datetime.date.today().isoformat()
    if session.get('user') and session.get('renewed') != today:
        session.permanent = True
        session['renewed'] = today
        session['user'] = {'userinfo': session['user']['userinfo']}  # older logins also kept the auth0 tokens


@app.url_defaults
def addStaticVersion(endpoint, values):
    '''Puts when a file last changed in its link, so browsers don't keep using the old one after an update.'''
    if endpoint == 'static' and 'v' not in values:
        try:
            values['v'] = int(os.path.getmtime(os.path.join(app.static_folder, values.get('filename', ''))))
        except OSError:
            pass


# has to be served from / to work on every page
@app.route('/service-worker.js')
def serviceWorker():
    response = app.send_static_file('service-worker.js')
    response.headers['Cache-Control'] = 'no-cache'
    return response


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


def accountID():
    '''A short code for whoever is logged in, so trips saved on a phone only get sent to the right account.'''
    user = session.get('user')
    return hashlib.sha256(user['userinfo']['sub'].encode()).hexdigest()[:16] if user else ''


@app.context_processor
def inject_mode_helpers():
    return {
        'display_mode_name': display_mode_name,
        'account_id': accountID(),
        'friend_requests': friend_requests,
        'friend_name': friend_name,
        'profile_link': profile_link,
    }


def friend_requests():
    '''How many people are waiting for an answer, for the menu'''
    user = session.get('user')
    return countRequests(user['userinfo']['sub']) if user else 0


def friend_name(user):
    '''Never the name from their login, they only picked the username to be seen by others'''
    return user['username'] or f"TrackPulse user #{user['id']}"

# loging and callback
@app.route("/login")
def login():
    return oauth.auth0.authorize_redirect(
        redirect_uri=url_for("callback", _external=True)
    )
    
@app.route("/callback", methods=["GET", "POST"])
def callback():
    token = oauth.auth0.authorize_access_token()
    session.permanent = True
    session["user"] = {'userinfo': token['userinfo']}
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
    # only worth pointing out around the end of the year
    today = datetime.date.today()
    wrappedYear = today.year if today.month == 12 else today.year - 1 if today.month == 1 else None
    if not any(str(log[3]).startswith(f'{wrappedYear}-') for log in logs):
        wrappedYear = None
    now = datetime.datetime.now(MELBOURNE).date()
    return render_template('dashboard.html', session=session.get("user"), dashboard=dashboard_data, lineColors=lineColors, wrappedYear=wrappedYear,
                           today=now, onThisDay=onThisDay(logs, now), recapMonth=newRecap(logs, now), monthName=monthName)

def profile_display_name(user):
    if user.get('username'):
        return user['username']
    name = (user.get('name') or '').strip()
    # auth0 uses the email as the name for password accounts, never show that publicly
    if not name or '@' in name:
        return f"TrackPulse user #{user['id']}"
    return name


def profile_link(user, **values):
    if user.get('username'):
        return url_for('profilePage', username=user['username'], **values)
    return url_for('profilePage', user_id=user['id'], **values)


def current_profile_user():
    '''Users row for the logged in user, creating it for sessions from before the users db existed.'''
    userinfo = (session.get('user') or {}).get('userinfo') or {}
    sub = userinfo.get('sub')
    if not sub:
        return None
    user = getUser(sub=sub)
    if user is None:
        addUser(sub, userinfo.get('name'), userinfo.get('email'))
        user = getUser(sub=sub)
    return user


@app.route('/profile')
def ownProfilePage():
    if not session.get("user"):
        return redirect('/login')
    user = current_profile_user()
    return redirect(profile_link(user))


@app.route('/user/<int:user_id>')
@app.route('/@<username>')
def profilePage(user_id=None, username=None):
    user = getUser(user_id=user_id, username=username)
    viewer = current_profile_user()
    is_owner = viewer is not None and user is not None and viewer['id'] == user['id']

    friend = None if is_owner else friendStatus(viewer, user)

    # private and missing profiles look the same so ids can't be probed
    if user is None or (user['private'] and not is_owner and friend != 'friends'):
        return render_template('custommessage.html', message="This profile is private"), 404

    # links from before they picked a username
    if username is None and user['username']:
        return redirect(profile_link(user, **request.args))

    logs = getLogs(user=user['sub'])
    profile_data = build_dashboard_data(logs)
    return render_template(
        'profile.html',
        profile=user,
        display_name=friend_name(user) if user['private'] and not is_owner else profile_display_name(user),
        friend=friend,
        can_add=viewer is not None and not is_owner and bool(user['username']),
        dashboard=profile_data,
        lineColors=lineColors,
        is_owner=is_owner,
        profile_url=profile_link(user, _external=True),
        message=request.args.get('message'),
        error=request.args.get('error'),
    )


@app.route('/profile/privacy', methods=['POST'])
def profilePrivacy():
    if not session.get("user"):
        return redirect('/login')
    user = current_profile_user()
    private = request.form.get('private') == 'true'
    setPrivacy(user['sub'], private)
    message = 'Your profile is now private.' if private else 'Your profile is now public.'
    return redirect(profile_link(user, message=message))


@app.route('/profile/username', methods=['POST'])
def profileUsername():
    if not session.get("user"):
        return redirect('/login')
    user = current_profile_user()
    try:
        setUsername(user['sub'], request.form.get('username', ''))
    except UsernameError as error:
        return redirect(profile_link(user, error=str(error)))
    user = current_profile_user()
    return redirect(profile_link(user, message='Username saved' if user['username'] else 'Username removed'))


@app.route('/friends')
def friendsPage():
    if not session.get("user"):
        return redirect('/login')
    user = current_profile_user()
    return render_template('friends.html', user=user, people=getFriends(user), message=request.args.get('message'), error=request.args.get('error'))


@app.route('/friends/add', methods=['POST'])
def friendsAdd():
    if not session.get("user"):
        return redirect('/login')
    try:
        other, friends = addFriend(current_profile_user(), request.form.get('username', ''))
    except FriendError as error:
        return redirect(url_for('friendsPage', error=str(error)))
    name = friend_name(other)
    return redirect(url_for('friendsPage', message=f'Added {name}' if friends else f'Request sent to {name}'))


@app.route('/friends/<action>', methods=['POST'])
def friendsAnswer(action):
    if not session.get("user"):
        return redirect('/login')
    otherID = request.form.get('id', type=int)
    if otherID is None or action not in ('accept', 'remove'):
        return redirect(url_for('friendsPage'))
    user = current_profile_user()
    if action == 'remove':
        removeFriend(user, otherID)
        return redirect(url_for('friendsPage'))
    if not acceptFriend(user, otherID):
        return redirect(url_for('friendsPage', error='That request is gone'))
    return redirect(url_for('friendsPage', message=f'Added {friend_name(getUser(user_id=otherID))}'))


LEADERBOARD_SIZE = 100


@app.route('/leaderboard')
def leaderboardPage():
    if not session.get("user"):
        return redirect('/login')
    user = current_profile_user()
    friends = getFriends(user)['friends']
    who = request.args.get('who')
    if who not in ('friends', 'everyone'):
        who = 'friends' if friends else 'everyone'
    board = request.args.get('by') if request.args.get('by') in BOARDS else 'trips'
    time = request.args.get('when') if request.args.get('when') in TIMES else 'all'
    if board == 'km':
        updateTimetable()

    rows = makeLeaderboard([user, *friends] if who == 'friends' else publicUsers(), board, time)
    joined = any(row['user']['id'] == user['id'] for row in rows)
    if who == 'everyone':
        rows = [row for row in rows if row['score']]
        # always show where you are, even if you're a long way down
        rows = rows[:LEADERBOARD_SIZE] + [row for row in rows[LEADERBOARD_SIZE:] if row['user']['id'] == user['id']]
    return render_template('leaderboard.html', user=user, rows=rows, who=who, board=board, time=time, boards=BOARDS, times=TIMES,
                           joined=joined, friends=friends)


# line and operator colours for the stats page
STATS_COLOURS = {
    **lineColors['victrain'],
    'Metro Trains Melbourne': '#0073cf',
    'V/Line': '#753f98',
    'Mckenzies Tourist Service': '#f7eaca',
    'Kinetic': '#54c0e8',
    'Ventura': '#003e5f',
    'Sydney Trains': '#ed6601',
    'NSW TrainLink': '#ed6601',
    'Sydney Metro': '#0e8489',
}


@app.route('/stats')
def statsPage():
    if not session.get("user"):
        return redirect('/login')
    logs = getLogs(user=session.get('user')['userinfo']['sub'])
    used = {log[2] for log in logs}
    modes = ['All'] + [mode for mode in MODE_DISPLAY_NAMES if mode in used]
    mode = request.args.get('mode')
    if mode not in modes:
        mode = 'All'
    if mode != 'All':
        logs = [log for log in logs if log[2] == mode]
    updateTimetable()
    stats = makeStats(logs, getNetwork(), request.args.get('year', type=int))
    topList = request.args.get('stat')
    if topList not in stats['lists']:
        topList = 'line'
    return render_template('stats.html', stats=stats, modes=modes, mode=mode, list=topList, colours=STATS_COLOURS)

@app.route('/wrapped')
def wrappedPage():
    if not session.get("user"):
        return redirect('/login')
    logs = getLogs(user=session.get('user')['userinfo']['sub'])
    today = datetime.date.today()
    years = sorted({int(log[3][:4]) for log in logs if re.fullmatch(r'\d{4}-\d\d-\d\d', str(log[3] or ''))}, reverse=True)
    year = request.args.get('year', type=int)
    if year not in years:
        # in January people want the year that just finished
        wanted = today.year if today.month > 1 else today.year - 1
        year = next((option for option in years if option <= wanted), wanted)
    updateTimetable()
    return render_template('wrapped.html', wrapped=makeWrapped(logs, getNetwork(), year, STATS_COLOURS), year=year, years=years)

@app.route('/recap')
def recapPage():
    if not session.get("user"):
        return redirect('/login')
    logs = getLogs(user=session.get('user')['userinfo']['sub'])
    today = datetime.datetime.now(MELBOURNE).date()
    months = recapMonths(logs)
    month = request.args.get('month') or ''
    if not re.fullmatch(r'[1-9]\d{3}-(0[1-9]|1[0-2])', month, re.ASCII):
        thisMonth = f'{today:%Y-%m}'
        month = newRecap(logs, today) or next((option for option in months if option <= thisMonth), thisMonth)
    updateTimetable()
    return render_template('recap.html', recap=makeRecap(logs, getNetwork(), month, STATS_COLOURS, today),
                           month=month, months=months, name=monthName(month), monthName=monthName)


def findFirstTimes(user, logID):
    '''What was new about one of the user's trips'''
    try:
        log = next(iter(getLogs(user=user, id=logID)), None)
        return firstTimes(log, getLogs(user=user, mode=log[2]), display_mode_name(log[2])) if log else []
    except Exception as e:
        # the trip is already saved, so this shouldn't look like it failed
        print(f'Error finding first times: {e}')
        return []


# lines to pick from on the log page
LINE_OPTIONS = {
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


@app.route('/log')
def logPage():
    if not session.get("user"):
        return redirect('/login')
    mode = request.args.get('mode') or 'victrain'
    message = request.args.get('message', None)
    logged = request.args.get('logged', type=int)
    userID = session.get('user')['userinfo']['sub']
    firsts = findFirstTimes(userID, logged) if logged else []
    lastTrip = next(iter(getLogs(user=userID, id=logged)), None) if logged else None
    # trips from another day are usually logged a few at a time
    lastDay = lastTrip[3] if lastTrip and lastTrip[3] != datetime.datetime.now().strftime('%Y-%m-%d') else None

    automodes = ['victrain', 'victram']

    if mode == 'victrain':
        updateTimetable()  # so it's ready for the live times lookup

    stations = get_stop_names_for_mode(mode)

    displayName = display_mode_name(mode)
    categorizedLines = LINE_OPTIONS.get(mode, {})
    otherModes = {name: display for name, display in MODE_DISPLAY_NAMES.items() if name != 'All'}
    return render_template('log.html', modes=otherModes, error=request.args.get('error'), mode=mode, displayName=displayName, lineOptions=categorizedLines, stations=stations, message=message, firsts=firsts, lastTrip=lastTrip, lastDay=lastDay, automodes=automodes)


@app.route('/api/stops')
def apiStops():
    mode = request.args.get('mode', None)
    return jsonify(get_stop_names_for_mode(mode))

# live times lookup for the log form
@app.route('/api/liveTrip')
def apiLiveTrip():
    if not session.get("user"):
        return jsonify({"error": "You need to log in first"}), 401
    try:
        return jsonify(findLiveTrip(request.args.get('number'), request.args.get('start'), request.args.get('end')))
    except LiveTripError as e:
        return jsonify({"error": str(e)}), e.status
    except Exception as e:
        print(f"Error in /api/liveTrip: {e}")
        return jsonify({"error": "Something broke, try again"}), 500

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
    return render_template('trainpage.html',mode=mode, vehicle=vehicle, trainInfo=traininfo)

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
            if message == WRONG_ACCOUNT:
                return message, 403
            if message == MULTIPLE_MATCHES:
                return jsonify({
                    'error': 'Multiple vehicles match this number, resubmit with candidate set to the chosen index.',
                    'candidates': [{'index': i, 'number': n, 'type': t} for i, (n, t) in enumerate(logInfo['candidates'])],
                }), 409
            print(f'error adding log: {logInfo}')
            return message, 400

        return jsonify({**logInfo, 'firsts': findFirstTimes(logInfo['user'], logInfo['log_id'])}), 200
    except Exception as e:
        print(f"Error in /api/addLog: {e}")
        return "Internal Server Error, please try again later.", 500


MULTIPLE_MATCHES = 'multiple vehicles match'
WRONG_ACCOUNT = 'This trip was saved on another account'
AUTO_DETECT_MODES = ('victrain', 'victram')


def find_vehicle_candidates(mode, number):
    '''All (number, type) pairs matching the inputted number for auto-detected modes.'''
    number = (number or '').strip()
    if mode == 'victrain':
        return findSets(number)
    if mode == 'victram':
        return findTramSets(number)
    return []


def handle_log_submission(form_data):
    # auth verification stuff
    logInfo = form_data
    if not session.get("user"):
        return None, False, 'user not authenticated'
    if logInfo.get('account') and logInfo.get('account') != accountID():
        return None, False, WRONG_ACCOUNT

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
        return None, False, 'Times need to be like 14:05'

    # get type and number of the vehicle
    candidate = (logInfo.get('candidate') or '').strip()
    if candidate:
        # the user picked one of several matching vehicles
        try:
            index = int(candidate)
            number, vehicle_type = find_vehicle_candidates(logInfo.get('mode'), logInfo.get('number'))[index]
        except (ValueError, IndexError):
            return None, False, 'Please choose one of the listed vehicles.'
    elif (logInfo.get('type') or '') != "":
        # manual
        vehicle_type = logInfo.get('type')
        number = logInfo.get('number') or ''
    elif logInfo.get('mode') not in AUTO_DETECT_MODES:
        # no lookup data for this mode, the type is just unknown
        vehicle_type = ''
        number = logInfo.get('number') or ''
    else:
        # auto detect
        candidates = find_vehicle_candidates(logInfo.get('mode'), logInfo.get('number'))
        if len(candidates) > 1:
            return {'form': dict(logInfo), 'candidates': candidates}, False, MULTIPLE_MATCHES
        if not candidates:
            return None, False, (f"Couldn't find a vehicle matching \"{logInfo.get('number')}\". "
                                 "Please enter the type manually.")
        number, vehicle_type = candidates[0]

    logInfo = dict(logInfo)
    logInfo.pop('candidate', None)
    logInfo['date'] = date
    logInfo['start_time'] = start_time
    logInfo['end_time'] = end_time
    logInfo['number'] = number.strip()
    logInfo['type'] = vehicle_type.strip()
    logInfo['user'] = session.get("user")['userinfo']['sub']
    logInfo['tags'] = None
    trip_key = logInfo.pop('trip_key', '') or ''
    if not re.fullmatch(r'[\w-]{8,64}', trip_key):
        trip_key = None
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
        trip_key=trip_key,
    )

    if not success:
        return logInfo, False, 'Error adding trip to Database, please try again.'

    logInfo['log_id'] = success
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
            if message == MULTIPLE_MATCHES:
                return render_template('choosevehicle.html', form=logInfo['form'], candidates=logInfo['candidates'],
                                       displayName=display_mode_name(request.form.get('mode')))
            return redirect(url_for('logPage', mode=request.form.get('mode'), error=message))

        # done tells the phone it can forget its saved copy
        return redirect(url_for('logPage', mode=logInfo.get('mode'), message=message, done=request.form.get('trip_key') or None,
                                logged=logInfo['log_id']))
    except Exception as e:
        print(f"Error in /log/submit: {e}")
        return redirect(url_for('logPage', mode=request.form.get('mode'), error='Internal Server Error, please try again later.'))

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
            return 'Times need to be like 14:05', 400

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

@app.route('/api/trainlogs.csv')
def trainLogsCSV():
    user = session.get('user') or {}
    userid = user.get('userinfo', {}).get('sub')
    if not userid:
        return jsonify({"error": "User not authenticated"}), 401

    mode = request.args.get('mode')
    train_modes = {available_mode for available_mode in MODES if available_mode.endswith('train')}
    if mode and mode not in train_modes:
        return jsonify({"error": "Invalid train mode"}), 400

    logs = getLogs(user=userid, mode=mode)
    if not mode:
        logs = [log for log in logs if log[2] in train_modes]
    logs.reverse()
# help
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    for index, log in enumerate(logs, start=1):
        writer.writerow([
            f'#{index:x}',
            log[5],
            log[6],
            log[3],
            log[7],
            log[8],
            log[9],
            log[10],
        ])

    return output.getvalue(), 200, {
        'Content-Type': 'text/csv; charset=utf-8',
        'Content-Disposition': 'attachment; filename="train-logs.csv"'
    }

# map of everywhere the user has been on the train network
@app.route('/travelmap')
def travelMapPage():
    if not session.get("user"):
        return redirect('/login')
    updateTimetable()
    return render_template('travelmap.html', lineColors=lineColors['victrain'])

@app.route('/api/travelMap')
def apiTravelMap():
    if not session.get("user"):
        return jsonify({"error": "You need to log in first"}), 401
    updateTimetable()
    network = getNetwork()
    if not network:
        return jsonify({"error": "Downloading the map, give it a minute"}), 503
    logs = getLogs(user=session.get('user')['userinfo']['sub'], mode='victrain')
    trips = [(log[8], log[9], log[7], log[3]) for log in logs]
    tripsByYear = {}
    for trip in trips:
        year = str(trip[3] or '')[:4]
        if len(year) == 4 and year.isdigit():
            tripsByYear.setdefault(year, []).append(trip)
    travelled = {'all': travelledNetwork(network, trips, replay=True)}
    for year, yearTrips in tripsByYear.items():
        travelled[year] = travelledNetwork(network, yearTrips)
    return jsonify({'network': {'stations': network[0], 'edges': network[1]}, 'travelled': travelled})

# FLEET CHECKLIST
@app.route('/fleet')
def fleetPage():
    if not session.get("user"):
        return redirect('/login')
    user = session.get('user')['userinfo']['sub']
    ridden = {mode: [(log[5], log[6]) for log in getLogs(user=user, mode=mode)] for mode in ('victrain', 'victram')}
    return render_template(
        'fleet.html',
        checklist=fleetChecklist(readFleet(), ridden['victrain']),
        trams=fleetChecklist(readTramFleet(), ridden['victram'], TRAM_TYPES, uniqueNumbers=True),
    )

# TRAIN SEARCH AND MAP PAGE
@app.route('/map/<mode>')
def mapPage(mode):
    return render_template('map.html', mode=mode)

@app.route('/api/locations/<mode>')
def apiLocations(mode):
    if not request.referrer or not (request.referrer.startswith(request.host_url) or 'xm9g.net' in request.referrer):
        return jsonify({"error": "Access denied"}), 403
    return jsonify(getVehiclePositions(mode))
 

# tram and bus photos, trains go straight to the photo site
@app.route('/api/photos/<kind>/<number>')
def apiPhotos(kind, number):
    photos = getPhotos(kind, number)
    if photos is None:
        return jsonify({"error": "Couldn't load photos"}), 502
    return jsonify({"photos": photos})

# user facing API
def renderApiPage(**values):
    user = session.get('user') or {}
    user_id = user.get('userinfo', {}).get('sub')
    try:
        keys = countKeys(user_id) if user_id else 0
    except (OSError, RuntimeError) as exc:
        print(f"Error counting API keys: {exc}")
        keys = 0
    response = app.make_response(render_template('apiinfo.html', keys=keys, **values))
    response.headers['Cache-Control'] = 'no-store'  # it can have a key on it
    return response


@app.route('/api')
def apiInfoPage():
    return renderApiPage(deleted='deleted' in request.args)


@app.route('/api/key/generate', methods=['POST'])
def generateApiKey():
    user = session.get('user') or {}
    user_id = user.get('userinfo', {}).get('sub')
    if not user_id:
        return jsonify({"error": "You must be logged in to generate an API key"}), 401

    try:
        key = generateKey(user_id)
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        print(f"Error generating API key: {exc}")
        return jsonify({"error": "Unable to generate an API key"}), 500

    return renderApiPage(generated_api_key=key)


@app.route('/api/key/delete', methods=['POST'])
def deleteApiKeys():
    user = session.get('user') or {}
    user_id = user.get('userinfo', {}).get('sub')
    if not user_id:
        return jsonify({"error": "You must be logged in to delete your API keys"}), 401

    try:
        deleteKeys(user_id)
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        print(f"Error deleting API keys: {exc}")
        return jsonify({"error": "Unable to delete your API keys"}), 500

    return redirect(url_for('apiInfoPage', deleted=1))


# MCP, lets AI apps use someone's trips with their API key. scripts/mcpTools.py has what they can do
def networkForMcp():
    updateTimetable()
    return getNetwork()


mcpTools = Tools(modes=[mode for mode in MODE_DISPLAY_NAMES if mode != 'All'], lines=LINE_OPTIONS, stops=get_stop_names_for_mode, network=networkForMcp)
mcpLimit = RateLimit(60)
# websites that can use it from a browser, only this one
MCP_ORIGINS = {'https://trackpulse.xm9g.net', 'http://127.0.0.1:5002', 'http://localhost:5002'}


def mcpUser():
    '''Who the key belongs to. Only from a header, links end up in histories and server logs. The login cookie is never used.'''
    scheme, _, key = request.headers.get('Authorization', '').partition(' ')
    key = key.strip() if scheme.lower() == 'bearer' else request.headers.get('X-API-Key', '').strip()
    # admin keys only get their own trips here too
    return checkKey(key)[0] if 0 < len(key) <= 200 else None


@app.route('/mcp', methods=['POST'])
def mcpEndpoint():
    headers = {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'}
    if request.headers.get('Origin') and request.headers['Origin'] not in MCP_ORIGINS:
        return errorBody(INVALID_REQUEST, "Can't be used from that website"), 403, headers
    user = mcpUser()
    if not user:
        return errorBody(INVALID_REQUEST, "That API key doesn't work. Send it as Authorization: Bearer <key>"), 401, {**headers, 'WWW-Authenticate': 'Bearer realm="TrackPulse"'}
    if not mcpLimit.allow(user):
        return errorBody(INVALID_REQUEST, 'Too many requests, wait a minute'), 429, {**headers, 'Retry-After': '60'}
    if request.mimetype != 'application/json':
        return errorBody(INVALID_REQUEST, 'Send it as application/json'), 415, headers
    request.max_content_length = MAX_BODY
    try:
        body = request.get_data()
    except RequestEntityTooLarge:
        return errorBody(INVALID_REQUEST, 'Too big'), 413, headers

    answer, status = handle(body, request.headers, mcpTools, user)
    return (jsonify(answer) if answer else ''), status, headers


def api_log_data(log, include_user=False):
    data = {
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
    if include_user:
        data['user'] = log[1]
    return data


def api_csv_response(logs, mode=None):
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(['id', 'mode', 'date', 'operator', 'number', 'type',
                    'line', 'start', 'end', 'notes', 'tags', 'start_time', 'end_time'])
    for log in logs:
        writer.writerow([log[0], log[2], log[3], log[4], log[5], log[6],
                         log[7], log[8], log[9], log[10], log[11], log[12], log[13]])

    filename = f"logs-{mode or 'all'}.csv"
    return output.getvalue(), 200, {
        'Content-Type': 'text/csv; charset=utf-8',
        'Content-Disposition': f'attachment; filename="{filename}"'
    }


@app.route('/api/<key>/logs')
def apiUserLogs(key):
    mode = request.args.get('mode', None)
    if mode == 'All':
        mode = None
    user_id, privileged = checkKey(key)
    if not user_id:
        return jsonify({"error": "Invalid API key"}), 403

    if request.args.get('global', 'false').lower() == 'true':
        if not privileged:
            return jsonify({"error": "Not authorized to view global logs"}), 403
        user_id = None
    elif privileged and request.args.get('userid'):
        user_id = request.args['userid']

    logs = getLogs(user=user_id, mode=mode)
    return jsonify([api_log_data(log) for log in logs])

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
    return api_csv_response(logs, mode)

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
    return jsonify(api_log_data(log, include_user=privileged))

# csv via auth token
@app.route('/api/logs.csv')
def apiUserLogsCSVAuth():
    mode = request.args.get('mode', None)
    user = session.get('user') or {}
    userid = user.get('userinfo', {}).get('sub')
    
    if mode == 'All':
        mode = None
    
    if not userid:
        return jsonify({"error": "Invalid API key"}), 403
    
    logs = getLogs(user=userid, mode=mode)
    return api_csv_response(logs, mode)

# user facing add log
@app.route('/api/<key>/addLog', methods=['POST'])
def apiAddLog(key):
    userid, privileged = checkKey(key)
    if not userid:
        return jsonify({"error": "Invalid API key"}), 403
    logInfo = request.get_json(silent=True) or request.form.to_dict()
    target_userid = logInfo.get('userid') or userid

    if target_userid != userid:
        if privileged:
            userid = target_userid
        else:
            return jsonify({"error": "Not authorized to log for other users!"}), 403

    required = ('mode', 'start', 'end', 'line', 'number')
    missing = [field for field in required if not str(logInfo.get(field, '')).strip()]
    if missing:
        return jsonify({"error": f"Missing required fields: {', '.join(missing)}"}), 400
    date = logInfo.get('date')
    if not date:
        date = datetime.datetime.now().strftime('%Y-%m-%d')

    vehicle_type = (logInfo.get('type') or '').strip()
    number = logInfo.get('number', '').strip()
    if not vehicle_type:
        if logInfo.get('mode') not in AUTO_DETECT_MODES:
            return jsonify({"error": "type is required for this mode"}), 400
        candidates = find_vehicle_candidates(logInfo.get('mode'), number)
        if len(candidates) > 1:
            return jsonify({
                "error": "Multiple vehicles match this number, resubmit with number and type set to one of the candidates.",
                "candidates": [{"number": n, "type": t} for n, t in candidates],
            }), 409
        if candidates:
            number, vehicle_type = candidates[0]
        else:
            vehicle_type = None

    if number.endswith('-'):
        number = number[:-1]

    try:
        datetime.datetime.strptime(date, '%Y-%m-%d')
    except (TypeError, ValueError):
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
    logInfo['type'] = vehicle_type
    logInfo['tags'] = None
    logInfo['operator'] = getOperator(logInfo.get('mode'), logInfo.get('type'))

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
        note=logInfo.get('note', logInfo.get('notes', '')),
        tags=logInfo.get('tags'),
        start_time=logInfo.get('start_time'),
        end_time=logInfo.get('end_time'),
    )
    
    if not success:
        message = "Error adding trip to Database, please try again."
        print(f'error adding log: {logInfo}')
        return jsonify({"error": message}), 500
    else:
        return jsonify({**logInfo, 'log_id': success}), 200
    
# user facing delete log via API key
@app.route('/api/<key>/deleteLog', methods=['POST'])
@limiter.limit("10 per minute")
def apiDeleteLog(key):
    userid, privileged = checkKey(key)
    if not userid:
        return jsonify({"error": "Invalid API key"}), 403

    data = request.get_json() or request.form
    logID = data.get('id')
    if not logID:
        return jsonify({"error": "Log id is required"}), 400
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

# run ts
if __name__ == "__main__":
    app.run(debug=True, port=5002)