import json
from dataclasses import dataclass

from station.db import Problem, beat_number, encode, identifier, json_object, transaction
from station.sources.tracks import get_track


@dataclass(frozen=True)
class MuteSpan:
    track: str
    first_beat: int
    last_beat: int


@dataclass(frozen=True)
class ArrangementRevision:
    arrangement_id: str
    revision_id: str
    first_beat: int
    last_beat: int
    tracks: tuple[str, ...]
    mutes: tuple[MuteSpan, ...]

    @classmethod
    def from_request(cls, body):
        arrangement_id = identifier(body.get('arrangement_id'), 'arrangement_id')
        revision_id = identifier(body.get('revision_id'), 'revision_id')
        first = beat_number(body.get('first_beat'), 'first_beat')
        last = beat_number(body.get('last_beat'), 'last_beat')
        if last < first:
            raise Problem(400, 'invalid_arrangement_range')
        supplied_tracks = body.get('tracks')
        if not isinstance(supplied_tracks, list):
            raise Problem(400, 'track_list_required')
        tracks = tuple(identifier(track, 'tracks') for track in supplied_tracks)
        if len(set(tracks)) != len(tracks):
            raise Problem(400, 'duplicate_arrangement_track')
        supplied_mutes = body.get('mutes', [])
        if not isinstance(supplied_mutes, list):
            raise Problem(400, 'mute_list_required')
        mutes = []
        for item in supplied_mutes:
            mute = json_object(item, 'mutes')
            track = identifier(mute.get('track'), 'mute.track')
            start = beat_number(mute.get('first_beat'), 'mute.first_beat')
            end = beat_number(mute.get('last_beat'), 'mute.last_beat')
            if track not in tracks or not first <= start <= end <= last:
                raise Problem(400, 'invalid_mute_span', track=track)
            mutes.append(MuteSpan(track, start, end))
        return cls(arrangement_id, revision_id, first, last, tracks, tuple(mutes))


def init_arrangements(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS arrangement_revisions (
            revision_id TEXT PRIMARY KEY NOT NULL,
            payload TEXT NOT NULL
        )
    ''')


def save_revision(connection, revision):
    payload = encode(revision)
    with transaction(connection):
        previous = connection.execute('''
            SELECT payload FROM arrangement_revisions WHERE revision_id = ?
        ''', (revision.revision_id,)).fetchone()
        if previous is not None:
            if previous['payload'] != payload:
                raise Problem(409, 'revision_id_conflict', revision_id=revision.revision_id)
        else:
            for track in revision.tracks:
                get_track(connection, track)
            connection.execute('INSERT INTO arrangement_revisions VALUES (?, ?)',
                               (revision.revision_id, payload))
    return revision


def read_revision(connection, revision_id):
    row = connection.execute('''
        SELECT payload FROM arrangement_revisions WHERE revision_id = ?
    ''', (revision_id,)).fetchone()
    if row is None:
        raise Problem(404, 'unknown_revision', revision_id=revision_id)
    return ArrangementRevision.from_request(json.loads(row['payload']))


def active_tracks_at(revision, beat):
    if not revision.first_beat <= beat <= revision.last_beat:
        return ()
    muted = {span.track for span in revision.mutes if span.first_beat <= beat <= span.last_beat}
    return tuple(track for track in revision.tracks if track not in muted)
