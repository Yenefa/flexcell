"""Offline fixtures: real SafetyLayer, synthetic ground truth, no ROS."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

FLEXCELL = Path(__file__).resolve().parents[2]          # src/flexcell
LAYOUT = FLEXCELL / 'flexcell_safety' / 'layout.json'
if str(FLEXCELL) not in sys.path:
    sys.path.insert(0, str(FLEXCELL))

from flexcell_safety.layer import SafetyLayer                       # noqa: E402
from flexcell_safety.model import ObjectState, RobotSnapshot, WorldSnapshot  # noqa: E402
from flexcell_wam.backends import MockWamBackend, ShadowWamBackend  # noqa: E402
from flexcell_wam.bridge import AdmissionBridge                     # noqa: E402
from flexcell_wam.types import Observation                          # noqa: E402


def make_world(*, age_s: float = 0.05, revision: int = 21,
               ee=(0.20, 0.0, 0.25, 0.0, 0.0, 0.0, 1.0)) -> WorldSnapshot:
    robot = RobotSnapshot(
        joint_names=('joint1', 'joint2', 'joint3', 'joint4'),
        positions=(0.0, -0.6, 1.2, 0.0), ee_pose=tuple(ee),
        gripper_position=0.02, has_gripper_state=True)
    objects = {
        'target_box_a': ObjectState('target_box_a',
                                    (0.22, 0.0, 0.0175, 0.0, 0.0, 0.0, 1.0),
                                    (0.035, 0.035, 0.035), True),
        'target_box_b': ObjectState('target_box_b',
                                    (0.20, -0.18, 0.0175, 0.0, 0.0, 0.0, 1.0),
                                    (0.035, 0.035, 0.035), True),
    }
    return WorldSnapshot(revision=revision, age_s=age_s, objects=objects,
                         robot=robot, carry_object=None,
                         source='SIMULATION_GROUND_TRUTH')


@pytest.fixture()
def safety() -> SafetyLayer:
    return SafetyLayer.from_file(str(LAYOUT))


@pytest.fixture()
def world() -> WorldSnapshot:
    return make_world()


@pytest.fixture()
def observation(world) -> Observation:
    return Observation(world=world, instruction='put target_box_a into zone_1',
                       captured_wall_s=time.monotonic())


@pytest.fixture()
def shadow() -> ShadowWamBackend:
    return ShadowWamBackend()


@pytest.fixture()
def mock_backend() -> MockWamBackend:
    return MockWamBackend()


@pytest.fixture()
def bridge(safety) -> AdmissionBridge:
    return AdmissionBridge(safety, program_id='test-wam')
