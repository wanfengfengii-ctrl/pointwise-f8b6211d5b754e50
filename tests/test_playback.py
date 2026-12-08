import json
from concurrent.futures import ThreadPoolExecutor
from http.client import RemoteDisconnected
from urllib.request import Request, urlopen

from station.monitor.service import MonitorHTTPHandler
from tests.support import Rehearsal, StationCase, emit_scenario, origin_ids


class DropFirstPlayReply(MonitorHTTPHandler):
    def send_json(self, status, payload):
        if status == 200 and self.path == '/monitor-plays' and payload.request_id == 'monitor-1':
            self.close_connection = True
            return
        super().send_json(status, payload)


class PlaybackTests(StationCase):
    def test_public_and_monitor_play_after_program_stops(self):
        station = self.station
        release_id = station.prepare_guest([90, 60])
        station.load_air(release_id)
        first_load, second_load = station.load_monitor(release_id, (1, 2))
        station.program.stop()
        self.assertFalse(station.program.thread.is_alive())
        with self.expect_problem(503, 'service_unavailable'):
            station.program.get(f'/releases/{release_id}')
        air = station.air_play(1, 'air-1')
        monitor = station.monitor_play(first_load, 'monitor-1')
        self.assertEqual((air['sample'], monitor['sample']), (90, 90))
        self.assertEqual(origin_ids(air), ['guest'])
        self.assertEqual(origin_ids(monitor), ['guest'])
        self.assertEqual(station.air.get('/air-runs/show/position'), {'next_beat': 2})
        self.assertEqual(station.monitor.get(f'/monitor-seats/host/releases/{release_id}/position')['next_beat'], 2)
        self.assertEqual(station.air.get('/air-runs/show/receipts')['receipts'], [air])
        self.assertEqual(station.monitor.get('/monitor-seats/host/receipts')['receipts'], [monitor])
        aired_second = station.air_play(2, 'air-2')['sample']
        heard_second = station.monitor_play(second_load, 'monitor-2')['sample']
        self.assertEqual((aired_second, heard_second), (60, 30))
        emit_scenario('v4.offline_monitor', [90, 60], [90, 90], [air['sample'], monitor['sample']],
                      [60, 30], [aired_second, heard_second],
                      ['station/program/service.py', 'station/air/playback.py', 'station/monitor/load.py',
                       'station/monitor/playback.py'], 'The public pair stays 90, 60. The first monitor input halves the second.')

    def test_unknown_load_targets(self):
        station = self.station
        release_id = station.prepare_guest([11])
        with self.expect_problem(404, 'unknown_release'):
            station.load_air('absent')
        with self.expect_problem(404, 'unknown_air_run'):
            station.air.get('/air-runs/show')
        request = dict(seat_id='host', release_id=release_id, beat=1)
        with self.expect_problem(404, 'unknown_monitor_seat'):
            station.monitor.post('/monitor-loads', request)
        station.monitor.post('/monitor-seats', {'seat_id': 'host'})
        with self.expect_problem(404, 'unknown_release'):
            station.monitor.post('/monitor-loads', request | {'release_id': 'absent'})
        with self.expect_problem(404, 'unknown_release_beat'):
            station.monitor.post('/monitor-loads', request | {'beat': 2})
        with self.expect_problem(404, 'unknown_monitor_run'):
            station.monitor.get(f'/monitor-seats/host/releases/{release_id}/position')
        self.assertEqual(station.monitor.get('/monitor-seats/host/receipts'), {'receipts': []})
        self.assertEqual(station.monitor_play(station.load_monitor(release_id, (1,))[0], 'play')['sample'], 11)

    def test_public_rejects_skipping_next_beat(self):
        station = self.station
        station.load_air(station.prepare_guest([11, 22]))
        with self.expect_problem(409, 'air_beat_out_of_order', next_beat=1):
            station.air_play(2, 'too-soon')
        self.assertEqual(station.air.get('/air-runs/show/receipts'), {'receipts': []})
        self.assertEqual(station.air.get('/air-runs/show/position'), {'next_beat': 1})
        self.assertEqual(station.air_play(1, 'first')['sample'], 11)
        with self.expect_problem(409, 'air_beat_out_of_order', next_beat=2):
            station.air_play(1, 'second-id-for-first')
        self.assertEqual(station.air_play(2, 'too-soon')['sample'], 22)

    def test_public_replay_after_reopen(self):
        station = self.station
        release_id = station.prepare_guest([11, 22])
        station.load_air(release_id)
        first = station.air_play(1, 'air-1')
        station.reopen_air()
        station.load_air(release_id)
        self.assertEqual(station.air_play(1, 'air-1'), first)
        with self.expect_problem(409, 'air_request_conflict'):
            station.air_play(2, 'air-1')
        second = station.air_play(2, 'air-2')
        self.assertEqual(second['sample'], 22)
        self.assertEqual(station.air.get('/air-runs/show/receipts')['receipts'], [first, second])

    def test_monitor_does_not_advance_public(self):
        station = self.station
        release_id = station.prepare_guest([12])
        station.load_air(release_id)
        load = station.load_monitor(release_id, (1,))[0]
        self.assertEqual(station.monitor_play(load, 'monitor-1')['sample'], 12)
        self.assertEqual(station.air.get('/air-runs/show/receipts'), {'receipts': []})
        self.assertEqual(station.air.get('/air-runs/show/position'), {'next_beat': 1})
        self.assertEqual(station.air_play(1, 'air-1')['sample'], 12)

    def test_wrong_seat_keeps_both_positions(self):
        station = self.station
        release_id = station.prepare_guest([91])
        station.load_air(release_id)
        load = station.load_monitor(release_id, (1,), 'host')[0]
        other_load = station.load_monitor(release_id, (1,), 'guest')[0]
        with self.expect_problem(409, 'monitor_load_seat_conflict'):
            station.monitor_play(load, 'wrong', 'guest')
        for seat in ('host', 'guest'):
            state = station.monitor.get(f'/monitor-seats/{seat}/releases/{release_id}/position')
            self.assertEqual((state['next_beat'], state['gain_divisor']), (1, 1))
        self.assertEqual(station.monitor_play(load, 'host-1', 'host')['sample'], 91)
        self.assertEqual(station.monitor_play(other_load, 'wrong', 'guest')['sample'], 91)
        self.assertEqual(station.air.get('/air-runs/show/receipts'), {'receipts': []})

    def test_monitor_gain_uses_input_and_rounds_toward_zero(self):
        station = self.station
        release_id = station.prepare_guest([90, -91, 60, 70, 71, -3])
        loads = station.load_monitor(release_id, range(1, 7))
        with self.expect_problem(409, 'monitor_beat_out_of_order', next_beat=1):
            station.monitor_play(loads[1], 'early')
        played = [station.monitor_play(load, f'monitor-{index}')
                  for index, load in enumerate(loads, 1)]
        self.assertEqual([receipt['sample'] for receipt in played], [90, -45, 30, 70, 71, -1])
        self.assertEqual([receipt['origins'][0]['offset'] for receipt in played], list(range(6)))
        self.assertEqual(station.monitor.get('/monitor-seats/host/receipts')['receipts'], played)

    def test_concurrent_monitor_retries_share_first_receipt(self):
        station = self.station
        release_id = station.prepare_guest([91, 18])
        first, second = station.load_monitor(release_id, (1, 2))
        with ThreadPoolExecutor(max_workers=2) as executor:
            left = executor.submit(station.monitor_play, first, 'same-id')
            right = executor.submit(station.monitor_play, first, 'same-id')
            self.assertEqual(left.result(), right.result())
        self.assertEqual(station.monitor.get('/monitor-seats/host/receipts')['receipts'], [left.result()])
        self.assertEqual(station.monitor_play(second, 'next')['sample'], 9)


class LostReplyTests(StationCase):
    def setUp(self):
        self.station = self.enterContext(Rehearsal(monitor_handler=DropFirstPlayReply))

    def test_monitor_lost_reply_reopen_and_conflict(self):
        station = self.station
        release_id = station.prepare_guest([90, 60])
        first, second = station.load_monitor(release_id, (1, 2))
        station.program.stop()
        body = dict(seat_id='host', load_id=first, request_id='monitor-1')
        request = Request(station.monitor.url + '/monitor-plays', method='POST',
                          headers={'Content-Type': 'application/json'}, data=json.dumps(body).encode())
        with self.assertRaises(RemoteDisconnected):
            with urlopen(request, timeout=5) as response:
                response.read()
        before = station.monitor.get('/monitor-seats/host/receipts')['receipts']
        self.assertEqual(len(before), 1)
        self.assertEqual(before[0]['sample'], 90)
        station.reopen_monitor()
        with self.expect_problem(409, 'monitor_request_conflict'):
            station.monitor_play(second, 'monitor-1')
        first_receipt = station.monitor_play(first, 'monitor-1')
        self.assertEqual(first_receipt, before[0])
        state = station.monitor.get(f'/monitor-seats/host/releases/{release_id}/position')
        self.assertEqual((state['next_beat'], state['gain_divisor']), (2, 2))
        second_receipt = station.monitor_play(second, 'monitor-2')
        self.assertEqual(second_receipt['sample'], 30)
        receipts = station.monitor.get('/monitor-seats/host/receipts')['receipts']
        self.assertEqual(receipts, [first_receipt, second_receipt])
        emit_scenario('v7', [90, 60], 90, first_receipt['sample'], {'sample': 30, 'count': 2},
                      {'sample': second_receipt['sample'], 'count': len(receipts)},
                      ['station/monitor/playback.py', 'station/monitor/receipts.py', 'station/monitor/seats.py'],
                      '90 exceeds 70. The original receipt stays 90 and the next sample is 60 divided by 2.')
