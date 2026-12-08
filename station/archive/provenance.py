from dataclasses import dataclass

from station.air.load import AirRun
from station.air.receipts import AirReceipt
from station.db import Problem
from station.sources.readback import read_source_origin


@dataclass(frozen=True)
class OriginUse:
    source_id: str
    track: str
    beat: int
    offset: int
    source_sample: int
    request_id: str


def verify_air_origins(connection, run: AirRun, receipts: tuple[AirReceipt, ...]):
    uses = []
    for frozen, receipt in zip(run.release.beats, receipts, strict=True):
        if (receipt.sample, receipt.origins) != (frozen.sample, frozen.origins):
            raise Problem(409, 'public_origin_mismatch', beat=receipt.beat)
        for origin in receipt.origins:
            recorded = read_source_origin(connection, origin.source_id, origin.track, receipt.beat)
            if recorded is None or origin.beat != receipt.beat or recorded.offset != origin.offset:
                raise Problem(409, 'unverified_source_origin', source_id=origin.source_id, beat=receipt.beat)
            uses.append(OriginUse(recorded.source_id, recorded.track, recorded.beat, recorded.offset,
                                  recorded.sample, receipt.request_id))
    return tuple(uses)
