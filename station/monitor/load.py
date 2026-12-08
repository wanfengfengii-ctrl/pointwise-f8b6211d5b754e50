import json
from dataclasses import dataclass

from station.db import Problem, encode, transaction
from station.monitor.seats import read_monitor_seat, start_monitor_state
from station.program.mix import OriginRef, origins_from_dicts


@dataclass(frozen=True)
class MonitorLoad:
    load_id: int
    seat_id: str
    release_id: str
    beat: int
    last_beat: int
    sample: int
    origins: tuple[OriginRef, ...]


def init_monitor_loads(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS monitor_loads (
            load_id INTEGER PRIMARY KEY,
            seat_id TEXT NOT NULL,
            release_id TEXT NOT NULL,
            beat INTEGER NOT NULL,
            last_beat INTEGER NOT NULL,
            sample INTEGER NOT NULL,
            origins TEXT NOT NULL,
            UNIQUE (seat_id, release_id, beat),
            FOREIGN KEY (seat_id, release_id) REFERENCES monitor_states(seat_id, release_id)
        )
    ''')


def load_monitor_beat(connection, seat_id, released):
    with transaction(connection):
        read_monitor_seat(connection, seat_id)
        start_monitor_state(connection, seat_id, released.release_id, released.first_beat)
        beat = released.beat
        connection.execute('''
            INSERT INTO monitor_loads(seat_id, release_id, beat, last_beat, sample, origins)
            VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(seat_id, release_id, beat) DO NOTHING
        ''', (seat_id, released.release_id, beat.beat, released.last_beat,
              beat.sample, encode(beat.origins)))
        row = connection.execute('''
            SELECT load_id FROM monitor_loads WHERE seat_id = ? AND release_id = ? AND beat = ?
        ''', (seat_id, released.release_id, beat.beat)).fetchone()
        return row['load_id']


def read_monitor_load(connection, load_id):
    row = connection.execute('SELECT * FROM monitor_loads WHERE load_id = ?', (load_id,)).fetchone()
    if row is None:
        raise Problem(404, 'unknown_monitor_load', load_id=load_id)
    return MonitorLoad(load_id, row['seat_id'], row['release_id'], row['beat'], row['last_beat'],
                       row['sample'], origins_from_dicts(json.loads(row['origins'])))
