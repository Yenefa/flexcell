"""ROS message adapters with duck-typed fakes; no rclpy in this test either."""
from types import SimpleNamespace

from flexcell_safety.ros_adapter import (
    action_result_to_data, age_from_stamp, object_state_from_msg,
    pose_to_tuple, robot_from_msg, stamp_to_seconds, world_state_to_snapshot,
)


def pose(x, y, z, qw=1.0):
    return SimpleNamespace(position=SimpleNamespace(x=x, y=y, z=z),
                           orientation=SimpleNamespace(x=0.0, y=0.0, z=0.0, w=qw))


def world_object(name='target_box_a', position=(0.22, 0.0, 0.0175), available=True,
                 age=0.0):
    return SimpleNamespace(name=name, pose=pose(*position), size=[0.035, 0.035, 0.035],
                           available=available, klass='box', pose_age_s=age)


def state_msg(objects=None, age_s=None, schema='2.0', stamp=None, robot=True):
    return SimpleNamespace(
        header=SimpleNamespace(stamp=stamp if stamp is not None else SimpleNamespace(sec=9, nanosec=500000000)),
        revision=7, source='SIMULATION_GROUND_TRUTH', schema_version=schema,
        robot=(SimpleNamespace(joint_names=['joint1', 'joint2'], positions=[0.1, 0.2],
                               ee_pose=pose(0.2, 0.0, 0.25), ee_frame='link5',
                               gripper_position=0.02, has_gripper_state=True) if robot else None),
        objects=objects if objects is not None else [world_object()],
        carry=SimpleNamespace(engaged=True, object_id='target_box_a'))


def test_stamp_conversions():
    assert abs(stamp_to_seconds(SimpleNamespace(sec=9, nanosec=500000000)) - 9.5) < 1e-12
    assert stamp_to_seconds((9, 500000000)) == 9.5
    assert stamp_to_seconds(9.5) == 9.5
    assert stamp_to_seconds(SimpleNamespace(to_msg=lambda: (9, 500000000))) == 9.5
    assert age_from_stamp((9, 500000000), 10.0) == 0.5
    assert age_from_stamp((9, 500000000), 8.0) == 0.0


def test_world_state_conversion_from_stamp():
    snapshot = world_state_to_snapshot(state_msg(), now_s=10.0)
    assert snapshot.age_s == 0.5 and snapshot.revision == 7
    assert snapshot.source == 'SIMULATION_GROUND_TRUTH'
    assert snapshot.carry_object == 'target_box_a'


def test_explicit_age_overrides_stamp():
    snapshot = world_state_to_snapshot(state_msg(), age_s=0.1, now_s=10.0)
    assert snapshot.age_s == 0.1


def test_missing_age_source_raises():
    import pytest
    with pytest.raises(ValueError, match='cannot determine snapshot age'):
        world_state_to_snapshot(SimpleNamespace(schema_version='2.0', header=SimpleNamespace(stamp=None)))


def test_unknown_schema_version_rejected():
    import pytest
    with pytest.raises(ValueError, match='schema_version'):
        world_state_to_snapshot(state_msg(schema='3.0'), age_s=0.1)


def test_negative_pose_age_rejected():
    import pytest
    with pytest.raises(ValueError, match='non-negative'):
        world_state_to_snapshot(state_msg(objects=[world_object(age=-0.1)]), age_s=0.1)


def test_object_and_robot_mapping():
    snapshot = world_state_to_snapshot(state_msg(), age_s=0.1)
    obj = snapshot.object('target_box_a')
    assert obj.pose == (0.22, 0.0, 0.0175, 0.0, 0.0, 0.0, 1.0)
    assert obj.size == (0.035, 0.035, 0.035) and obj.available is True
    assert snapshot.robot.joint_names == ('joint1', 'joint2')
    assert snapshot.robot.ee_position == (0.2, 0.0, 0.25)


def test_object_size_falls_back_to_layout_sizes():
    raw = SimpleNamespace(name='target_box_a', pose=pose(0.22, 0.0, 0.0175), size=[0.0, 0.0, 0.0],
                          available=True, klass='box', pose_age_s=0.0)
    assert object_state_from_msg(raw, object_sizes={'target_box_a': [0.035] * 3}).size == (0.035,) * 3


def test_robot_name_position_mismatch_rejected():
    import pytest
    msg = SimpleNamespace(joint_names=['joint1', 'joint2'], positions=[0.1], ee_pose=pose(0, 0, 0))
    with pytest.raises(ValueError, match='different lengths'):
        robot_from_msg(msg)


def test_pose_to_tuple_quaternion_defaults():
    assert pose_to_tuple(pose(1.0, 2.0, 3.0)) == (1.0, 2.0, 3.0, 0.0, 0.0, 0.0, 1.0)


def test_action_result_to_data_pick_fields():
    result = SimpleNamespace(outcome=0, error_code=0, status=1, motion_error_code=0,
                             object_pose_before=pose(0.22, 0.0, 0.0175),
                             object_pose_after=pose(0.22, 0.0, 0.2375),
                             grasp_attached=True, evidence_id='ev-1', detail='ok')
    data = action_result_to_data(result, action='pick_object')
    assert data['grasp_attached'] is True
    assert data['object_pose_after'] == {'x': 0.22, 'y': 0.0, 'z': 0.2375,
                                        'qx': 0.0, 'qy': 0.0, 'qz': 0.0, 'qw': 1.0}
    assert 'detail' in data


def test_action_result_to_data_generic_fallback():
    class Result:
        __slots__ = ('outcome', 'error_code', 'verified')
        def __init__(self):
            self.outcome, self.error_code, self.verified = 0, 0, True
    assert action_result_to_data(Result()) == {'outcome': 0, 'error_code': 0, 'verified': True}
