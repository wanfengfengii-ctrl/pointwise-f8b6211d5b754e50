from station.air.load import read_air_run, read_loaded_air_beat
from station.air.position import advance_air_position, require_next_air_beat
from station.air.receipts import AirReceipt, find_air_receipt, record_air_receipt
from station.db import Problem, transaction


def play_air_beat(connection, run_id, beat, request_id):
    with transaction(connection):
        previous = find_air_receipt(connection, request_id)
        if previous is not None:
            if (previous.run_id, previous.beat) != (run_id, beat):
                raise Problem(409, 'air_request_conflict', request_id=request_id)
            return previous
        require_next_air_beat(connection, run_id, beat)
        run = read_air_run(connection, run_id)
        loaded = read_loaded_air_beat(run, beat)
        receipt = AirReceipt(request_id, run_id, run.release.release_id, beat,
                             loaded.sample, loaded.origins)
        record_air_receipt(connection, receipt)
        advance_air_position(connection, run_id, beat, run.release.last_beat)
        return receipt
