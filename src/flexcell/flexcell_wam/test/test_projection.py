"""Projection tests: OMX 4-DOF + gripper, with every failure typed."""

from __future__ import annotations

import math

import pytest

from flexcell_safety.model import WorldSnapshot
from flexcell_wam.errors import (
    WamGripRequiresSkill, WamNonUnitQuaternion, WamOrientationUnreachable,
    WamOutOfReach, WamProjectionRejected, WamRpyUnsupported,
)
from flexcell_wam.projection import DEFAULT_MAX_REACH_M, project_action, project_chunk
from flexcell_wam.types import (
    EEF_DELTA_SE3, EEF_SE3, EEF_SE3_RPY, GRIPPER_APERTURE, JOINT_POSITIONS,
    WORLD_FRAME, ActionChunk, WamAction,
)

from .conftest import make_world


def action(representation, values, frame=WORLD_FRAME, metadata=None):
    return WamAction(index=0, representation=representation, values=tuple(values),
                     frame=frame, dt_s=0.1, source='test:projection',
                     metadata=metadata or {})


def test_identity_quaternion_maps_to_move_ee(observation):
    result = project_action(action(EEF_SE3, (0.18, 0.0, 0.24, 0.0, 0.0, 0.0, 1.0)),
                            observation)
    assert result.capability == 'move_ee'
    assert result.resolved['x'] == pytest.approx(0.18)
    assert result.resolved['y'] == pytest.approx(0.0)
    assert result.resolved['z'] == pytest.approx(0.24)
    assert result.resolved['target_position'] == [0.18, 0.0, 0.24]
    assert result.resolved['profile'] == 'demo_slow'
    assert result.orientation_enforced is False
    assert any('orientation not enforced' in note for note in result.notes)


def test_rpy_representation_is_rejected_not_converted(observation):
    with pytest.raises(WamRpyUnsupported) as excinfo:
        project_action(action(EEF_SE3_RPY, (0.18, 0.0, 0.24, 0.1, 0.2, 0.3)), observation)
    assert excinfo.value.code == 'ERR_WAM_RPY_NOT_SUPPORTED'
    assert 'quaternion' in excinfo.value.message


def test_non_unit_quaternion_is_rejected(observation):
    with pytest.raises(WamNonUnitQuaternion):
        project_action(action(EEF_SE3, (0.18, 0.0, 0.24, 0.0, 0.0, 0.0, 2.0)), observation)


def test_non_identity_orientation_is_unreachable(observation):
    half = math.sqrt(0.5)
    with pytest.raises(WamOrientationUnreachable):
        project_action(action(EEF_SE3, (0.18, 0.0, 0.24, 0.0, 0.0, half, half)), observation)


def test_delta_action_uses_measured_robot_pose(observation):
    result = project_action(action(EEF_DELTA_SE3, (0.0, 0.0, -0.06, 0.0, 0.0, 0.0, 0.0)),
                            observation)
    assert result.resolved['target_position'] == pytest.approx([0.20, 0.0, 0.19])
    assert any('delta expressed in world axes' in note for note in result.notes)


def test_delta_rotation_is_rejected(observation):
    with pytest.raises(WamOrientationUnreachable):
        project_action(action(EEF_DELTA_SE3, (0.0, 0.0, -0.06, 0.0, 0.0, 0.0, 0.2)),
                       observation)


def test_delta_needs_a_robot_state(observation):
    world = WorldSnapshot(revision=1, age_s=0.05, objects=observation.world.objects,
                          robot=None, source='SIMULATION_GROUND_TRUTH')
    from flexcell_wam.types import Observation
    blind = Observation(world=world, instruction='x')
    with pytest.raises(WamProjectionRejected):
        project_action(action(EEF_DELTA_SE3, (0.0, 0.0, -0.06, 0.0, 0.0, 0.0, 0.0)), blind)


def test_target_beyond_declared_reach_is_rejected(observation):
    with pytest.raises(WamOutOfReach) as excinfo:
        project_action(action(EEF_SE3, (0.4, 0.29, 0.24, 0.0, 0.0, 0.0, 1.0)), observation)
    assert excinfo.value.detail['limit_m'] == DEFAULT_MAX_REACH_M
    assert excinfo.value.detail['reach_m'] > DEFAULT_MAX_REACH_M


def test_joint_positions_need_a_workspace_target(observation):
    with pytest.raises(WamProjectionRejected):
        project_action(action(JOINT_POSITIONS, (0.0, -0.6, 1.2, 0.0)), observation)


def test_joint_positions_map_to_declared_arm_joints(observation):
    result = project_action(
        action(JOINT_POSITIONS, (0.0, -0.6, 1.2, 0.0),
               metadata={'target_position': [0.18, 0.0, 0.24]}), observation)
    assert sorted(result.resolved['joint_targets']) == ['joint1', 'joint2', 'joint3', 'joint4']
    assert result.resolved['joint_targets']['joint2'] == pytest.approx(-0.6)


def test_gripper_aperture_requires_a_skill(observation):
    with pytest.raises(WamGripRequiresSkill) as excinfo:
        project_action(action(GRIPPER_APERTURE, (-0.011,)), observation)
    assert excinfo.value.code == 'ERR_WAM_GRIPPER_REQUIRES_SKILL'


def test_action_frame_must_match_observation_frame(observation):
    with pytest.raises(WamProjectionRejected):
        project_action(action(EEF_SE3, (0.18, 0.0, 0.24, 0.0, 0.0, 0.0, 1.0),
                              frame='end_effector_link'), observation)


def test_project_chunk_keeps_indices(observation):
    actions = (
        WamAction(index=0, representation=EEF_SE3,
                  values=(0.18, 0.0, 0.24, 0.0, 0.0, 0.0, 1.0), frame=WORLD_FRAME,
                  dt_s=0.1, source='t[0]'),
        WamAction(index=1, representation=EEF_DELTA_SE3,
                  values=(0.0, 0.0, -0.02, 0.0, 0.0, 0.0, 0.0), frame=WORLD_FRAME,
                  dt_s=0.1, source='t[1]'),
    )
    chunk = ActionChunk(actions=actions, horizon=2, dt_s=0.1, frame=WORLD_FRAME,
                        source_backend='shadow_fixture',
                        source_kind='hand_written_fixture', instruction='x')
    projected = project_chunk(chunk, observation)
    assert [index for index, _ in projected] == [0, 1]
