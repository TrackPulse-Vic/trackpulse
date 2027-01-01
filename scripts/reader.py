import sqlite3

from scripts.log import ensureTimeColumns


_indexes_ready = False


def _ensure_indexes(conn):
    global _indexes_ready
    if _indexes_ready:
        return

    conn.executescript('''
        CREATE INDEX IF NOT EXISTS idx_logs_user_date ON logs(userid, date DESC);
        CREATE INDEX IF NOT EXISTS idx_logs_user_mode_date ON logs(userid, mode, date DESC);
        CREATE INDEX IF NOT EXISTS idx_logs_user_id ON logs(userid, id);
    ''')
    conn.commit()
    ensureTimeColumns(conn)
    _indexes_ready = True


def getLogs(user=None, mode=None, line=None, start=None, end=None, type=None, date=None, number=None, id=None, order='DESC'):
    conn = sqlite3.connect('databases/logs.db')
    _ensure_indexes(conn)
    cursor = conn.cursor()
    query = "SELECT * FROM logs WHERE 1=1"
    params = []
    if user:
        query += " AND userid=?"
        params.append(user)
    if mode:
        query += " AND mode=?"
        params.append(mode)
    if line:
        query += " AND route=?"
        params.append(line)
    if start:
        query += " AND start=?"
        params.append(start)
    if end:
        query += " AND end=?"
        params.append(end)
    if type:
        query += " AND type=?"
        params.append(type)
    if date:
        query += " AND date=?"
        params.append(date)
    if number:
        query += " AND number=?"
        params.append(number)
    if id:
        query += " AND id=?"
        params.append(id)

    # validate order and append ORDER BY
    order = (order or 'DESC').upper()
    if order not in ('ASC', 'DESC'):
        order = 'DESC'
    query += f" ORDER BY date {order}"

    cursor.execute(query, params)
    logs = cursor.fetchall()
    conn.close()
    return logs


def countLogs():
    conn = sqlite3.connect('databases/logs.db')
    count = conn.execute('SELECT COUNT(*) FROM logs').fetchone()[0]
    conn.close()
    return count

def deleteLog(logID):
    try:
        conn = sqlite3.connect('databases/logs.db')
        cursor = conn.cursor()
        cursor.execute("DELETE FROM logs WHERE id=?", (logID,))
        conn.commit()
        conn.close()
        return True
    except sqlite3.Error:
        return False

def updateLog(logID, origin, destination, date, line, vehicle, number, note, start_time=None, end_time=None, operator=False):
    # times that are None and an operator that's False stay how they are
    try:
        conn = sqlite3.connect('databases/logs.db')
        _ensure_indexes(conn)
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE logs
            SET date=?, route=?, start=?, end=?, type=?, number=?, notes=?,
                start_time=COALESCE(?, start_time), end_time=COALESCE(?, end_time),
                operator=CASE WHEN ? THEN operator ELSE ? END
            WHERE id=?
        ''', (date, line, origin, destination, vehicle, number, note, start_time, end_time, operator is False, operator or None, logID))
        conn.commit()
        updated = cursor.rowcount > 0
        conn.close()
        return updated
    except sqlite3.Error:
        return False