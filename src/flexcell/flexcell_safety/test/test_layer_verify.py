"""SafetyLayer.verify: ground truth only, measured values always reported."""
from flexcell_safety import ObjectState, RobotSnapshot, WorldSnapshot


def snapshot(make_object, make_robot, position, *, age_s=0.1, carry=None, revision=2,
             ee=(0.2, 0.0, 0.25), available=True):
    objects = {}
    if position is not None:
        objects['target_box_a'] = make_object('target_box_a', position, available=available)
    return WorldSnapshot(revision, age_s, objects, make_robot(ee=ee), carry)


ZONE_1_CENTRE = (0.12, -0.15, 0.0175)
ZONE_2_CENTRE = (0.25, 0.05, 0.0175)


def test_object_at_zone_exact_centre(cfg, layer, make_object, make_robot):
    world = snapshot(make_object, make_robot, ZONE_2_CENTRE)
    result = layer.verify('object_at_zone', object_name='target_box_a', zone='zone_2',
                          world_before=None, world_after=world, tolerance_m=None)
    assert result.verified and result.measured['object_at_zone'] is True
    assert result.measured['position_error_m'] == 0.0
    assert result.tolerance_m == 0.06


def test_object_at_zone_half_radius_passes(cfg, layer, make_object, make_robot):
    position = (ZONE_1_CENTRE[0] + 0.06, ZONE_1_CENTRE[1], ZONE_1_CENTRE[2])
    result = layer.verify('object_at_zone', object_name='target_box_a', zone='zone_1',
                          world_before=None, world_after=snapshot(make_object, make_robot, position),
                          tolerance_m=None)
    assert result.verified and result.measured['horizontal_error_m'] == 0.06


def test_object_at_zone_one_mm_beyond_radius_rejected(cfg, layer, make_object, make_robot):
    position = (ZONE_1_CENTRE[0] + 0.061, ZONE_1_CENTRE[1], ZONE_1_CENTRE[2])
    result = layer.verify('object_at_zone', object_name='target_box_a', zone='zone_1',
                          world_before=None, world_after=snapshot(make_object, make_robot, position))
    assert not result.verified and result.measured['object_at_zone'] is False
    assert abs(result.measured['position_error_m'] - 0.061) < 1e-9


def test_object_at_zone_dropped_elsewhere_rejected(cfg, layer, make_object, make_robot):
    result = layer.verify('object_at_zone', object_name='target_box_a', zone='zone_2',
                          world_before=None,
                          world_after=snapshot(make_object, make_robot, (0.3, -0.3, 0.0175)))
    assert not result.verified and result.measured['object_at_zone'] is False


def test_object_at_zone_vertical_tolerance_boundary(cfg, layer, make_object, make_robot):
    inside = snapshot(make_object, make_robot, (0.12, -0.15, 0.0775))
    outside = snapshot(make_object, make_robot, (0.12, -0.15, 0.0776))
    kwargs = dict(object_name='target_box_a', zone='zone_1', world_before=None, tolerance_m=0.06)
    assert layer.verify('object_at_zone', world_after=inside, **kwargs).verified
    assert not layer.verify('object_at_zone', world_after=outside, **kwargs).verified


def test_object_at_zone_missing_object_rejected(cfg, layer, make_object, make_robot):
    result = layer.verify('object_at_zone', object_name='target_box_a', zone='zone_1',
                          world_before=None,
                          world_after=snapshot(make_object, make_robot, None, available=False))
    assert not result.verified and result.measured['object_at_zone'] is False


def test_object_at_zone_unknown_zone_rejected(cfg, layer, make_object, make_robot):
    result = layer.verify('object_at_zone', object_name='target_box_a', zone='zone_9',
                          world_before=None, world_after=snapshot(make_object, make_robot, ZONE_1_CENTRE))
    assert not result.verified and 'unknown zone' in result.reason


def test_object_carried_false_when_object_did_not_move(cfg, layer, make_object, make_robot):
    before = snapshot(make_object, make_robot, (0.22, 0.0, 0.0175), revision=1)
    after = snapshot(make_object, make_robot, (0.22, 0.0, 0.0175), revision=2)
    result = layer.verify('object_carried', object_name='target_box_a',
                          world_before=before, world_after=after)
    assert not result.verified
    assert result.measured['object_rise_m'] == 0.0
    assert result.measured['position_error_m'] == 0.0


def test_object_carried_true_when_box_follows_lift(cfg, layer, make_object, make_robot):
    before = snapshot(make_object, make_robot, (0.22, 0.0, 0.0175), revision=1)
    after = snapshot(make_object, make_robot, (0.22, 0.0, 0.0476), revision=2)
    result = layer.verify('object_carried', object_name='target_box_a',
                          world_before=before, world_after=after)
    assert result.verified and result.measured['object_rise_m'] > 0.03


def test_object_carried_tolerance_boundary(cfg, layer, make_object, make_robot):
    before = snapshot(make_object, make_robot, (0.22, 0.0, 0.0175), revision=1)
    borderline = snapshot(make_object, make_robot, (0.22, 0.0, 0.0674), revision=2)
    lifted = snapshot(make_object, make_robot, (0.22, 0.0, 0.0676), revision=2)
    kwargs = dict(object_name='target_box_a', world_before=before, tolerance_m=0.05)
    assert not layer.verify('object_carried', world_after=borderline, **kwargs).verified
    assert layer.verify('object_carried', world_after=lifted, **kwargs).verified


def test_object_carried_missing_object_rejected(cfg, layer, make_object, make_robot):
    before = snapshot(make_object, make_robot, (0.22, 0.0, 0.0175), revision=1)
    after = snapshot(make_object, make_robot, None, revision=2, available=False)
    result = layer.verify('object_carried', object_name='target_box_a',
                          world_before=before, world_after=after)
    assert not result.verified and 'unavailable' in result.reason


def test_object_released_true_when_left_at_rest(cfg, layer, make_object, make_robot):
    before = snapshot(make_object, make_robot, (0.12, -0.15, 0.1775),
                      carry='target_box_a', revision=1, ee=(0.12, -0.15, 0.20))
    after = snapshot(make_object, make_robot, ZONE_1_CENTRE, carry=None, revision=2,
                     ee=(0.12, -0.15, 0.30))
    result = layer.verify('object_released', object_name='target_box_a', zone='zone_1',
                          world_before=before, world_after=after)
    assert result.verified and result.measured['at_rest_height'] is True
    assert result.measured['ee_object_gap_growth_m'] > 0.06


def test_object_released_false_if_backend_still_carried(cfg, layer, make_object, make_robot):
    after = snapshot(make_object, make_robot, ZONE_1_CENTRE, carry='target_box_a', revision=2)
    result = layer.verify('object_released', object_name='target_box_a', zone='zone_1',
                          world_before=None, world_after=after)
    assert not result.verified and result.measured['still_carried_by_backend'] is True


def test_object_released_false_if_still_held_aloft(cfg, layer, make_object, make_robot):
    after = snapshot(make_object, make_robot, (0.12, -0.15, 0.15), carry=None, revision=2,
                     ee=(0.12, -0.15, 0.15))
    result = layer.verify('object_released', object_name='target_box_a', zone='zone_1',
                          world_before=None, world_after=after)
    assert not result.verified and result.measured['at_rest_height'] is False


def test_pose_reached_tolerance_boundary(cfg, layer, make_object, make_robot):
    after = snapshot(make_object, make_robot, None, revision=2, ee=(0.2, 0.0, 0.27))
    kwargs = dict(world_before=None, world_after=after, tolerance_m=0.02,
                  target_pose=(0.2, 0.0, 0.25))
    assert not layer.verify('pose_reached', **kwargs).verified
    closer = snapshot(make_object, make_robot, None, revision=2, ee=(0.2, 0.0, 0.2699))
    assert layer.verify('pose_reached', world_before=None, world_after=closer,
                        tolerance_m=0.02, target_pose=(0.2, 0.0, 0.25)).verified


def test_pose_reached_requires_target_and_robot(cfg, layer, make_object, make_robot):
    after = snapshot(make_object, make_robot, None, revision=2)
    assert not layer.verify('pose_reached', world_before=None, world_after=after).verified
    no_robot = WorldSnapshot(2, 0.1, {}, None, None)
    result = layer.verify('pose_reached', world_before=None, world_after=no_robot,
                          target_pose=(0.2, 0.0, 0.25), tolerance_m=0.02)
    assert not result.verified


def test_world_fresh_boundary_and_source(cfg, layer, make_object, make_robot):
    fresh = snapshot(make_object, make_robot, None, age_s=1.0, revision=2)
    stale = snapshot(make_object, make_robot, None, age_s=1.001, revision=2)
    faked = WorldSnapshot(2, 0.1, {}, make_robot(), None, 'BACKEND_BELIEF')
    assert layer.verify('world_fresh', world_before=None, world_after=fresh).verified
    assert not layer.verify('world_fresh', world_before=None, world_after=stale).verified
    assert not layer.verify('world_fresh', world_before=None, world_after=faked).verified


def test_unknown_postcondition_fails_closed(cfg, layer, make_object, make_robot):
    result = layer.verify('magic_success', world_before=None,
                          world_after=snapshot(make_object, make_robot, None))
    assert not result.verified and 'unknown postcondition' in result.reason


def test_measured_schema_and_evidence_id_are_stable(cfg, layer, make_object, make_robot):
    world = snapshot(make_object, make_robot, ZONE_1_CENTRE)
    kwargs = dict(object_name='target_box_a', zone='zone_1', world_before=None,
                  world_after=world, tolerance_m=0.06)
    first = layer.verify('object_at_zone', **kwargs)
    second = layer.verify('object_at_zone', **kwargs)
    assert 'position_error_m' in first.measured
    assert isinstance(first.measured['object_at_zone'], bool)
    assert first.evidence_id == second.evidence_id and first.evidence_id.startswith('ev-')


def test_nonfinite_snapshot_never_verifies(cfg, layer, make_object, make_robot):
    bad = snapshot(make_object, make_robot, ZONE_1_CENTRE, age_s=float('nan'))
    result = layer.verify('world_fresh', world_before=None, world_after=bad)
    assert not result.verified and 'verification error' in result.reason
