from station.db import Problem, transaction
from station.monitor.gain import apply_monitor_gain, next_monitor_gain
from station.monitor.load import read_monitor_load
from station.monitor.receipts import MonitorReceipt, find_monitor_receipt, record_monitor_receipt
from station.monitor.seats import advance_monitor_state, read_monitor_state


def play_monitor_beat(connection, seat_id, load_id, request_id):
    with transaction(connection):
        previous = find_monitor_receipt(connection, request_id)
        if previous is not None:
            if (previous.seat_id, previous.load_id) != (seat_id, load_id):
                raise Problem(409, 'monitor_request_conflict', request_id=request_id)
            return previous
        loaded = read_monitor_load(connection, load_id)
        if loaded.seat_id != seat_id:
            raise Problem(409, 'monitor_load_seat_conflict', load_id=load_id)
        state = read_monitor_state(connection, seat_id, loaded.release_id)
        if loaded.beat != state.next_beat:
            raise Problem(409, 'monitor_beat_out_of_order', next_beat=state.next_beat)
        input_sample = loaded.sample
        output_sample = apply_monitor_gain(input_sample, state.gain_divisor)
        receipt = MonitorReceipt(request_id, seat_id, load_id, loaded.release_id, loaded.beat,
                                 output_sample, loaded.origins)
        record_monitor_receipt(connection, receipt)
        advance_monitor_state(connection, state, loaded.beat, loaded.last_beat,
                              next_monitor_gain(input_sample))
        return receipt
