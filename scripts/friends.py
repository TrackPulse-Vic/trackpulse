"""
Friend requests and friends. Each pair of people has one row, with the lower user id first.
"""
from scripts.userDBmanager import _connect, _row_to_user, getUser

MAX_WAITING = 50


class FriendError(ValueError):
    '''The message can be shown to the user'''


def _open():
    conn = _connect()
    conn.execute('''CREATE TABLE IF NOT EXISTS friends
                    (low INTEGER NOT NULL, high INTEGER NOT NULL, asked_by INTEGER NOT NULL,
                     accepted INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (low, high), CHECK (low < high))''')
    conn.execute('CREATE INDEX IF NOT EXISTS friends_high ON friends (high)')
    return conn


def addFriend(user, username):
    '''Asks someone to be friends, or accepts if they already asked. Returns (them, True if you're friends now).'''
    if not user['username']:
        raise FriendError('Pick a username first')
    username = username.strip().removeprefix('@')
    other = getUser(username=username) if username else None
    if other is None:
        raise FriendError('No one has that username')
    if other['id'] == user['id']:
        raise FriendError("That's you")
    pair = sorted((user['id'], other['id']))
    conn = _open()
    try:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT * FROM friends WHERE low = ? AND high = ?', pair).fetchone()
        if row is None:
            waiting = conn.execute('SELECT COUNT(*) FROM friends WHERE asked_by = ? AND accepted = 0', (user['id'],)).fetchone()[0]
            if waiting >= MAX_WAITING:
                raise FriendError("Too many requests waiting")
            conn.execute('INSERT INTO friends (low, high, asked_by) VALUES (?, ?, ?)', (*pair, user['id']))
        elif row['accepted']:
            raise FriendError("Already friends")
        elif row['asked_by'] == user['id']:
            raise FriendError('Already sent')
        else:
            conn.execute('UPDATE friends SET accepted = 1 WHERE low = ? AND high = ?', pair)
        conn.commit()
        return other, row is not None
    finally:
        conn.close()


def acceptFriend(user, otherID):
    '''False if they didn't ask, or took it back'''
    conn = _open()
    try:
        cursor = conn.execute('UPDATE friends SET accepted = 1 WHERE low = ? AND high = ? AND asked_by = ? AND accepted = 0',
                              (*sorted((user['id'], otherID)), otherID))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def removeFriend(user, otherID):
    '''Removes a friend, says no to a request or takes one back'''
    conn = _open()
    try:
        conn.execute('DELETE FROM friends WHERE low = ? AND high = ?', sorted((user['id'], otherID)))
        conn.commit()
    finally:
        conn.close()


def friendStatus(user, other):
    '''friends, sent (you asked), asked (they asked) or None'''
    if not user or not other:
        return None
    conn = _open()
    try:
        row = conn.execute('SELECT * FROM friends WHERE low = ? AND high = ?', sorted((user['id'], other['id']))).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    return 'friends' if row['accepted'] else 'sent' if row['asked_by'] == user['id'] else 'asked'


def getFriends(user):
    '''{'friends': [users], 'sent': [users], 'asked': [users]}'''
    conn = _open()
    try:
        rows = conn.execute('''SELECT users.*, friends.accepted, friends.asked_by FROM friends
                               JOIN users ON users.id = CASE WHEN friends.low = :me THEN friends.high ELSE friends.low END
                               WHERE :me IN (friends.low, friends.high)
                               ORDER BY users.username COLLATE NOCASE''', {'me': user['id']}).fetchall()
    finally:
        conn.close()
    people = {'friends': [], 'sent': [], 'asked': []}
    for row in rows:
        status = 'friends' if row['accepted'] else 'sent' if row['asked_by'] == user['id'] else 'asked'
        people[status].append(_row_to_user(row))
    return people


def countRequests(sub):
    conn = _open()
    try:
        return conn.execute('''SELECT COUNT(*) FROM friends JOIN users ON users.sub = ?
                               WHERE users.id IN (low, high) AND asked_by != users.id AND accepted = 0''', (sub,)).fetchone()[0]
    finally:
        conn.close()


def publicUsers():
    '''Everyone who can be on the leaderboard: a public profile and a username'''
    conn = _open()
    try:
        return [_row_to_user(row) for row in conn.execute('SELECT * FROM users WHERE private = 0 AND username IS NOT NULL')]
    finally:
        conn.close()
