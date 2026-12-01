"""Check 4: collision_aabb, exact segment/AABB slab test with EE radius."""
from flexcell_safety.checks import check_collision_aabb


def run(cfg, make_req, make_world, make_robot, capability, resolved, world=None, robot=None):
    return check_collision_aabb(make_req(capability, resolved), world if world is not None else make_world(),
                                robot if robot is not None else make_robot(), cfg)


def test_clear_hover_sweep_passes(cfg, make_req, make_world, make_robot):
    rec = run(cfg, make_req, make_world, make_robot, 'pick', {'object_name': 'target_box_a'})
    assert rec.passed and rec.observed['collisions'] == []
    assert rec.observed['ee_radius_m'] == 0.02


def test_zone_markers_are_not_colliders(cfg, make_req, make_world, make_robot):
    rec = run(cfg, make_req, make_world, make_robot, 'place',
              {'object_name': 'target_box_a', 'zone': 'zone_2'})
    assert rec.passed
    assert 'zone_2_marker' not in rec.observed['obstacles_checked']


def test_segment_through_table_rejected(cfg, make_req, make_world, make_robot):
    rec = run(cfg, make_req, make_world, make_robot, 'move_ee',
              {'target_position': [0.2, 0.0, -0.1]})
    assert not rec.passed and 'ground_plane' in rec.observed['collisions']


def test_segment_through_other_box_rejected(cfg, make_req, make_world, make_robot):
    rec = run(cfg, make_req, make_world, make_robot, 'move_ee',
              {'target_position': [0.2, -0.18, 0.0]})
    assert not rec.passed and 'target_box_b' in rec.observed['collisions']


def test_picked_object_is_exempt(cfg, make_req, make_world, make_robot):
    rec = run(cfg, make_req, make_world, make_robot, 'pick', {'object_name': 'target_box_b'})
    assert rec.passed and 'target_box_b' not in rec.observed['obstacles_checked']


def test_missing_robot_snapshot_rejected(cfg, make_req, make_world):
    rec = check_collision_aabb(make_req('move_ee', {'x': 0.2, 'y': 0.0, 'z': 0.25}),
                               make_world(), None, cfg)
    assert not rec.passed and 'robot snapshot is missing' in rec.reason


def test_missing_object_snapshot_rejected(cfg, make_req, make_world, make_robot):
    rec = run(cfg, make_req, make_world, make_robot, 'pick', {'object_name': 'ghost'},
              world=make_world(objects={}))
    assert not rec.passed and 'absent from the snapshot' in rec.reason


def test_nonfinite_target_rejected(cfg, make_req, make_world, make_robot):
    rec = run(cfg, make_req, make_world, make_robot, 'move_ee',
              {'target_position': [0.2, 0.0, float('inf')]})
    assert not rec.passed


def test_collision_not_applicable_to_observe(cfg, make_req, make_world, make_robot):
    rec = run(cfg, make_req, make_world, make_robot, 'observe', {})
    assert rec.passed and rec.observed['applicable'] is False
