from tests.support import StationCase, emit_scenario, origin_ids


class ArchiveTests(StationCase):
    def test_early_close_then_read_frozen_report_after_reopen(self):
        station = self.station
        release_id = station.prepare_guest([11, -4])
        station.load_air(release_id)
        first = station.air_play(1, 'air-1')
        with self.expect_problem(409, 'incomplete_public_playback', missing=[2]):
            station.closeout()
        with self.expect_problem(404, 'unknown_report'):
            station.archive.get('/reports/close')
        second = station.air_play(2, 'air-2')
        report_id = station.closeout()
        signed = station.archive.get(f'/reports/{report_id}')
        self.assertEqual(signed['public_receipts'], [first, second])
        self.assertEqual([item['sample'] for item in signed['public_receipts']], [11, -4])
        self.assertEqual([origin_ids(item) for item in signed['public_receipts']], [['guest'], ['guest']])
        self.assertEqual(signed['monitor_receipts'], [])
        station.reopen_archive()
        self.assertEqual(station.archive.get(f'/reports/{report_id}'), signed)

    def test_monitor_receipts_cannot_fill_public_gap(self):
        station = self.station
        release_id = station.prepare_guest([91, 61])
        station.load_air(release_id)
        loads = station.load_monitor(release_id, (1, 2))
        heard = [station.monitor_play(load, f'monitor-{beat}') for beat, load in enumerate(loads, 1)]
        station.air_play(1, 'air-1')
        with self.expect_problem(409, 'incomplete_public_playback', missing=[2]):
            station.closeout()
        station.air_play(2, 'air-2')
        report_id = station.closeout()
        report = station.archive.get(f'/reports/{report_id}')
        self.assertEqual([item['sample'] for item in report['public_receipts']], [91, 61])
        self.assertEqual(report['monitor_receipts'], heard)
        self.assertEqual([item['sample'] for item in heard], [91, 30])

    def test_archive_finds_all_offsets_for_one_source(self):
        station = self.station
        release_id = station.prepare_guest([11, -4])
        station.load_air(release_id)
        played = [station.air_play(1, 'air-1'), station.air_play(2, 'air-2')]
        report_id = station.closeout()
        station.reopen_archive()
        uses = station.archive.get(f'/reports/{report_id}/origins/guest')['uses']
        expected = [{'beat': 1, 'offset': 0, 'source_sample': 11},
                    {'beat': 2, 'offset': 1, 'source_sample': -4}]
        actual = [{key: use[key] for key in ('beat', 'offset', 'source_sample')} for use in uses]
        self.assertEqual(actual, expected)
        self.assertEqual([use['request_id'] for use in uses], ['air-1', 'air-2'])
        for use in uses:
            self.assertEqual((use['source_id'], use['track']), ('guest', 'G'))
        self.assertEqual(station.archive.get(f'/reports/{report_id}/origins/absent'), {'uses': []})
        self.assertEqual([item['sample'] for item in played], [11, -4])
        emit_scenario('v8.multi_beat_origin', {'source_id': 'guest', 'first_beat': 1, 'samples': [11, -4]},
                      [11, -4], [item['sample'] for item in played], expected, actual,
                      ['station/sources/readback.py', 'station/archive/provenance.py', 'station/archive/readback.py'],
                      'One recorded block begins at beat 1. Beat minus 1 gives the two original offsets.')

    def test_report_captures_only_already_committed_monitor_receipts_for_release(self):
        station = self.station
        release_id = station.prepare_guest([90, 60])
        station.revision('rev2', ['G'], 1, 2, [{'track': 'G', 'first_beat': 1, 'last_beat': 1}])
        other_release = station.release('rev2', 'release2')
        station.load_air(release_id)
        left = station.load_monitor(release_id, (1, 2), 'left')
        right = station.load_monitor(release_id, (1,), 'right')[0]
        other = station.load_monitor(other_release, (1,), 'left')[0]
        right_first = station.monitor_play(right, 'right-1', 'right')
        self.assertEqual(station.monitor_play(other, 'other-1', 'left')['sample'], 0)
        left_first = station.monitor_play(left[0], 'left-1', 'left')
        station.air_play(1, 'air-1')
        station.air_play(2, 'air-2')
        report_id = station.closeout()
        report = station.archive.get(f'/reports/{report_id}')
        self.assertEqual(report['monitor_receipts'], [right_first, left_first])
        self.assertEqual(station.monitor_play(left[1], 'left-2', 'left')['sample'], 30)
        station.reopen_archive()
        self.assertEqual(station.archive.get(f'/reports/{report_id}'), report)

    def test_closeout_replay_preserves_report_and_rejects_different_run(self):
        station = self.station
        release_id = station.prepare_guest([24])
        station.load_air(release_id)
        station.load_air(release_id, 'other')
        station.air_play(1, 'air-1')
        station.air_play(1, 'other-air-1', 'other')
        report_id = station.closeout()
        before = station.archive.get(f'/reports/{report_id}')
        station.reopen_archive()
        self.assertEqual(station.closeout(), report_id)
        self.assertEqual(station.archive.get(f'/reports/{report_id}'), before)
        with self.expect_problem(409, 'closeout_request_conflict'):
            station.closeout(run_id='other')
        with self.expect_problem(409, 'air_run_already_closed', report_id=report_id):
            station.closeout(request_id='second-close')
        with self.expect_problem(404, 'unknown_report'):
            station.archive.get('/reports/unknown')
