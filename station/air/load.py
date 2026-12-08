import json
from dataclasses import dataclass

from station.air.position import start_air_position
from station.db import Problem, encode, transaction
from station.program.mix import PublicBeat
from station.program.releases import FrozenRelease


@dataclass(frozen=True)
class AirRun:
    run_id: str
    release: FrozenRelease


def init_air_loads(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS air_runs (
            run_id TEXT PRIMARY KEY NOT NULL,
            release_id TEXT NOT NULL,
            payload TEXT NOT NULL
        )
    ''')


def load_air_run(connection, run_id, edition):
    with transaction(connection):
        row = connection.execute('SELECT release_id, payload FROM air_runs WHERE run_id = ?',
                                 (run_id,)).fetchone()
        if row is not None:
            if row['release_id'] != edition.release_id:
                raise Problem(409, 'air_run_release_conflict', run_id=run_id)
            return AirRun(run_id, FrozenRelease.from_dict(json.loads(row['payload'])))
        connection.execute('INSERT INTO air_runs VALUES (?, ?, ?)',
                           (run_id, edition.release_id, encode(edition)))
        start_air_position(connection, run_id, edition.first_beat)
        return AirRun(run_id, edition)


def read_air_run(connection, run_id):
    row = connection.execute('SELECT payload FROM air_runs WHERE run_id = ?', (run_id,)).fetchone()
    if row is None:
        raise Problem(404, 'unknown_air_run', run_id=run_id)
    return AirRun(run_id, FrozenRelease.from_dict(json.loads(row['payload'])))


def read_loaded_air_beat(run: AirRun, beat: int) -> PublicBeat:
    edition = run.release
    if not edition.first_beat <= beat <= edition.last_beat:
        raise Problem(404, 'unknown_loaded_air_beat', run_id=run.run_id, beat=beat)
    return edition.beats[beat - edition.first_beat]
