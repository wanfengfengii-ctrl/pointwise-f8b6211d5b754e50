from dataclasses import dataclass

from station.db import Problem


@dataclass(frozen=True)
class Track:
    track: str


def init_tracks(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS tracks (
            track TEXT PRIMARY KEY NOT NULL
        )
    ''')


def register_track(connection, track):
    connection.execute('INSERT INTO tracks(track) VALUES (?) ON CONFLICT(track) DO NOTHING',
                       (track,))
    return Track(track)


def get_track(connection, track):
    row = connection.execute('SELECT track FROM tracks WHERE track = ?', (track,)).fetchone()
    if row is None:
        raise Problem(404, 'unknown_track', track=track)
    return Track(row['track'])
