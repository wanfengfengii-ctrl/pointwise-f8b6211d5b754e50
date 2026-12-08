from station.sources.readback import RecordedSample


def find_missing_source_beats(
    required: tuple[tuple[str, int], ...],
    recorded: dict[tuple[str, int], RecordedSample],
) -> list[dict[str, str | int]]:
    return [{'track': track, 'beat': beat}
            for track, beat in required if (track, beat) not in recorded]
