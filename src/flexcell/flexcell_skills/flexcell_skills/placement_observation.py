"""Numerical preconditions for simulated PLACE and VERIFY evidence.

A distance comparison is meaningful only for finite inputs. In particular,
NaN > tolerance is false and must not turn an invalid drop into success.
"""
import math


def finite_number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _components(values, length):
    return (isinstance(values, (tuple, list)) and len(values) == length
            and all(finite_number(value) for value in values))


def valid_position(position):
    return _components(position, 3)


def valid_sample(sample):
    if not isinstance(sample, (tuple, list)) or len(sample) != 2:
        return False
    position, quaternion = sample
    if not valid_position(position) or not _components(quaternion, 4):
        return False
    norm = math.hypot(*quaternion)
    return 0.0 < norm < math.inf
