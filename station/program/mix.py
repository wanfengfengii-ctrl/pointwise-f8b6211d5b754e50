from dataclasses import dataclass
from typing import Iterable

from station.sources.readback import RecordedSample


@dataclass(frozen=True)
class OriginRef:
    source_id: str
    track: str
    beat: int
    offset: int


def origins_from_dicts(items):
    return tuple(OriginRef(**item) for item in items)


@dataclass(frozen=True)
class PublicBeat:
    beat: int
    sample: int
    origins: tuple[OriginRef, ...]

    @classmethod
    def from_dict(cls, payload):
        return cls(payload['beat'], payload['sample'], origins_from_dicts(payload['origins']))


def clamp_public_sample(sample):
    return min(100, max(-100, sample))


def mix_public_beat(beat: int, samples: Iterable[RecordedSample]) -> PublicBeat:
    total = 0
    origins = []
    for item in samples:
        total += item.sample
        origins.append(OriginRef(item.source_id, item.track, item.beat, item.offset))
    return PublicBeat(beat, clamp_public_sample(total), tuple(origins))
