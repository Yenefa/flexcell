"""Shared fixtures. Pure Python: no Gazebo, no rclpy, no flexcell_agent."""
from pathlib import Path

import pytest

from flexcell_safety import ActionRequest, ObjectState, RobotSnapshot, WorldSnapshot, load_layout

REPO = Path(__file__).resolve().parents[4]


@pytest.fixture(scope='session')
def cfg():
    return load_layout()


@pytest.fixture
def layer(cfg):
    from flexcell_safety import SafetyLayer
    return SafetyLayer(cfg=cfg)


@pytest.fixture
def make_object():
    def _make(name='target_box_a', position=(0.22, 0.0, 0.0175), available=True,
              pose_age_s=0.0, size=(0.035, 0.035, 0.035)):
        return ObjectState(name, tuple(position) + (0.0, 0.0, 0.0, 1.0),
                           tuple(size), available, klass='box', pose_age_s=pose_age_s)
    return _make


@pytest.fixture
def make_robot():
    def _make(ee=(0.2, 0.0, 0.25), joints=('joint1', 'joint2', 'joint3', 'joint4'),
              positions=(0.0, 0.0, 0.0, 0.0)):
        return RobotSnapshot(tuple(joints), tuple(positions), tuple(ee) + (0.0, 0.0, 0.0, 1.0))
    return _make


@pytest.fixture
def make_world(make_object, make_robot):
    def _make(objects=None, age_s=0.1, robot=True, carry=None, revision=1,
              source='SIMULATION_GROUND_TRUTH'):
        if objects is None:
            objects = {
                'target_box_a': make_object('target_box_a', (0.22, 0.0, 0.0175)),
                'target_box_b': make_object('target_box_b', (0.2, -0.18, 0.0175)),
            }
        return WorldSnapshot(revision, age_s, dict(objects),
                             make_robot() if robot else None, carry, source)
    return _make


@pytest.fixture
def make_req():
    def _make(capability='move_ee', resolved=None, request_id='r-1', program_id='p-1',
              simulated_s=0.0, backend='sim'):
        payload = {} if resolved is None else (dict(resolved) if isinstance(resolved, dict) else resolved)
        return ActionRequest(capability, payload, request_id, program_id, simulated_s, backend)
    return _make
