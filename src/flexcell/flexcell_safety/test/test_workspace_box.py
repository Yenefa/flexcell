"""Check 1: workspace_box (3+ cases, unit/frame semantics)."""
from flexcell_safety.checks import check_workspace_box


def run(cfg, make_req, make_world, make_robot, resolved, capability='move_ee', world=None):
    return check_workspace_box(make_req(capability, resolved), world or make_world(),
                               make_robot(), cfg)


def test_workspace_interior_passes(cfg, make_req, make_world, make_robot):
    rec = run(cfg, make_req, make_world, make_robot, {'x': 0.2, 'y': 0.0, 'z': 0.25})
    assert rec.passed and rec.name == 'workspace_box'
    assert rec.observed['target_position_m'] == [0.2, 0.0, 0.25]


def test_workspace_exact_upper_bound_passes(cfg, make_req, make_world, make_robot):
    rec = run(cfg, make_req, make_world, make_robot, {'x': 0.45, 'y': 0.35, 'z': 0.35})
    assert rec.passed


def test_workspace_one_millimetre_over_is_rejected(cfg, make_req, make_world, make_robot):
    rec = run(cfg, make_req, make_world, make_robot, {'x': 0.451, 'y': 0.0, 'z': 0.25})
    assert not rec.passed and 'x=0.451000' in rec.reason
    assert rec.observed['target_position_m'][0] == 0.451


def test_workspace_z_floor_one_millimetre_below_is_rejected(cfg, make_req, make_world, make_robot):
    rec = run(cfg, make_req, make_world, make_robot, {'x': 0.2, 'y': 0.0, 'z': 0.004})
    assert not rec.passed and 'z=' in rec.reason


def test_workspace_extreme_value_rejected(cfg, make_req, make_world, make_robot):
    rec = run(cfg, make_req, make_world, make_robot, {'x': 1e9, 'y': 0.0, 'z': 0.25})
    assert not rec.passed


def test_workspace_nan_rejected(cfg, make_req, make_world, make_robot):
    rec = run(cfg, make_req, make_world, make_robot, {'x': float('nan'), 'y': 0.0, 'z': 0.25})
    assert not rec.passed and 'finite' in rec.reason


def test_workspace_inf_rejected(cfg, make_req, make_world, make_robot):
    rec = run(cfg, make_req, make_world, make_robot, {'x': 0.2, 'y': float('inf'), 'z': 0.25})
    assert not rec.passed


def test_workspace_missing_coordinate_rejected(cfg, make_req, make_world, make_robot):
    rec = run(cfg, make_req, make_world, make_robot, {'x': 0.2, 'y': 0.0})
    assert not rec.passed and 'resolved.z' in rec.reason


def test_workspace_pick_uses_declared_hover_height(cfg, make_req, make_world, make_robot):
    rec = run(cfg, make_req, make_world, make_robot, {'object_name': 'target_box_a'},
              capability='pick')
    assert rec.passed
    assert abs(rec.observed['target_position_m'][2] - (0.0175 + 0.22)) < 1e-9


def test_workspace_not_applicable_to_observe(cfg, make_req, make_world, make_robot):
    rec = run(cfg, make_req, make_world, make_robot, {}, capability='observe')
    assert rec.passed and rec.observed['applicable'] is False
