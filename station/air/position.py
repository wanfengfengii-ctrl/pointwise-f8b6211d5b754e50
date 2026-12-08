from station.db import Problem


def init_air_positions(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS air_positions (
            run_id TEXT PRIMARY KEY NOT NULL REFERENCES air_runs(run_id),
            next_beat INTEGER
        )
    ''')


def start_air_position(connection, run_id, first_beat):
    connection.execute('INSERT INTO air_positions VALUES (?, ?)', (run_id, first_beat))


def read_air_position(connection, run_id):
    row = connection.execute('SELECT next_beat FROM air_positions WHERE run_id = ?',
                             (run_id,)).fetchone()
    if row is None:
        raise Problem(404, 'unknown_air_run', run_id=run_id)
    return row['next_beat']


def require_next_air_beat(connection, run_id, beat):
    next_beat = read_air_position(connection, run_id)
    if next_beat != beat:
        raise Problem(409, 'air_beat_out_of_order', run_id=run_id, next_beat=next_beat)


def advance_air_position(connection, run_id, beat, last_beat):
    next_beat = None if beat == last_beat else beat + 1
    connection.execute('UPDATE air_positions SET next_beat = ? WHERE run_id = ?',
                       (next_beat, run_id))
