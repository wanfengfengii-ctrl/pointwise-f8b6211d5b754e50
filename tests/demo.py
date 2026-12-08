import json
from pathlib import Path

from tests.support import Rehearsal, origin_ids


def main():
    sample_path = Path(__file__).resolve().parents[1] / 'samples' / 'evening.json'
    fixture = json.loads(sample_path.read_text(encoding='utf-8'))
    with Rehearsal() as station:
        for track in fixture['tracks']:
            station.program.post('/tracks', {'track': track})
        for block in fixture['blocks']:
            station.program.post('/source-blocks', block)
        revision = station.program.post('/arrangements', fixture['revision'])
        preview = station.proof(revision['revision_id'])
        release_id = station.release(revision['revision_id'], 'evening-release')
        station.load_air(release_id)
        beats = [beat['beat'] for beat in preview]
        loads = station.load_monitor(release_id, beats)
        station.program.stop()
        air = [station.air_play(beat, f'air-{beat}') for beat in beats]
        heard = [station.monitor_play(load, f'monitor-{beat}')
                 for load, beat in zip(loads, beats, strict=True)]
        station.reopen_program()
        report_id = station.closeout('evening-close')
        station.reopen_archive()
        report = station.archive.get(f'/reports/{report_id}')
        uses = station.archive.get(f'/reports/{report_id}/origins/guest-line')['uses']
        aired_values = [receipt['sample'] for receipt in air]
        heard_values = [receipt['sample'] for receipt in heard]
        positions = [[item['beat'], item['offset']] for item in uses]
        assert [beat['sample'] for beat in preview] == [100, 60, -91]
        assert aired_values == [100, 60, -91]
        assert heard_values == [100, 30, -91]
        assert origin_ids(air[0]) == ['host-one', 'host-two', 'guest-line']
        assert report['public_receipts'] == air and report['monitor_receipts'] == heard
        assert positions == [[1, 0], [2, 1], [3, 2]]
        print(json.dumps({'release_id': release_id, 'report_id': report_id, 'beats': beats,
                          'public_samples': aired_values, 'monitor_samples': heard_values,
                          'guest_beat_and_offset': positions}, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()
