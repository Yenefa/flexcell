"""Check 2: joint_limits, from the frozen open_manipulator_x URDF values."""
import math

from flexcell_safety.checks import check_joint_limits


def run(cfg, make_req, resolved):
    return check_joint_limits(make_req('move_ee', resolved), None, None, cfg)


def test_joint_at_exact_limit_passes(cfg, make_req):
    rec = run(cfg, make_req, {'joint_targets': {'joint2': 1.5}})
    assert rec.passed and rec.observed['joint_targets']['joint2'] == 1.5


def test_joint_asymmetric_upper_limit_passes(cfg, make_req):
    assert run(cfg, make_req, {'joint_targets': {'joint3': 1.4}}).passed


def test_joint_one_milliradian_over_limit_rejected(cfg, make_req):
    rec = run(cfg, make_req, {'joint_targets': {'joint2': 1.501}})
    assert not rec.passed and 'joint2=1.501000' in rec.reason


def test_joint_lower_limit_one_milliradian_over_rejected(cfg, make_req):
    rec = run(cfg, make_req, {'joint_targets': {'joint3': -1.501}})
    assert not rec.passed


def test_joint_extreme_value_rejected(cfg, make_req):
    assert not run(cfg, make_req, {'joint_targets': {'joint1': 1e6}}).passed


def test_joint_name_mismatch_rejected(cfg, make_req):
    rec = run(cfg, make_req, {'joint_targets': {'joint_2': 0.0}})
    assert not rec.passed and 'not in the URDF' in rec.reason
    assert 'joint2' in rec.observed['known_joints']


def test_joint_nan_rejected(cfg, make_req):
    assert not run(cfg, make_req, {'joint_targets': {'joint4': float('nan')}}).passed


def test_joint_targets_not_supplied_is_recorded_as_not_applicable(cfg, make_req):
    rec = run(cfg, make_req, {})
    assert rec.passed and rec.observed['applicable'] is False


def test_joint_targets_malformed_rejected(cfg, make_req):
    assert not run(cfg, make_req, {'joint_targets': ['joint1']}).passed
