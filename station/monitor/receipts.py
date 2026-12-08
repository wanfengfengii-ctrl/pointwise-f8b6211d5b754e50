import json
from dataclasses import dataclass

from station.db import encode
from station.program.mix import OriginRef, origins_from_dicts


@dataclass(frozen=True)
class MonitorReceipt:
    request_id: str
    seat_id: str
    load_id: int
    release_id: str
    beat: int
    sample: int
    origins: tuple[OriginRef, ...]


def init_monitor_receipts(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS monitor_receipts (
            sequence INTEGER PRIMARY KEY,
            request_id TEXT NOT NULL UNIQUE,
            seat_id TEXT NOT NULL,
            load_id INTEGER NOT NULL UNIQUE REFERENCES monitor_loads(load_id),
            release_id TEXT NOT NULL,
            beat INTEGER NOT NULL,
            sample INTEGER NOT NULL,
            origins TEXT NOT NULL,
            UNIQUE (seat_id, release_id, beat),
            FOREIGN KEY (seat_id, release_id) REFERENCES monitor_states(seat_id, release_id)
        )
    ''')
    connection.execute('''
        CREATE INDEX IF NOT EXISTS monitor_receipts_by_release ON monitor_receipts(release_id, sequence)
    ''')
    connection.execute('''
        CREATE INDEX IF NOT EXISTS monitor_receipts_by_seat ON monitor_receipts(seat_id, sequence)
    ''')


def _from_row(row):
    return MonitorReceipt(row['request_id'], row['seat_id'], row['load_id'], row['release_id'],
                          row['beat'], row['sample'], origins_from_dicts(json.loads(row['origins'])))


def find_monitor_receipt(connection, request_id):
    row = connection.execute('SELECT * FROM monitor_receipts WHERE request_id = ?',
                             (request_id,)).fetchone()
    return None if row is None else _from_row(row)


def record_monitor_receipt(connection, receipt):
    connection.execute('''
        INSERT INTO monitor_receipts(request_id, seat_id, load_id, release_id, beat, sample, origins)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', (receipt.request_id, receipt.seat_id, receipt.load_id, receipt.release_id,
          receipt.beat, receipt.sample, encode(receipt.origins)))


def list_monitor_receipts(connection, *, release_id=None, seat_id=None):
    filters = []
    arguments = []
    if release_id is not None:
        filters.append('release_id = ?')
        arguments.append(release_id)
    if seat_id is not None:
        filters.append('seat_id = ?')
        arguments.append(seat_id)
    where = ' WHERE ' + ' AND '.join(filters) if filters else ''
    rows = connection.execute('SELECT * FROM monitor_receipts' + where + ' ORDER BY sequence', arguments)
    return tuple(_from_row(row) for row in rows)
