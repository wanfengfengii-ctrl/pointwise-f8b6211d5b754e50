from tests.support import StationCase, emit_scenario, origin_ids


class ProgramTests(StationCase):
    def _record_three(self, values):
        for track, value in zip(('M1', 'M2', 'G'), values, strict=True):
            self.station.program.post('/tracks', {'track': track})
            self.station.record(track, track.lower(), 1, [value])
        self.station.revision('rev1', ['M1', 'M2', 'G'], 1, 1)

    def test_public_clip_preserves_origin_order(self):
        station = self.station
        self._record_three([60, 20, 30])
        preview = station.proof('rev1')[0]
        release_id = station.release()
        frozen = station.program.get(f'/releases/{release_id}')['beats'][0]
        expected = {'sample': 100, 'origins': ['m1', 'm2', 'g']}
        actual = {'sample': preview['sample'], 'origins': origin_ids(preview)}
        downstream = {'sample': frozen['sample'], 'origins': origin_ids(frozen)}
        self.assertEqual(actual, expected)
        self.assertEqual(downstream, expected)
        self.assertEqual(preview, frozen)
        emit_scenario('v1', [60, 20, 30], expected, actual, expected, downstream,
                      ['station/program/mix.py', 'station/program/releases.py'],
                      'Manual sum 110, clipped once to 100. All three active sources contribute.')

    def test_mixed_sign_is_clipped_after_full_sum(self):
        station = self.station
        values = [90, 30, -60]
        self._record_three(values)
        preview = station.proof('rev1')[0]
        release_id = station.release()
        frozen = station.program.get(f'/releases/{release_id}/beats/1')['beat']
        station.load_air(release_id)
        receipt = station.air_play(1, 'first')
        expected = {'sample': 60, 'origins': ['m1', 'm2', 'g']}
        self.assertEqual(frozen, preview)
        actual = {'sample': preview['sample'], 'origins': origin_ids(preview)}
        aired = {'sample': receipt['sample'], 'origins': origin_ids(receipt)}
        self.assertEqual(actual, expected)
        self.assertEqual(aired, expected)
        emit_scenario('v1.mixed_sign', values, expected, actual, expected, aired,
                      ['station/program/mix.py', 'station/program/releases.py', 'station/air/playback.py'],
                      '90 plus 30 minus 60 gives 60 before the single final clamp.')

    def test_missing_beat_blocks_release_until_recorded_zero(self):
        station = self.station
        station.program.post('/tracks', {'track': 'G'})
        station.record('G', 'g1', 1, [11])
        station.revision('rev1', ['G'], 1, 2)
        missing = [{'track': 'G', 'beat': 2}]
        with self.expect_problem(409, 'missing_required_samples', missing=missing):
            station.proof('rev1')
        with self.expect_problem(409, 'missing_required_samples', missing=missing):
            station.release()
        with self.expect_problem(404, 'unknown_release'):
            station.program.get('/releases/release1')
        station.record('G', 'g2', 2, [0])
        edition = station.program.get(f'/releases/{station.release()}')
        self.assertEqual([beat['sample'] for beat in edition['beats']], [11, 0])
        self.assertEqual(origin_ids(edition['beats'][1]), ['g2'])

    def test_conflicting_block_has_no_partial_coverage(self):
        station = self.station
        station.program.post('/tracks', {'track': 'G'})
        station.record('G', 'existing', 2, [9])
        station.revision('rev1', ['G'], 1, 2)
        with self.expect_problem(409, 'recording_overlap', track='G', beat=2):
            station.record('G', 'trial', 1, [7, 8])
        with self.expect_problem(404, 'unknown_source'):
            station.program.get('/source-blocks/trial')
        with self.expect_problem(409, 'missing_required_samples', missing=[{'track': 'G', 'beat': 1}]):
            station.proof('rev1')
        station.record('G', 'trial', 1, [0])
        edition = station.program.get(f'/releases/{station.release()}')
        self.assertEqual([beat['sample'] for beat in edition['beats']], [0, 9])
        self.assertEqual([origin_ids(beat) for beat in edition['beats']], [['trial'], ['existing']])

    def test_explicit_mute_and_recorded_zero_have_distinct_origins(self):
        station = self.station
        station.program.post('/tracks', {'track': 'G'})
        station.record('G', 'g2', 2, [9])
        station.revision('rev1', ['G'], 1, 2)
        with self.expect_problem(409, 'missing_required_samples', missing=[{'track': 'G', 'beat': 1}]):
            station.proof('rev1')
        station.revision('muted', ['G'], 1, 2, [{'track': 'G', 'first_beat': 1, 'last_beat': 1}])
        muted_id = station.release('muted', 'release-muted')
        muted = station.program.get(f'/releases/{muted_id}/beats/1')['beat']
        self.assertEqual(muted, {'beat': 1, 'sample': 0, 'origins': []})
        station.record('G', 'g1', 1, [0])
        active_id = station.release()
        active = station.program.get(f'/releases/{active_id}/beats/1')['beat']
        self.assertEqual(active['sample'], 0)
        self.assertEqual(origin_ids(active), ['g1'])
        self.assertEqual(station.program.get(f'/releases/{muted_id}/beats/1')['beat'], muted)

    def test_ingest_replay_preserves_original_block(self):
        station = self.station
        station.program.post('/tracks', {'track': 'G'})
        accepted = station.record('G', 'g', 4, [0, -3])
        station.reopen_program()
        self.assertEqual(station.record('G', 'g', 4, [0, -3]), accepted)
        with self.expect_problem(409, 'source_id_conflict', source_id='g'):
            station.record('G', 'g', 5, [0, -3])
        self.assertEqual(accepted['receipt'], dict(source_id='g', track='G', first_beat=4,
                                                  last_beat=5, sample_count=2))
        self.assertEqual(station.program.get('/source-blocks/g'), accepted['block'])
        station.revision('rev1', ['G'], 4, 5)
        beats = station.proof('rev1')
        self.assertEqual([beat['sample'] for beat in beats], [0, -3])
        self.assertEqual([beat['origins'][0]['offset'] for beat in beats], [0, 1])

    def test_release_and_user_revision_survive_reinitialization(self):
        station = self.station
        self._record_three([60, 20, 30])
        release_id = station.release()
        original = station.program.get(f'/releases/{release_id}')
        amended = station.revision('rev2', ['M1', 'M2', 'G'], 1, 1,
                                   [{'track': 'M1', 'first_beat': 1, 'last_beat': 1}])
        station.reopen_program()
        self.assertEqual(station.program.get('/arrangements/rev2'), amended)
        self.assertEqual(station.release(), release_id)
        with self.expect_problem(409, 'release_request_conflict'):
            station.release('rev2')
        reread = station.program.get(f'/releases/{release_id}')
        self.assertEqual(reread, original)
        self.assertEqual(reread['beats'][0]['sample'], 100)
        self.assertEqual(origin_ids(reread['beats'][0]), ['m1', 'm2', 'g'])
        alternate_id = station.release('rev2', 'release2')
        alternate = station.program.get(f'/releases/{alternate_id}')['beats'][0]
        self.assertEqual((alternate['sample'], origin_ids(alternate)), (50, ['m2', 'g']))
