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


def mismatch(x=.1):
    return NS(outcome=1, error_code=0, status=2, verified=False, has_measured_pose=True,
              measured_pose=pose(x), position_error_m=x)


class TestNumericResults(unittest.TestCase):
    def test_well_formed_controls(self):
        r = reply()
        self.assertIsNone(check_pick(r))
        self.assertIsNone(check_place(r, list(ZERO), CAP))
        self.assertIsNone(verify(r))

    def test_typed_failure_does_not_become_contract_violation(self):
        for outcome in (1, 2, 3, 255):
            # VERIFY outcome 1 is a measured mismatch, not a generic failure.
            fns = (check_pick, check_place) if outcome == 1 else (check_pick, check_place, verify)
            for fn in fns:
                self.assertIsNone(fn(NS(outcome=outcome, error_code=2)))

    def test_genuine_mismatch_is_a_valid_measurement(self):
        r = mismatch()
        self.assertIsNone(verify(r))
        del r.status  # pre-status log adapter
        self.assertIsNone(verify(r))
        r = mismatch(math.hypot(.05, .05))
        r.measured_pose = pose(.05, .05)
        self.assertIsNone(verify(r))

    def test_mismatch_boundary_is_strict_on_both_sources(self):
        beyond = math.nextafter(CAP, math.inf)
        self.assertIsNone(verify(mismatch(beyond)))
        self.assertIsNotNone(verify(mismatch(CAP)))
        for read, declared in ((beyond, CAP), (CAP, beyond), (.03, .03), (.1, .17), (.2, .1)):
            r = mismatch(read)
            r.position_error_m = declared
            self.assertIsNotNone(verify(r))

    def test_mismatch_requires_exact_flags_and_no_skill_error(self):
        for name, values in [('has_measured_pose', (False, 1, '1', None)),
                             ('verified', (True, 0, '0', None)), ('error_code', (22, False, '0')),
                             ('status', (1, 4, 2., '2')), ('outcome', (True, 1., '1'))]:
            for value in values:
                r = mismatch()
                setattr(r, name, value)
                with self.subTest(name=name, value=value):
                    self.assertIsNotNone(verify(r))
        for field in ('has_measured_pose', 'verified', 'error_code', 'measured_pose',
                      'position_error_m'):
            r = mismatch()
            delattr(r, field)
            self.assertIsNotNone(verify(r))

    def test_malformed_mismatch_cannot_justify_resume(self):
        for x in BAD + (-.01,):
            r = mismatch()
            r.position_error_m = x
            self.assertIsNotNone(verify(r))
        for x in BAD:
            for axis in 'xyz':
                r = mismatch()
                setattr(r.measured_pose.position, axis, x)
                self.assertIsNotNone(verify(r))
            self.assertIsNotNone(verify(mismatch(), target=(0., x, 0.)))
            self.assertIsNotNone(verify(mismatch(), cap=x))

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
