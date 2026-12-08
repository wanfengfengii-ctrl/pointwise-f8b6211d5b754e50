import json
from dataclasses import dataclass

from station.db import Problem, encode, transaction
from station.program.arrangement import read_revision
from station.program.mix import PublicBeat, origins_from_dicts
from station.program.proof import proof


@dataclass(frozen=True)
class FrozenRelease:
    release_id: str
    revision_id: str
    first_beat: int
    last_beat: int
    beats: tuple[PublicBeat, ...]

    @classmethod
    def from_dict(cls, payload):
        return cls(payload['release_id'], payload['revision_id'], payload['first_beat'],
                   payload['last_beat'], tuple(PublicBeat.from_dict(b) for b in payload['beats']))


@dataclass(frozen=True)
class ReleasedBeat:
    release_id: str
    first_beat: int
    last_beat: int
    beat: PublicBeat

    @classmethod
    def from_dict(cls, payload):
        return cls(payload['release_id'], payload['first_beat'], payload['last_beat'],
                   PublicBeat.from_dict(payload['beat']))


def init_releases(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS releases (
            release_id TEXT PRIMARY KEY NOT NULL,
            revision_id TEXT NOT NULL REFERENCES arrangement_revisions(revision_id),
            first_beat INTEGER NOT NULL,
            last_beat INTEGER NOT NULL
        )
    ''')
    connection.execute('''
        CREATE TABLE IF NOT EXISTS release_beats (
            release_id TEXT NOT NULL REFERENCES releases(release_id),
            beat INTEGER NOT NULL,
            sample INTEGER NOT NULL,
            origins TEXT NOT NULL,
            PRIMARY KEY (release_id, beat)
        )
    ''')


def release(connection, request_id, revision_id):
    with transaction(connection):
        existing = connection.execute('SELECT revision_id FROM releases WHERE release_id = ?',
                                      (request_id,)).fetchone()
        if existing is not None:
            if existing['revision_id'] != revision_id:
                raise Problem(409, 'release_request_conflict', request_id=request_id)
            return request_id
        revision = read_revision(connection, revision_id)
        preview = proof(connection, revision)
        connection.execute('INSERT INTO releases VALUES (?, ?, ?, ?)',
                           (request_id, revision_id, revision.first_beat, revision.last_beat))
        connection.executemany('INSERT INTO release_beats VALUES (?, ?, ?, ?)',
                               ((request_id, beat.beat, beat.sample, encode(beat.origins))
                                for beat in preview.beats))
        return request_id


def _release_header(connection, release_id):
    row = connection.execute('SELECT * FROM releases WHERE release_id = ?',
                             (release_id,)).fetchone()
    if row is None:
        raise Problem(404, 'unknown_release', release_id=release_id)
    return row


def _public_beat(row):
    return PublicBeat(row['beat'], row['sample'], origins_from_dicts(json.loads(row['origins'])))


def read_release(connection, release_id):
    header = _release_header(connection, release_id)
    rows = connection.execute('''
        SELECT beat, sample, origins FROM release_beats WHERE release_id = ? ORDER BY beat
    ''', (release_id,))
    return FrozenRelease(release_id, header['revision_id'], header['first_beat'],
                         header['last_beat'], tuple(_public_beat(row) for row in rows))


def read_release_beat(connection, release_id, beat):
    header = _release_header(connection, release_id)
    row = connection.execute('''
        SELECT beat, sample, origins FROM release_beats WHERE release_id = ? AND beat = ?
    ''', (release_id, beat)).fetchone()
    if row is None:
        raise Problem(404, 'unknown_release_beat', release_id=release_id, beat=beat)
    return ReleasedBeat(release_id, header['first_beat'], header['last_beat'], _public_beat(row))
