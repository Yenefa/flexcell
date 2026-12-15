"""Planted result contradictions; a fault is not a measurement of field incidence."""
import math
from types import SimpleNamespace as NS
import unittest

from flexcell_skills.skill_contract import check_pick, check_place, check_verify


ZERO = (0., 0., 0.)
CAP = .06
BAD = (math.nan, math.inf, -math.inf, None, True, '0', 10 ** 400)


def pose(x=0., y=0., z=0.):
    return NS(position=NS(x=x, y=y, z=z))


def reply():
    return NS(outcome=0, error_code=0, status=1, grasp_attached=True, released=True,
              object_pose_before=pose(), object_pose_after=pose(), has_measured_pose=True,
              verified=True, measured_pose=pose(), position_error_m=0.)


def verify(r, target=ZERO, cap=CAP):
    return check_verify(r, expected_position=target, tolerance_m=cap)


class TestNumericResults(unittest.TestCase):
    def test_well_formed_controls(self):
        r = reply()
        self.assertIsNone(check_pick(r))
        self.assertIsNone(check_place(r, list(ZERO), CAP))
        self.assertIsNone(verify(r))

    def test_typed_failure_does_not_become_contract_violation(self):
        for outcome in (1, 2, 3, 255):
            for fn in (check_pick, check_place, verify):
                self.assertIsNone(fn(NS(outcome=outcome, error_code=2)))

    def test_success_metadata_cannot_contradict_marker(self):
        for name, values in [('error_code', (1, False, '0', 0.)), ('status', (0, 2, True, None)),
                             ('outcome', (0., '0', False, None))]:
            for value in values:
                r = reply()
                setattr(r, name, value)
                for fn in (check_pick, check_place, verify):
                    with self.subTest(fn=fn.__name__, field=name, value=value):
                        self.assertIsNotNone(fn(r))

    def test_truthy_markers_are_not_true(self):
        for attr, fn in [('grasp_attached', check_pick), ('released', check_place),
                         ('has_measured_pose', verify), ('verified', verify)]:
            for value in (False, 1, 'true', [True], None):
                r = reply()
                setattr(r, attr, value)
                self.assertIsNotNone(fn(r))

    def test_all_three_axes_and_pose_sources(self):
        for field, check in [('object_pose_before', check_pick), ('object_pose_after', check_pick),
                             ('object_pose_after', check_place), ('measured_pose', verify)]:
            for axis in 'xyz':
                for x in BAD:
                    r = reply()
                    setattr(getattr(r, field).position, axis, x)
                    with self.subTest(field=field, axis=axis, value=x):
                        self.assertIsNotNone(check(r))

    def test_invalid_target_and_partial_binding(self):
        for target in ((0.,), ZERO + (4.,), None, '000', {'x': 0, 'y': 0, 'z': 0},
                       *[(0., b, 0.) for b in BAD]):
            self.assertIsNotNone(check_place(reply(), target, CAP))
            self.assertIsNotNone(verify(reply(), target, CAP))
        for cap in BAD + (0., -1.):
            self.assertIsNotNone(check_place(reply(), ZERO, cap))
            self.assertIsNotNone(verify(reply(), ZERO, cap))

    def test_invalid_scalar_error(self):
        for error in BAD + (-.001,):
            r = reply()
            r.position_error_m = error
            self.assertIsNotNone(verify(r))

    def test_bound_verify_requires_real_pose_and_flag(self):
        for field in ('verified', 'measured_pose', 'position_error_m'):
            r = reply()
            delattr(r, field)
            self.assertIsNotNone(verify(r))
        r = reply()
        del r.object_pose_after
        self.assertIsNotNone(check_place(r, ZERO, CAP))

    def test_legacy_unbound_call_does_not_fabricate_target(self):
        self.assertIsNone(check_verify(NS(outcome=0, has_measured_pose=True, position_error_m=.01)))
        self.assertIsNone(check_place(NS(outcome=0, released=True)))

    def test_missing_axis_fails_with_diagnostic_not_attribute_error(self):
        r = reply()
        del r.object_pose_after.position.z
        del r.measured_pose.position.x
        self.assertIn('object_pose_after', check_place(r, ZERO, CAP))
        self.assertIn('measured_pose', verify(r))

    def test_scalar_zero_does_not_override_actual_far_measurement(self):
        r = reply()
        r.measured_pose = pose(.12)
        self.assertIn('exceeds tolerance', verify(r))

    def test_small_inconsistent_error_inside_cap_fails(self):
        r = reply()
        r.position_error_m = .03
        self.assertIn('contradicts', verify(r))

    def test_bound_is_inclusive_without_extra_length(self):
        for x, allowed in [(CAP, True), (math.nextafter(CAP, math.inf), False)]:
            r = reply()
            r.object_pose_after = r.measured_pose = pose(x)
            r.position_error_m = x
            self.assertEqual(check_place(r, ZERO, CAP) is None, allowed)
            self.assertEqual(verify(r) is None, allowed)
        r = reply()
        r.measured_pose = pose(CAP)
        r.position_error_m = math.nextafter(CAP, math.inf)
        self.assertIsNotNone(verify(r))

    def test_distance_is_euclidean_not_axiswise(self):
        r = reply()
        r.object_pose_after = r.measured_pose = pose(.05, .05)
        r.position_error_m = math.hypot(.05, .05)
        self.assertIsNotNone(check_place(r, ZERO, CAP))
        self.assertIsNotNone(verify(r))

    def test_finite_inputs_with_overflowing_distance_fail(self):
        r = reply()
        r.object_pose_after = r.measured_pose = pose(1.5e308)
        target = (-1.5e308, 0., 0.)
        self.assertIsNotNone(check_place(r, target, CAP))
        self.assertIsNotNone(verify(r, target))


if __name__ == '__main__':
    unittest.main()
