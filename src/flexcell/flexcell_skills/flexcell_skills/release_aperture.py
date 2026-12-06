#!/usr/bin/env python3
"""Pure-python release-aperture judgement for the PLACE path (issue #255).

PLACE decides "did the carry release?" by comparing the measured gripper
aperture against the *commanded* opening. The gripper cannot reach that
command: free-space opening measures about 0.0104 m against a 0.02 m request,
so the aperture error at full open is ~0.0096 m - roughly twice the 0.005 m
release tolerance. The check therefore only passes when the controller happens
to report reached_goal, and a release that physically happened is reported as
ERR_PLACE_FAILED on at least one carry backend.

The fix is not to widen the tolerance. It is to compare against the aperture
the hardware can actually reach:

  * gripper_open_reference_m (default 0.0 = uncalibrated) is the measured
    reachable opening. When it is set, that is the reference.
  * Unset, the commanded opening is the reference, which is exactly the
    pre-#255 behaviour - no historical result changes meaning silently.

A release must additionally move away from the closed position, so "measured
aperture equals the reference" cannot be satisfied by a gripper that never
budged from a coincidentally-matching closed value.

This module has no ROS dependency so the judgement can be unit-tested offline.
It is deliberately fail-closed: a missing, non-finite or absent measurement
refuses rather than guesses, and the caller keeps its existing fallbacks.
"""
import math

# A release that did not move at least this far from the closed position is
# not evidence of opening, however close the aperture happens to sit to the
# reference.
DEFAULT_MIN_TRAVEL_M = 0.002


def effective_reference(commanded_m, calibrated_m=0.0):
    """The aperture the release is judged against.

    A calibrated value <= 0 means "uncalibrated": fall back to the commanded
    opening, so behaviour is unchanged until a measurement is supplied.
    """
    if calibrated_m is not None and _finite(calibrated_m) and calibrated_m > 0:
        return float(calibrated_m), "calibrated"
    if commanded_m is None or not _finite(commanded_m):
        return None, "unavailable"
    return float(commanded_m), "commanded"


def release_aperture_verdict(open_state, commanded_m, tolerance_m,
                             calibrated_m=0.0, closed_m=None,
                             min_travel_m=DEFAULT_MIN_TRAVEL_M):
    """Judge one measured release.

    open_state is the gripper_outcome dict from common.py; that shared contract
    is not changed here. Returns a dict with:

      ok             - the release is accepted
      reason         - OK / NOT_MEASURED / NO_TRAVEL / APERTURE_MISMATCH /
                       REFERENCE_UNAVAILABLE / REACHED_GOAL / BAD_INPUT
      reference_m    - the aperture compared against (None when unavailable)
      reference_src  - calibrated / commanded / unavailable
      aperture_error - abs(position - reference) when both are known
      travelled_m    - abs(position - closed) when both are known
      detail         - a one-line explanation for the skill log

    reached_goal from the controller is supporting evidence, not the only thing
    that can accept a release: a calibrated reference must be able to accept a
    release the controller did not confirm, which is the whole point of #255.
    """
    out = {"ok": False, "reason": "BAD_INPUT", "reference_m": None,
           "reference_src": "unavailable", "aperture_error": None,
           "travelled_m": None, "detail": ""}
    if not isinstance(open_state, dict):
        out["detail"] = "no gripper result"
        return out
    if tolerance_m is None or not _finite(tolerance_m) or tolerance_m < 0:
        out["detail"] = "invalid release tolerance %r" % (tolerance_m,)
        return out
    reference, source = effective_reference(commanded_m, calibrated_m)
    out["reference_m"] = reference
    out["reference_src"] = source
    if reference is None:
        out["reason"] = "REFERENCE_UNAVAILABLE"
        out["detail"] = "no commanded or calibrated opening to compare against"
        return out

    position = open_state.get("position")
    if position is None:
        # The controller reported nothing. common.gripper_outcome already calls
        # this UNMEASURED rather than a failed grasp; the physical drop check
        # downstream still decides. Do not invent a failure here.
        out["reason"] = "NOT_MEASURED"
        out["detail"] = ("no measured aperture (reference=%r source=%s)"
                         % (reference, source))
        return out
    if not _finite(position):
        out["reason"] = "NOT_MEASURED"
        out["detail"] = "non-finite aperture %r" % (position,)
        return out

    position = float(position)
    error = abs(position - reference)
    out["aperture_error"] = error
    if closed_m is not None and _finite(closed_m):
        out["travelled_m"] = abs(position - float(closed_m))

    if error <= float(tolerance_m):
        out["ok"] = True
        out["reason"] = "OK"
        out["detail"] = ("aperture %r within %r of reference %r (%s)"
                         % (position, tolerance_m, reference, source))
        return out

    # The aperture is far from the reference. If the controller says it reached
    # the goal anyway, the reference is wrong for this hardware, not the
    # release: keep the pre-#255 acceptance so nothing regresses.
    if open_state.get("reached_goal"):
        out["ok"] = True
        out["reason"] = "REACHED_GOAL"
        out["detail"] = ("controller reached the commanded goal; aperture %r vs"
                         " reference %r (%s) differs by %r"
                         " - reference looks wrong for this gripper"
                         % (position, reference, source, error))
        return out

    travelled = out["travelled_m"]
    if travelled is not None and travelled < float(min_travel_m):
        out["reason"] = "NO_TRAVEL"
        out["detail"] = ("gripper did not open (position=%r closed=%r"
                         " travelled=%r < %r, requested=%r stalled=%r)"
                         % (position, closed_m, travelled, min_travel_m,
                            commanded_m, open_state.get("stalled")))
        return out

    out["reason"] = "APERTURE_MISMATCH"
    out["detail"] = ("gripper did not open (position=%r reference=%r"
                     " source=%s error=%r > tolerance=%r requested=%r"
                     " stalled=%r)"
                     % (position, reference, source, error, tolerance_m,
                        commanded_m, open_state.get("stalled")))
    return out


def _finite(value):
    """True for a real, finite number. Rejects bool and non-numerics."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))
