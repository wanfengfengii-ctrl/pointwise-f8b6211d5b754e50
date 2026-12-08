from station.air.load import AirRun
from station.air.receipts import AirReceipt
from station.db import Problem


class IncompletePublicPlayback(Problem):
    def __init__(self, run_id, missing):
        super().__init__(409, 'incomplete_public_playback', run_id=run_id, missing=missing)


def require_public_coverage(run: AirRun, receipts: tuple[AirReceipt, ...]):
    expected = [beat.beat for beat in run.release.beats]
    recorded = [receipt.beat for receipt in receipts]
    present = set(recorded)
    missing = [beat for beat in expected if beat not in present]
    if missing:
        raise IncompletePublicPlayback(run.run_id, missing)
    if recorded != expected or any(
        receipt.run_id != run.run_id or receipt.release_id != run.release.release_id
        for receipt in receipts
    ):
        raise Problem(409, 'public_playback_mismatch', run_id=run.run_id)
