"""Interpret the gripper action *receipt* separately from the settled joint.

The response can precede the end of motion (see scripts/RELEASE_RECEIPTS.md).
A receipt attests neither object placement nor observed travel from a measured
start. For a time-bracketed check use the joint feedback mode in PlaceServer.
"""
from flexcell_skills.placement_observation import finite_number

DEFAULT_TOLERANCE_M = .005
DEFAULT_MIN_TRAVEL_M = .002
DEFAULT_CLOSED_M = -.011


def effective_reference(commanded_m, calibrated_m=0.0):
    """A positive, explicitly calibrated value may replace the command."""
    if not finite_number(commanded_m) or commanded_m <= 0:
        return None, "unavailable"
    if calibrated_m is not None:
        if not finite_number(calibrated_m) or not 0 <= calibrated_m <= commanded_m:
            return None, "unavailable"
        if calibrated_m > 0:
            return float(calibrated_m), "calibrated"
    return float(commanded_m), "commanded"


def valid_configuration(commanded_m, calibrated_m, closed_m, tolerance_m):
    ref, _ = effective_reference(commanded_m, calibrated_m)
    return (ref is not None and finite_number(closed_m)
            and ref >= closed_m + DEFAULT_MIN_TRAVEL_M
            and finite_number(tolerance_m) and 0 <= tolerance_m <= DEFAULT_TOLERANCE_M)


def receipt_fields(result):
    """Keep raw signal types; in particular do not turn True into 1.0."""
    return {k: getattr(result, k, None)
            for k in ("position", "effort", "reached_goal", "stalled")}


def release_aperture_verdict(open_state, commanded_m, tolerance_m,
                             calibrated_m=0.0, closed_m=DEFAULT_CLOSED_M,
                             min_travel_m=DEFAULT_MIN_TRAVEL_M):
    """Compare a single reported position with an opening and a fixed close.

    `travelled_m` retains the #308 key for compatibility. Its value is signed
    displacement from the *configured* closed position, not observed travel.
    REACHED_GOAL is a compatibility-only acceptance of an early controller
    receipt, never a claim that the measured aperture was within tolerance.
    """
    ref, source = effective_reference(commanded_m, calibrated_m)
    rec = dict(ok=False, reason="BAD_INPUT", reference_m=ref, reference_src=source,
               aperture_error=None, travelled_m=None, within_tolerance=False,
               baseline="configured_closed", detail="")

    def finish(reason, detail, ok=False):
        rec.update(ok=ok, reason=reason, detail=detail)
        return rec

    if not (isinstance(open_state, dict) and finite_number(tolerance_m)
            and 0 <= tolerance_m <= DEFAULT_TOLERANCE_M
            and finite_number(min_travel_m) and min_travel_m >= DEFAULT_MIN_TRAVEL_M
            and finite_number(closed_m)):
        return finish("BAD_INPUT", "invalid gripper receipt or aperture configuration")
    if ref is None:
        return finish("REFERENCE_UNAVAILABLE", "invalid command or calibrated reference")
    position = open_state.get("position")
    reached, stalled = open_state.get("reached_goal"), open_state.get("stalled")
    detail = ("position=%r requested=%r reference=%r source=%s closed=%r stalled=%r reached=%r"
              % (position, commanded_m, ref, source, closed_m, stalled, reached))
    if not finite_number(position):
        return finish("NOT_MEASURED", "missing or invalid aperture: " + detail)
    if type(reached) is not bool or type(stalled) is not bool or reached and stalled:
        return finish("BAD_INPUT", "invalid controller flags: " + detail)
    delta, error = position - closed_m, abs(position - ref)
    if not finite_number(delta) or not finite_number(error):
        return finish("BAD_INPUT", "invalid derived aperture metric: " + detail)
    rec.update(travelled_m=delta, aperture_error=error,
               within_tolerance=ref - tolerance_m <= position <= ref + tolerance_m)
    # This must precede *both* ways to accept. Absolute displacement would
    # also let motion farther into closure through the minimum-travel gate.
    if position < closed_m + min_travel_m:
        return finish("NO_TRAVEL", "gripper did not open: " + detail)
    if ref < closed_m + min_travel_m:
        return finish("BAD_INPUT", "reference overlaps closed position: " + detail)
    if rec["within_tolerance"]:
        return finish("OK", "receipt within aperture tolerance: " + detail, True)
    if reached and source == "commanded" and 0 < position < commanded_m:
        return finish("REACHED_GOAL",
                      "controller reports reached; receipt outside aperture tolerance: "
                      + detail, True)
    return finish("APERTURE_MISMATCH", "gripper did not open to reference: " + detail)
