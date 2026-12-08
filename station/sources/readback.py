import json
from dataclasses import dataclass

from station.db import Problem
from station.sources.ingest import AudioBlock


@dataclass(frozen=True)
class RecordedSample:
    track: str
    beat: int
    source_id: str
    offset: int
    sample: int


def _recorded_sample(row):
    return RecordedSample(row['track'], row['beat'], row['source_id'],
                          row['block_offset'], int(row['sample']))


def read_source_samples(connection, coordinates):
    result = {}
    for track, beat in coordinates:
        row = connection.execute('''
            SELECT track, beat, source_id, block_offset, sample
            FROM source_samples WHERE track = ? AND beat = ?
        ''', (track, beat)).fetchone()
        if row is not None:
            result[track, beat] = _recorded_sample(row)
    return result


def read_source_origin(connection, source_id, track, beat):
    row = connection.execute('''
        SELECT track, beat, source_id, block_offset, sample
        FROM source_samples WHERE source_id = ? AND track = ? AND beat = ?
    ''', (source_id, track, beat)).fetchone()
    return None if row is None else _recorded_sample(row)


def read_audio_block(connection, source_id):
    row = connection.execute('''
        SELECT track, first_beat, samples FROM source_blocks WHERE source_id = ?
    ''', (source_id,)).fetchone()
    if row is None:
        raise Problem(404, 'unknown_source', source_id=source_id)
    return AudioBlock(source_id, row['track'], row['first_beat'], tuple(json.loads(row['samples'])))
