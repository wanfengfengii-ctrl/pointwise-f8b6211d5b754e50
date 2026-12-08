import json
from dataclasses import dataclass

from station.program.mix import OriginRef, origins_from_dicts
from station.db import encode


@dataclass(frozen=True)
class AirReceipt:
    request_id: str
    run_id: str
    release_id: str
    beat: int
    sample: int
    origins: tuple[OriginRef, ...]


def init_air_receipts(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS air_receipts (
            sequence INTEGER PRIMARY KEY,
            request_id TEXT NOT NULL UNIQUE,
            run_id TEXT NOT NULL REFERENCES air_runs(run_id),
            release_id TEXT NOT NULL,
            beat INTEGER NOT NULL,
            sample INTEGER NOT NULL,
            origins TEXT NOT NULL,
            UNIQUE (run_id, beat)
        )
    ''')


def _from_row(row):
    return AirReceipt(row['request_id'], row['run_id'], row['release_id'], row['beat'],
                      row['sample'], origins_from_dicts(json.loads(row['origins'])))


def find_air_receipt(connection, request_id):
    row = connection.execute('SELECT * FROM air_receipts WHERE request_id = ?',
                             (request_id,)).fetchone()
    return None if row is None else _from_row(row)


def record_air_receipt(connection, receipt):
    connection.execute('''
        INSERT INTO air_receipts(request_id, run_id, release_id, beat, sample, origins)
        VALUES (?, ?, ?, ?, ?, ?)
    ''', (receipt.request_id, receipt.run_id, receipt.release_id, receipt.beat,
          receipt.sample, encode(receipt.origins)))


def list_air_receipts(connection, run_id):
    rows = connection.execute('SELECT * FROM air_receipts WHERE run_id = ? ORDER BY sequence',
                              (run_id,))
    return tuple(_from_row(row) for row in rows)
