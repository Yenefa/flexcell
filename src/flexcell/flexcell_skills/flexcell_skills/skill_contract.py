"""Executor-side checks on *declared* skill successes (issue #20).

This is the consumer boundary, independent of producer-side measurement checks.
A valid typed non-success still follows normal task recovery. A contradictory
success returns a diagnostic for ERR_SKILL_CONTRACT_VIOLATION; never let a NaN
comparison, malformed marker, or inconsistent scalar error certify a motion.

Native positions use ROS Pose.position.{x,y,z}. Task goals are numeric triples.
The marker-only API remains available for old callers with no commanded pose.
"""

import math

from flexcell_skills.contracts.error_codes import STATUS_SUCCESS

_MISSING = object()
# Allows last-bit differences in distance calculation and canonical 1e-9 rounding.
# This is NOT added to the configured task tolerance.
_ERROR_CONSISTENCY_M = 1e-9


def _finite(value):
    if type(value) not in (float, int):  # also reject bool and numeric strings
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _point(pose):
    p = getattr(pose, 'position', None)
    values = tuple(getattr(p, axis, None) for axis in 'xyz')
    return values if all(map(_finite, values)) else None


def _declared(result, marker):
    """Return (inspect measurements, diagnostic). Legacy mocks lack metadata."""
    outcome = getattr(result, 'outcome', None)
    if type(outcome) is not int:
        return False, 'missing or invalid outcome'
    if outcome != 0:
        return False, None
    if getattr(result, marker, None) is not True:
        return False, 'declared success but %s is not true (phantom success)' % marker
    for name, expected in (('error_code', 0), ('status', STATUS_SUCCESS)):
        got = getattr(result, name, _MISSING)
        if got is not _MISSING and (type(got) is not int or got != expected):
            return False, 'declared success contradicts %s' % name
    return True, None


def _distance(pose, field, target, tolerance):
    """Return (distance or None, diagnostic or None); no extrapolated targets."""
    bound = target is not None or tolerance is not None
    if not bound and pose is _MISSING:
        return None, None
    point = _point(pose)
    if point is None:
        return None, 'declared success but %s has no finite XYZ measurement' % field
    if not bound:
        return None, None
    if (type(target) not in (list, tuple) or len(target) != 3
            or not all(map(_finite, target))):
        return None, 'missing or invalid commanded XYZ'
    if not _finite(tolerance) or tolerance <= 0:
        return None, 'tolerance must be finite and positive'
    distance = math.dist(point, target)
    if not math.isfinite(distance):
        return None, 'non-finite distance from commanded XYZ'
    return distance, None


def check_pick(result):
    """Require the grasp marker and reject any non-finite pose supplied."""
    inspect, violation = _declared(result, 'grasp_attached')
    if not inspect:
        return violation
    for field in ('object_pose_before', 'object_pose_after'):
        pose = getattr(result, field, _MISSING)
        if pose is not _MISSING and _point(pose) is None:
            return 'declared success but %s has no finite XYZ measurement' % field
    return None


def check_place(result, place_position=None, tolerance_m=None):
    """Require confirmed release and validate the drop against the task goal."""
    inspect, violation = _declared(result, 'released')
    if not inspect:
        return violation
    distance, violation = _distance(getattr(result, 'object_pose_after', _MISSING),
                                    'object_pose_after', place_position, tolerance_m)
    if violation:
        return violation
    if distance is not None and distance > tolerance_m:
        return ('declared SUCCEEDED but object_pose_after settled %.9gm '
                'from the commanded place pose (tolerance %.9gm)' % (distance, tolerance_m))
    return None


def check_verify(result, *, expected_position=None, tolerance_m=None):
    """Check actual XYZ, the reported error, and the verifier's own verdict.

    The live executor always supplies the commanded XYZ and tolerance. Callers
    without these values can check metadata, but cannot certify geometric fit.
    """
    inspect, violation = _declared(result, 'has_measured_pose')
    if not inspect:
        return violation
    verified = getattr(result, 'verified', _MISSING)
    if (expected_position is not None or verified is not _MISSING) and verified is not True:
        return 'declared VERIFIED but verified is not true'
    reported = getattr(result, 'position_error_m', None)
    if not _finite(reported) or reported < 0:
        return 'position_error_m must be finite and nonnegative'
    distance, violation = _distance(getattr(result, 'measured_pose', _MISSING),
                                    'measured_pose', expected_position, tolerance_m)
    if violation:
        return violation
    if distance is not None:
        if reported > tolerance_m or distance > tolerance_m:
            return 'verification error exceeds tolerance (measured %.9gm, reported %.9gm, cap %.9gm)' % (
                distance, reported, tolerance_m)
        if not math.isclose(distance, reported, rel_tol=0., abs_tol=_ERROR_CONSISTENCY_M):
            return 'position_error_m contradicts measured_pose (%.9gm vs %.9gm)' % (
                reported, distance)
    return None
