from station.program.mix import clamp_public_sample


INITIAL_GAIN = 1
GAIN_THRESHOLD = 70


def apply_monitor_gain(sample, gain_divisor):
    magnitude = abs(sample) // gain_divisor
    adjusted = -magnitude if sample < 0 else magnitude
    return clamp_public_sample(adjusted)


def next_monitor_gain(input_sample):
    return 2 if abs(input_sample) > GAIN_THRESHOLD else INITIAL_GAIN
