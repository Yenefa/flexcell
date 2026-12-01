"""Check 3: velocity_accel (profile whitelist and hard ceilings)."""
from flexcell_safety.checks import check_velocity_accel


def run(cfg, make_req, resolved, capability='move_ee'):
    return check_velocity_accel(make_req(capability, resolved), None, None, cfg)


def test_default_profile_passes(cfg, make_req):
    rec = run(cfg, make_req, {})
    assert rec.passed and rec.observed['profile'] == 'demo_slow'
    assert abs(rec.observed['effective_max_velocity_rad_s'] - 0.96) < 1e-9


def test_demo_default_profile_passes(cfg, make_req):
    rec = run(cfg, make_req, {'profile': 'demo_default'})
    assert rec.passed and abs(rec.observed['effective_max_acceleration_rad_s2'] - 2.5) < 1e-9


def test_raw_scaling_above_profile_ceiling_rejected(cfg, make_req):
    rec = run(cfg, make_req, {'profile': 'demo_default', 'velocity_scaling': 0.51})
    assert not rec.passed and 'exceeds' in rec.reason


def test_one_millirad_per_second_over_joint_ceiling_rejected(cfg, make_req):
    rec = run(cfg, make_req, {'profile': 'demo_slow', 'joint_velocities': {'joint1': 0.961}})
    assert not rec.passed and 'joint1' in rec.reason


def test_joint_speed_just_below_ceiling_passes(cfg, make_req):
    assert run(cfg, make_req, {'profile': 'demo_slow',
                               'joint_velocities': {'joint1': 0.959}}).passed


def test_unknown_profile_rejected(cfg, make_req):
    rec = run(cfg, make_req, {'profile': 'turbo'})
    assert not rec.passed and 'unknown motion profile' in rec.reason


def test_nan_scaling_rejected(cfg, make_req):
    assert not run(cfg, make_req, {'velocity_scaling': float('nan')}).passed


def test_extreme_joint_velocity_rejected(cfg, make_req):
    assert not run(cfg, make_req, {'joint_velocities': {'joint2': 1e9}}).passed


def test_joint_velocity_name_mismatch_rejected(cfg, make_req):
    rec = run(cfg, make_req, {'joint_velocities': {'joint_2': 0.1}})
    assert not rec.passed and 'not in the URDF' in rec.reason


def test_velocity_accel_not_applicable_to_observe(cfg, make_req):
    rec = run(cfg, make_req, {}, capability='observe')
    assert rec.passed and rec.observed['applicable'] is False
