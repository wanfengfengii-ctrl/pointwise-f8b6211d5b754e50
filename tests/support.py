import json
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase

from station.air.service import serve_air
from station.archive.service import serve_archive
from station.db import Problem
from station.http import request_json
from station.monitor.service import serve_monitor
from station.program.service import serve_program


class RunningService:
    def __init__(self, server):
        self.server = server
        self.url = server.url
        self.port = server.server_port
        self.thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        self.thread.start()
        self.stopped = False

    def stop(self):
        if not self.stopped:
            self.server.shutdown()
            self.thread.join(timeout=5)
            self.server.server_close()
            if self.thread.is_alive():
                raise RuntimeError('local service failed to stop')
            self.stopped = True

    def get(self, path):
        return request_json(self.url, path)

    def post(self, path, body):
        return request_json(self.url, path, body)


class Rehearsal:
    def __init__(self, *, monitor_handler=None):
        self.monitor_options = {} if monitor_handler is None else {'handler': monitor_handler}

    def __enter__(self):
        with ExitStack() as opening:
            self.cleanup = opening
            root = Path(opening.enter_context(TemporaryDirectory(prefix='station-rehearsal-')))
            self.program_db = root / 'program.sqlite'
            self.air_db = root / 'air.sqlite'
            self.monitor_db = root / 'monitor.sqlite'
            self.archive_db = root / 'archive.sqlite'
            self.program = self._start(serve_program(self.program_db))
            self.air = self._start(serve_air(self.air_db, self.program.url))
            self.monitor = self._start(serve_monitor(self.monitor_db, self.program.url, **self.monitor_options))
            self.archive = self._start(self._new_archive())
            self.cleanup = opening.pop_all()
        return self

    def __exit__(self, *error):
        return self.cleanup.__exit__(*error)

    def _start(self, server):
        running = RunningService(server)
        self.cleanup.callback(running.stop)
        return running

    def _new_archive(self):
        return serve_archive(self.archive_db, self.program_db, self.air_db, self.monitor_db)

    def reopen_program(self):
        port = self.program.port
        self.program.stop()
        self.program = self._start(serve_program(self.program_db, port))

    def reopen_air(self):
        self.air.stop()
        self.air = self._start(serve_air(self.air_db, self.program.url))

    def reopen_monitor(self):
        self.monitor.stop()
        self.monitor = self._start(serve_monitor(self.monitor_db, self.program.url))

    def reopen_archive(self):
        self.archive.stop()
        self.archive = self._start(self._new_archive())

    def record(self, track, source_id, first_beat, samples):
        return self.program.post('/source-blocks', dict(track=track, source_id=source_id,
                                                       first_beat=first_beat, samples=samples))

    def revision(self, revision_id, tracks, first_beat, last_beat, mutes=()):
        return self.program.post('/arrangements', dict(arrangement_id='evening', revision_id=revision_id,
                                                       tracks=tracks, first_beat=first_beat,
                                                       last_beat=last_beat, mutes=mutes))

    def proof(self, revision_id):
        return self.program.post('/proofs', {'revision_id': revision_id})['beats']

    def release(self, revision_id='rev1', request_id='release1'):
        return self.program.post('/releases', dict(revision_id=revision_id,
                                                  request_id=request_id))['release_id']

    def prepare_guest(self, samples):
        self.program.post('/tracks', {'track': 'G'})
        self.record('G', 'guest', 1, samples)
        self.revision('rev1', ['G'], 1, len(samples))
        return self.release()

    def load_air(self, release_id, run_id='show'):
        return self.air.post('/air-loads', dict(run_id=run_id, release_id=release_id))

    def air_play(self, beat, request_id, run_id='show'):
        return self.air.post('/air-plays', dict(run_id=run_id, beat=beat, request_id=request_id))

    def load_monitor(self, release_id, beats, seat_id='host'):
        self.monitor.post('/monitor-seats', {'seat_id': seat_id})
        return [self.monitor.post('/monitor-loads', dict(seat_id=seat_id, release_id=release_id,
                                                        beat=beat))['load_id'] for beat in beats]

    def monitor_play(self, load_id, request_id, seat_id='host'):
        return self.monitor.post('/monitor-plays', dict(seat_id=seat_id, load_id=load_id,
                                                       request_id=request_id))

    def closeout(self, request_id='close', run_id='show'):
        return self.archive.post('/closeouts', dict(run_id=run_id, request_id=request_id))['report_id']


class StationCase(TestCase):
    def setUp(self):
        self.station = self.enterContext(Rehearsal())

    @contextmanager
    def expect_problem(self, status, code, **details):
        with self.assertRaises(Problem) as caught:
            yield
        error = caught.exception
        self.assertEqual(error.status, status, error.payload)
        self.assertEqual(error.payload['error'], code)
        for key, expected in details.items():
            self.assertEqual(error.payload[key], expected)


def origin_ids(beat):
    return [origin['source_id'] for origin in beat['origins']]


def emit_scenario(case_id, inputs, expected, actual, downstream_expected, downstream_actual, paths, oracle):
    event = dict(case_id=case_id, input=inputs, expected=expected, actual=actual,
                 downstream_expected=downstream_expected, downstream_actual=downstream_actual,
                 code_paths=paths, oracle=oracle)
    print('POINTWISE_SCENARIO ' + json.dumps(event, ensure_ascii=False, sort_keys=True))
