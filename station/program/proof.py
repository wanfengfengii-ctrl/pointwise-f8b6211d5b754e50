from dataclasses import dataclass

from station.db import Problem
from station.program.arrangement import active_tracks_at
from station.program.mix import PublicBeat, mix_public_beat
from station.sources.coverage import find_missing_source_beats
from station.sources.readback import read_source_samples


class MissingRequiredSamples(Problem):
    def __init__(self, missing):
        super().__init__(409, 'missing_required_samples', missing=missing)


@dataclass(frozen=True)
class ProofResult:
    revision_id: str
    beats: tuple[PublicBeat, ...]


def proof(connection, revision):
    active = tuple((beat, active_tracks_at(revision, beat))
                   for beat in range(revision.first_beat, revision.last_beat + 1))
    required = tuple((track, beat) for beat, tracks in active for track in tracks)
    recorded = read_source_samples(connection, required)
    missing = find_missing_source_beats(required, recorded)
    if missing:
        raise MissingRequiredSamples(missing)
    beats = tuple(mix_public_beat(beat, (recorded[track, beat] for track in tracks))
                  for beat, tracks in active)
    return ProofResult(revision.revision_id, beats)
