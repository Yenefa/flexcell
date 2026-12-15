"""Reference, direction and no-travel counterexamples for the opening receipt."""
import itertools
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flexcell_skills.release_aperture import (
    DEFAULT_CLOSED_M, DEFAULT_MIN_TRAVEL_M, DEFAULT_TOLERANCE_M, effective_reference,
    release_aperture_verdict, valid_configuration)


def judge(x, reached=False, stalled=False, reference=0., closed=DEFAULT_CLOSED_M, **kw):
    return release_aperture_verdict(
        dict(position=x, reached_goal=reached, stalled=stalled),
        .020, DEFAULT_TOLERANCE_M, reference, closed, **kw)


class OpeningReceiptTests(unittest.TestCase):

    def test_configured_reference_not_inferred_from_action_receipt(self):
        self.assertEqual(effective_reference(.020), (.020, "commanded"))
        short = judge(.0104, stalled=True)
        self.assertEqual(short["reason"], "APERTURE_MISMATCH")
        self.assertFalse(short["ok"])
        self.assertTrue(judge(.0104, stalled=True, reference=.0104)["ok"])

    def test_no_travel_precedes_matching_reference_and_controller_override(self):
        for reached in (True, False):
            for x, reference, closed in [(.0104, .0104, .0104), (.020, .0, .020),
                                         (-.011, .0104, -.011), (-.011, .0, -.011)]:
                verdict = judge(x, reached=reached, stalled=not reached,
                                reference=reference, closed=closed)
                self.assertFalse(verdict["ok"])
                self.assertEqual(verdict["reason"], "NO_TRAVEL")
                self.assertEqual(verdict["travelled_m"], 0.)

    def test_wrong_direction_cannot_pass_as_opening(self):
        for x in (-1., -.02, -.0111, -.011, -.010):
            self.assertEqual(judge(x, reached=True)["reason"], "NO_TRAVEL")

    def test_minimum_travel_and_tolerance_boundary(self):
        target = .0104
        closed = target - DEFAULT_MIN_TRAVEL_M
        self.assertTrue(judge(target, closed=closed, reference=target)["ok"])
        self.assertFalse(judge(math.nextafter(target, -math.inf),
                               closed=closed, reference=target)["ok"])
        for edge, away in ((.020 - .005, -math.inf), (.020 + .005, math.inf)):
            self.assertTrue(judge(edge)["ok"])
            self.assertFalse(judge(math.nextafter(edge, away))["ok"])

    def test_confirmation_does_not_hide_explicit_reference_error_or_contradictions(self):
        self.assertFalse(judge(.001, reached=True, reference=.0104)["ok"])
        self.assertFalse(judge(.020, reached=True, stalled=True)["ok"])
        self.assertFalse(judge(.020, reached="true")["ok"])
        self.assertFalse(judge(.36, reached=True)["ok"])

    def test_early_receipt_does_not_claim_measured_compliance(self):
        early = judge(.010434041468073986, reached=True)
        self.assertTrue(early["ok"])
        self.assertFalse(early["within_tolerance"])
        self.assertEqual(early["reason"], "REACHED_GOAL")
        self.assertEqual(early["baseline"], "configured_closed")

    def test_bad_values_are_not_guessed(self):
        for bad in (True, float("nan"), float("inf"), 10**350, None, "0.02"):
            self.assertFalse(judge(bad, reached=True)["ok"])
            self.assertFalse(judge(.02, closed=bad)["ok"])
            self.assertFalse(judge(.02, min_travel_m=bad)["ok"])
            self.assertFalse(valid_configuration(.02, .0, -.011, bad))
        for bad in (True, float("nan"), float("inf"), -.0104, .021):
            self.assertFalse(judge(.02, reference=bad)["ok"])
        self.assertFalse(judge(.02, min_travel_m=0.)["ok"])
        self.assertFalse(valid_configuration(.02, 0., -.011, .005001))

    def test_receipt_numeric_sweep_never_passes_immobile_or_reverse(self):
        for closed, reference, reached in itertools.product(
                (-.011, .0, .005, .0104, .019), (.0, .0104), (True, False)):
            for i in range(-40, 25):
                position = closed + i * .0001
                result = judge(position, reached=reached, reference=reference, closed=closed)
                if position < closed + DEFAULT_MIN_TRAVEL_M:
                    self.assertFalse(result["ok"], result)


if __name__ == "__main__":
    unittest.main()
