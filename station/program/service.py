from urllib.parse import urlsplit

from station.db import Problem, identifier, open_database, path_beat, transaction
from station.http import JsonHandler, StationServer, request_json
from station.program.arrangement import ArrangementRevision, init_arrangements, read_revision, save_revision
from station.program.proof import proof
from station.program.releases import FrozenRelease, ReleasedBeat, init_releases, read_release, read_release_beat, release
from station.sources.ingest import AudioBlock, ingest, init_ingest
from station.sources.readback import read_audio_block
from station.sources.tracks import init_tracks, register_track


class ProgramClient:
    def __init__(self, base_url):
        parsed = urlsplit(base_url)
        if (parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or not parsed.port
                or parsed.username is not None or parsed.path not in ('', '/')
                or parsed.query or parsed.fragment):
            raise ValueError('program URL must be http://127.0.0.1:<port>')
        self.base_url = f'http://127.0.0.1:{parsed.port}'

    def get_public_release(self, release_id):
        identifier(release_id, 'release_id')
        payload = request_json(self.base_url, f'/releases/{release_id}')
        return FrozenRelease.from_dict(payload)

    def get_public_beat(self, release_id, beat):
        identifier(release_id, 'release_id')
        payload = request_json(self.base_url, f'/releases/{release_id}/beats/{beat}')
        return ReleasedBeat.from_dict(payload)


class ProgramHTTPHandler(JsonHandler):
    def dispatch(self, method, parts, body):
        with open_database(self.server.database) as connection:
            match (method, *parts):
                case ('POST', 'tracks'):
                    return register_track(connection, identifier(body.get('track'), 'track'))
                case ('POST', 'source-blocks'):
                    block = AudioBlock.from_request(body)
                    return {'block': block, 'receipt': ingest(connection, block)}
                case ('GET', 'source-blocks', source_id):
                    return read_audio_block(connection, identifier(source_id, 'source_id'))
                case ('POST', 'arrangements'):
                    return save_revision(connection, ArrangementRevision.from_request(body))
                case ('GET', 'arrangements', revision_id):
                    return read_revision(connection, identifier(revision_id, 'revision_id'))
                case ('POST', 'proofs'):
                    revision_id = identifier(body.get('revision_id'), 'revision_id')
                    with transaction(connection, write=False):
                        return proof(connection, read_revision(connection, revision_id))
                case ('POST', 'releases'):
                    request_id = identifier(body.get('request_id'), 'request_id')
                    revision_id = identifier(body.get('revision_id'), 'revision_id')
                    return {'release_id': release(connection, request_id, revision_id)}
                case ('GET', 'releases', release_id):
                    return read_release(connection, identifier(release_id, 'release_id'))
                case ('GET', 'releases', release_id, 'beats', beat):
                    return read_release_beat(connection, identifier(release_id, 'release_id'), path_beat(beat))
                case _:
                    raise Problem(404, 'unknown_endpoint')


def init_program_database(database):
    with open_database(database) as connection, transaction(connection):
        init_tracks(connection)
        init_ingest(connection)
        init_arrangements(connection)
        init_releases(connection)


def serve_program(database, port=0):
    init_program_database(database)
    return StationServer(port, ProgramHTTPHandler, database)
