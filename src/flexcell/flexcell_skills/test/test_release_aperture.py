"""Regression guards for the issue #255 release-aperture judgement.

Pure-python checks only: the reference selection, the accept/reject reasons, the
fail-closed paths, and that place_server actually wired the judgement in. No
simulator, ROS node, physical window or acceptance gate is added here.
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src/flexcell/flexcell_skills"))

from flexcell_skills.release_aperture import (
    DEFAULT_MIN_TRAVEL_M, effective_reference, release_aperture_verdict)

COMMANDED = 0.02      # what place_server asks for
MEASURED = 0.0104     # what the hardware can actually reach
TOLERANCE = 0.005
CLOSED = -0.011


def state(position, reached=False, stalled=False):
    """The subset of common.gripper_outcome the verdict reads."""
    return {"position": position, "reached_goal": reached, "stalled": stalled,
            "classification": "GRASP_STALLED" if stalled else "NO_CONTACT"}


def test_uncalibrated_reference_is_the_commanded_opening():
    # The pre-#255 behaviour, kept exactly: nothing changes until someone
    # measures the gripper.
    assert effective_reference(COMMANDED, 0.0) == (COMMANDED, "commanded")
    assert effective_reference(COMMANDED, None) == (COMMANDED, "commanded")


def test_calibrated_reference_wins_when_positive():
    assert effective_reference(COMMANDED, MEASURED) == (MEASURED, "calibrated")


def test_no_reference_at_all_is_refused_not_guessed():
    assert effective_reference(None, 0.0) == (None, "unavailable")
    assert effective_reference(float("nan"), 0.0) == (None, "unavailable")


def test_the_issue_case_stopped_at_the_reachable_opening_passes_when_calibrated():
    # This is the defect: a real release at 0.0104 m was judged against 0.02 m.
    doc = release_aperture_verdict(state(MEASURED, stalled=True), COMMANDED,
                                   TOLERANCE, calibrated_m=MEASURED,
                                   closed_m=CLOSED)
    assert doc["ok"] is True
    assert doc["reason"] == "OK"
    assert doc["reference_src"] == "calibrated"
    assert doc["aperture_error"] == 0.0


def test_the_same_release_fails_against_the_unreachable_command():
    doc = release_aperture_verdict(state(MEASURED, stalled=True), COMMANDED,
                                   TOLERANCE, closed_m=CLOSED)
    assert doc["ok"] is False
    assert doc["reason"] == "APERTURE_MISMATCH"
    assert doc["reference_src"] == "commanded"
    assert doc["aperture_error"] > TOLERANCE
    # The detail must name the reference so the defect stays traceable.
    assert "reference=" in doc["detail"]
    assert "commanded" in doc["detail"]


def test_a_release_that_never_moved_is_refused():
    doc = release_aperture_verdict(state(CLOSED, stalled=True), COMMANDED,
                                   TOLERANCE, calibrated_m=MEASURED,
                                   closed_m=CLOSED)
    assert doc["ok"] is False
    assert doc["reason"] == "NO_TRAVEL"
    assert doc["travelled_m"] == 0.0


def test_travel_below_the_minimum_is_refused():
    barely = CLOSED + (DEFAULT_MIN_TRAVEL_M / 2.0)
    doc = release_aperture_verdict(state(barely), COMMANDED, TOLERANCE,
                                   calibrated_m=MEASURED, closed_m=CLOSED)
    assert doc["ok"] is False
    assert doc["reason"] == "NO_TRAVEL"


def test_reached_goal_still_accepts_a_reference_that_looks_wrong():
    # Supporting evidence, not the only thing that can save the check - but it
    # must keep saving it, or every historical backend regresses.
    doc = release_aperture_verdict(state(MEASURED, reached=True), COMMANDED,
                                   TOLERANCE, closed_m=CLOSED)
    assert doc["ok"] is True
    assert doc["reason"] == "REACHED_GOAL"
    assert "looks wrong for this gripper" in doc["detail"]


def test_a_missing_measurement_is_not_a_failed_release():
    doc = release_aperture_verdict(state(None), COMMANDED, TOLERANCE,
                                   closed_m=CLOSED)
    assert doc["ok"] is False
    assert doc["reason"] == "NOT_MEASURED"


def test_a_non_finite_measurement_is_refused():
    doc = release_aperture_verdict(state(float("nan")), COMMANDED, TOLERANCE)
    assert doc["reason"] == "NOT_MEASURED"
    doc = release_aperture_verdict(state(float("inf")), COMMANDED, TOLERANCE)
    assert doc["reason"] == "NOT_MEASURED"


def test_bool_is_not_an_aperture():
    doc = release_aperture_verdict(state(True), COMMANDED, TOLERANCE)
    assert doc["reason"] == "NOT_MEASURED"


def test_a_missing_gripper_result_is_bad_input():
    assert release_aperture_verdict(None, COMMANDED, TOLERANCE)["reason"] == "BAD_INPUT"


def test_a_broken_tolerance_is_refused():
    for bad in (None, float("nan"), -1.0):
        doc = release_aperture_verdict(state(MEASURED), COMMANDED, bad)
        assert doc["ok"] is False
        assert doc["reason"] == "BAD_INPUT"


def test_place_server_wires_the_judgement_in():
    """The pure module is worthless if the server still uses the old compare."""
    source = (ROOT / "src/flexcell/flexcell_skills/flexcell_skills/place_server.py"
              ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert "release_aperture_verdict" in names, "place_server must call the verdict"
    assert "gripper_open_reference_m" in source, "the calibrated parameter must exist"
    # The old unconditional comparison against the commanded opening must be gone.
    assert 'open_state["aperture_error"] > self._release_aperture_tolerance_m' not in source
