import os

from station.db import Problem, beat_number, identifier, load_number, open_database, transaction
from station.http import JsonHandler, StationServer
from station.monitor.load import init_monitor_loads, load_monitor_beat
from station.monitor.playback import play_monitor_beat
from station.monitor.receipts import init_monitor_receipts, list_monitor_receipts
from station.monitor.seats import init_monitor_seats, open_monitor_seat, read_monitor_seat, read_monitor_state
from station.program.service import ProgramClient
from station.soundcheck.service import SoundcheckPeer, StationConfig, soundcheck_dispatch
from station.soundcheck.store import init_soundcheck


class MonitorHTTPHandler(JsonHandler):
    def dispatch(self, method, parts, body):
        if parts and parts[0] == 'soundcheck':
            return soundcheck_dispatch(self, method, parts, body)
        with open_database(self.server.database) as connection:
            match (method, *parts):
                case ('POST', 'monitor-seats'):
                    return open_monitor_seat(connection, identifier(body.get('seat_id'), 'seat_id'))
                case ('POST', 'monitor-loads'):
                    seat_id = identifier(body.get('seat_id'), 'seat_id')
                    release_id = identifier(body.get('release_id'), 'release_id')
                    beat = beat_number(body.get('beat'))
                    read_monitor_seat(connection, seat_id)
                    released = self.server.configuration.get_public_beat(release_id, beat)
                    return {'load_id': load_monitor_beat(connection, seat_id, released)}
                case ('POST', 'monitor-plays'):
                    seat_id = identifier(body.get('seat_id'), 'seat_id')
                    load_id = load_number(body.get('load_id'))
                    request_id = identifier(body.get('request_id'), 'request_id')
                    return play_monitor_beat(connection, seat_id, load_id, request_id)
                case ('GET', 'monitor-seats', seat_id, 'receipts'):
                    seat_id = identifier(seat_id, 'seat_id')
                    read_monitor_seat(connection, seat_id)
                    return {'receipts': list_monitor_receipts(connection, seat_id=seat_id)}
                case ('GET', 'monitor-seats', seat_id, 'releases', release_id, 'position'):
                    seat_id = identifier(seat_id, 'seat_id')
                    release_id = identifier(release_id, 'release_id')
                    return read_monitor_state(connection, seat_id, release_id)
                case _:
                    raise Problem(404, 'unknown_endpoint')


def init_monitor_database(database):
    with open_database(database) as connection, transaction(connection):
        init_monitor_seats(connection)
        init_monitor_loads(connection)
        init_monitor_receipts(connection)
        init_soundcheck(connection)


def serve_monitor(database, program_url, port=0, *, handler=MonitorHTTPHandler):
    program = ProgramClient(program_url)
    peer = SoundcheckPeer(os.environ.get('STATION_SOUNDCHECK_PEER_URL'))
    init_monitor_database(database)
    return StationServer(port, handler, database, StationConfig(program, peer))
