'''One at a time, even with more than one worker running'''
import os
import sqlite3
from contextlib import contextmanager

LOCK_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'databases', 'lock.db')


@contextmanager
def locked():
    # sqlite lets go of it by itself if the program crashes
    conn = sqlite3.connect(LOCK_PATH, timeout=10, isolation_level=None)
    try:
        conn.execute('BEGIN IMMEDIATE')
        yield
    finally:
        conn.close()
