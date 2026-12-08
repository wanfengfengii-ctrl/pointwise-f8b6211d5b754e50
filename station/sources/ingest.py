from dataclasses import dataclass

from station.db import Problem, beat_number, encode, identifier, transaction
from station.sources.tracks import get_track


@dataclass(frozen=True)
class AudioBlock:
    source_id: str
    track: str
    first_beat: int
    samples: tuple[int, ...]

    @property
    def last_beat(self):
        return self.first_beat + len(self.samples) - 1

    @classmethod
    def from_request(cls, body):
        source_id = identifier(body.get('source_id'), 'source_id')
        track = identifier(body.get('track'), 'track')
        first = beat_number(body.get('first_beat'), 'first_beat')
        samples = body.get('samples')
        if not isinstance(samples, list) or not samples or any(type(n) is not int for n in samples):
            raise Problem(400, 'integer_samples_required')
        block = cls(source_id, track, first, tuple(samples))
        beat_number(block.last_beat, 'last_beat')
        return block


@dataclass(frozen=True)
class IngestReceipt:
    source_id: str
    track: str
    first_beat: int
    last_beat: int
    sample_count: int


def init_ingest(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS source_blocks (
            source_id TEXT PRIMARY KEY NOT NULL,
            track TEXT NOT NULL REFERENCES tracks(track),
            first_beat INTEGER NOT NULL,
            samples TEXT NOT NULL
        )
    ''')
    connection.execute('''
        CREATE TABLE IF NOT EXISTS source_samples (
            track TEXT NOT NULL REFERENCES tracks(track),
            beat INTEGER NOT NULL,
            source_id TEXT NOT NULL REFERENCES source_blocks(source_id),
            block_offset INTEGER NOT NULL,
            sample TEXT NOT NULL,
            PRIMARY KEY (track, beat),
            UNIQUE (source_id, block_offset)
        )
    ''')


def ingest(connection, block):
    encoded = encode(block.samples)
    with transaction(connection):
        previous = connection.execute('''
            SELECT track, first_beat, samples FROM source_blocks WHERE source_id = ?
        ''', (block.source_id,)).fetchone()
        if previous is not None:
            if tuple(previous) != (block.track, block.first_beat, encoded):
                raise Problem(409, 'source_id_conflict', source_id=block.source_id)
        else:
            get_track(connection, block.track)
            occupied = connection.execute('''
                SELECT beat FROM source_samples
                WHERE track = ? AND beat BETWEEN ? AND ? ORDER BY beat LIMIT 1
            ''', (block.track, block.first_beat, block.last_beat)).fetchone()
            if occupied is not None:
                raise Problem(409, 'recording_overlap', track=block.track, beat=occupied['beat'])
            connection.execute('''
                INSERT INTO source_blocks(source_id, track, first_beat, samples) VALUES (?, ?, ?, ?)
            ''', (block.source_id, block.track, block.first_beat, encoded))
            connection.executemany('''
                INSERT INTO source_samples(track, beat, source_id, block_offset, sample)
                VALUES (?, ?, ?, ?, ?)
            ''', ((block.track, block.first_beat + offset, block.source_id, offset, str(sample))
                  for offset, sample in enumerate(block.samples)))
    return IngestReceipt(block.source_id, block.track, block.first_beat,
                         block.last_beat, len(block.samples))
