import sqlite3

def ensureTimeColumns(conn):
    '''
    Add the start and end time columns to databases made before they existed.
    '''
    columns = {row[1] for row in conn.execute('PRAGMA table_info(logs)')}
    for column in ('start_time', 'end_time'):
        if columns and column not in columns:
            try:
                conn.execute(f'ALTER TABLE logs ADD COLUMN {column} TEXT')
            except sqlite3.OperationalError as e:
                if 'duplicate column' not in str(e):  # another worker added it first
                    raise
    conn.commit()

def logTrip(user, mode, date, vehicleNumber, vehicleType, start, end, line, operator, note, tags, start_time=None, end_time=None, trip_key=None):
    '''
    Returns the log id, or False if it failed. Sending the same trip_key again returns the first log instead of adding another.
    '''
    try:
        conn = sqlite3.connect('databases/logs.db')
        cursor = conn.cursor()
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                userid TEXT,
                mode TEXT,
                date TEXT,
                operator TEXT,
                number TEXT,
                type TEXT,
                route TEXT,
                start TEXT,
                end TEXT,
                notes TEXT,
                tags TEXT,
                start_time TEXT,
                end_time TEXT
            )
        ''')
        ensureTimeColumns(conn)
        if trip_key:
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS sent_trips (
                    userid TEXT NOT NULL,
                    trip_key TEXT NOT NULL,
                    log_id INTEGER,
                    PRIMARY KEY (userid, trip_key)
                )
            ''')
            # saved together with the log below, so it's either both or neither
            cursor.execute('INSERT OR IGNORE INTO sent_trips (userid, trip_key) VALUES (?, ?)', (user, trip_key))
            if cursor.rowcount == 0:
                cursor.execute('SELECT log_id FROM sent_trips WHERE userid=? AND trip_key=?', (user, trip_key))
                return cursor.fetchone()[0]
        
        cursor.execute('''
            INSERT INTO logs (userid, mode, date, operator, number, type, route, start, end, notes, tags, start_time, end_time)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (user, mode, date, operator, vehicleNumber, vehicleType, line, start, end, note, tags, start_time, end_time))
        log_id = cursor.lastrowid
        if trip_key:
            cursor.execute('UPDATE sent_trips SET log_id=? WHERE userid=? AND trip_key=?', (log_id, user, trip_key))
        conn.commit()
        return log_id
    except Exception as e:
        print(f"Error adding trip to Database: {e}")
        return False
    finally:
        conn.close()
    
def getOperator(mode, vType):
    if mode == 'victrain':
        if vType in ['VLocity', 'N Class', 'Sprinter']:
            operator = 'V/Line'
        elif vType in ["X'Trapolis 100", 'Siemens Nexas', 'EDI Comeng', 'Alstom Comeng', "X'Trapolis 2.0", 'HCMT']:
            operator = 'Metro Trains Melbourne'
        else: 
            operator = None
            
    elif mode == 'victram':
        if vType in ['G-Class','W-Class','Z-Class', "A-Class", 'B-Class','C-Class', 'C2-Class', 'D-Class','E-Class']:
            operator = 'Yarra Trams'
        else:
            operator = None
            
    elif mode == 'satrain':
        if vType == 'NR Class':
            operator = 'Journey Beyond Rail'
        elif vType in ['3000 Class', '3100 Class', '4000 Class']:
            operator = 'Adelaide Metro'
        else:
            operator = None
    
    elif mode == 'sabus':
        operator = 'Adelaide Metro'
    
    elif mode == 'satram':
        operator = 'Adelaide Metro'
        
    elif mode == 'nswtrain':
        if vType in ['Metropolis Stock']:
            operator = 'Sydney Metro'
        elif vType in ['Waratah', 'OSCAR', 'Hunter', 'K Set', 'Millennium', 'Hunter railcar', 'Tangara', 'V Set', 'D Set']:
            operator = 'Sydney Trains'
        elif vType in ['XPT', 'Xplorer', 'Endeavour railcar']:
            operator = 'NSW TrainLink'
        else:
            operator = None
        
    else: 
        operator = None
    return operator