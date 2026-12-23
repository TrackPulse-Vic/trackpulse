import re
import sqlite3

USERS_DB_PATH = 'databases/users.db'
# names that could be mistaken for the people running the site
RESERVED_USERNAMES = {'admin', 'administrator', 'mod', 'moderator', 'official', 'owner', 'staff', 'support', 'system', 'trackpulse'}


class UsernameError(ValueError):
    '''The message can be shown to the user'''


def _connect():
    conn = sqlite3.connect(USERS_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute('''CREATE TABLE IF NOT EXISTS users
                    (id INTEGER PRIMARY KEY AUTOINCREMENT, sub TEXT UNIQUE, name TEXT, email TEXT,
                     private INTEGER NOT NULL DEFAULT 1)''')
    # migrate databases created before the privacy column existed
    columns = {row['name'] for row in conn.execute('PRAGMA table_info(users)')}
    if 'private' not in columns:
        conn.execute('ALTER TABLE users ADD COLUMN private INTEGER NOT NULL DEFAULT 1')
        conn.commit()
    if 'username' not in columns:
        try:
            conn.execute('ALTER TABLE users ADD COLUMN username TEXT')
        except sqlite3.OperationalError as error:
            if 'duplicate column' not in str(error):  # another worker just added it
                raise
        conn.commit()
    conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS users_username ON users (username COLLATE NOCASE)')
    return conn


def addUser(sub, name, email):
    conn = _connect()
    try:
        existing = conn.execute("SELECT id FROM users WHERE sub = ?", (sub,)).fetchone()
        if existing is None:
            conn.execute("INSERT INTO users (sub, name, email) VALUES (?, ?, ?)", (sub, name, email))
            print("User added to the database successfully.")
        else:
            # keep display name and email in sync with the identity provider
            conn.execute("UPDATE users SET name = ?, email = ? WHERE sub = ?", (name, email, sub))
        conn.commit()
    finally:
        conn.close()


def _row_to_user(row):
    if row is None:
        return None
    return {
        'id': row['id'],
        'sub': row['sub'],
        'name': row['name'],
        'email': row['email'],
        'private': bool(row['private']),
        'username': row['username'],
    }


def getUser(sub=None, user_id=None, username=None):
    '''Look up a user by their auth0 sub, numeric profile id or username (in any case).'''
    conn = _connect()
    try:
        if sub is not None:
            row = conn.execute("SELECT * FROM users WHERE sub = ?", (sub,)).fetchone()
        elif user_id is not None:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        elif username is not None:
            row = conn.execute("SELECT * FROM users WHERE username = ? COLLATE NOCASE", (username,)).fetchone()
        else:
            return None
        return _row_to_user(row)
    finally:
        conn.close()


def setPrivacy(sub, private):
    conn = _connect()
    try:
        cursor = conn.execute("UPDATE users SET private = ? WHERE sub = ?", (1 if private else 0, sub))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def setUsername(sub, username):
    '''Saves a username, or removes it if it's empty. Raises UsernameError if they can't have it.'''
    username = username.strip().removeprefix('@')
    if username:
        if not re.fullmatch(r'[A-Za-z0-9_]{3,20}', username):
            raise UsernameError('Usernames need 3 to 20 letters, numbers or underscores.')
        if username.lower().replace('_', '') in RESERVED_USERNAMES:
            raise UsernameError("You can't use that username.")
    conn = _connect()
    try:
        conn.execute("UPDATE users SET username = ? WHERE sub = ?", (username or None, sub))
        conn.commit()
    except sqlite3.IntegrityError:
        raise UsernameError('Someone already has that username.') from None
    finally:
        conn.close()
