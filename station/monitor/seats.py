from dataclasses import dataclass

from station.db import Problem
from station.monitor.gain import INITIAL_GAIN


@dataclass(frozen=True)
class MonitorSeat:
    seat_id: str


@dataclass(frozen=True)
class MonitorState:
    seat_id: str
    release_id: str
    next_beat: int | None
    gain_divisor: int


def init_monitor_seats(connection):
    connection.execute('CREATE TABLE IF NOT EXISTS monitor_seats (seat_id TEXT PRIMARY KEY NOT NULL)')
    connection.execute('''
        CREATE TABLE IF NOT EXISTS monitor_states (
            seat_id TEXT NOT NULL REFERENCES monitor_seats(seat_id),
            release_id TEXT NOT NULL,
            next_beat INTEGER,
            gain_divisor INTEGER NOT NULL CHECK (gain_divisor IN (1, 2)),
            PRIMARY KEY (seat_id, release_id)
        )
    ''')


def open_monitor_seat(connection, seat_id):
    connection.execute('INSERT INTO monitor_seats VALUES (?) ON CONFLICT(seat_id) DO NOTHING',
                       (seat_id,))
    return MonitorSeat(seat_id)


def read_monitor_seat(connection, seat_id):
    row = connection.execute('SELECT seat_id FROM monitor_seats WHERE seat_id = ?',
                             (seat_id,)).fetchone()
    if row is None:
        raise Problem(404, 'unknown_monitor_seat', seat_id=seat_id)
    return MonitorSeat(seat_id)


def start_monitor_state(connection, seat_id, release_id, first_beat):
    connection.execute('''
        INSERT INTO monitor_states VALUES (?, ?, ?, ?) ON CONFLICT(seat_id, release_id) DO NOTHING
    ''', (seat_id, release_id, first_beat, INITIAL_GAIN))


def read_monitor_state(connection, seat_id, release_id):
    row = connection.execute('''
        SELECT next_beat, gain_divisor FROM monitor_states WHERE seat_id = ? AND release_id = ?
    ''', (seat_id, release_id)).fetchone()
    if row is None:
        raise Problem(404, 'unknown_monitor_run', seat_id=seat_id, release_id=release_id)
    return MonitorState(seat_id, release_id, row['next_beat'], row['gain_divisor'])


def advance_monitor_state(connection, state, beat, last_beat, gain_divisor):
    next_beat = None if beat == last_beat else beat + 1
    connection.execute('''
        UPDATE monitor_states SET next_beat = ?, gain_divisor = ? WHERE seat_id = ? AND release_id = ?
    ''', (next_beat, gain_divisor, state.seat_id, state.release_id))
