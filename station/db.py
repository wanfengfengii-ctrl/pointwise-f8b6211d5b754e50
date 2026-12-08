import json
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path


MAX_BEAT = (1 << 63) - 2
_IDENTIFIER = re.compile(r'[A-Za-z0-9_-]{1,80}')


class Problem(Exception):
    def __init__(self, status, error, **details):
        super().__init__(error)
        self.status = status
        self.payload = {'error': error, **details}


def identifier(value, field):
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise Problem(400, 'invalid_identifier', field=field)
    return value


def beat_number(value, field='beat'):
    if type(value) is not int or not 0 <= value <= MAX_BEAT:
        raise Problem(400, 'invalid_beat', field=field)
    return value


def path_beat(value):
    if not value.isascii() or not value.isdecimal() or len(value) > 19:
        raise Problem(400, 'invalid_beat', field='beat')
    return beat_number(int(value))


def load_number(value):
    if type(value) is not int or not 1 <= value <= (1 << 63) - 1:
        raise Problem(400, 'invalid_load_id')
    return value


def json_object(value, field='body'):
    if not isinstance(value, dict):
        raise Problem(400, 'object_required', field=field)
    return value


def encode(value):
    return json.dumps(value, default=asdict, sort_keys=True, separators=(',', ':'), allow_nan=False)


@contextmanager
def open_database(path, *, readonly=False):
    filename = str(path)
    if readonly:
        filename = Path(path).resolve().as_uri() + '?mode=ro'
    connection = sqlite3.connect(filename, timeout=5, uri=readonly, isolation_level=None)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys = ON')
        yield connection
    finally:
        connection.close()


@contextmanager
def transaction(connection, *, write=True):
    connection.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
    try:
        yield
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
