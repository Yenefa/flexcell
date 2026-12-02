#!/usr/bin/env python3
"""Offline shadow run: fixture -> typed projection -> EXISTING SafetyLayer.admit().

No ROS node, no action goal, no robot motion and no model inference. This
script prints the exact admission records so a reviewer can see why each
action was allowed or rejected. It is safe to run with no simulator online.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src' / 'flexcell'))

from flexcell_safety.layer import SafetyLayer
from flexcell_safety.model import ObjectState, RobotSnapshot, WorldSnapshot
from flexcell_wam.backends import ShadowWamBackend
from flexcell_wam.bridge import AdmissionBridge
from flexcell_wam.fixture import fixture_sha256


def world() -> WorldSnapshot:
    robot = RobotSnapshot(
        joint_names=('joint1', 'joint2', 'joint3', 'joint4'),
        positions=(0.0, -0.6, 1.2, 0.0),
        ee_pose=(0.20, 0.0, 0.25, 0.0, 0.0, 0.0, 1.0),
        gripper_position=0.02, has_gripper_state=True)
    objects = {
        'target_box_a': ObjectState('target_box_a',
                                    (0.22, 0.0, 0.0175, 0.0, 0.0, 0.0, 1.0),
                                    (0.035, 0.035, 0.035), True),
        'target_box_b': ObjectState('target_box_b',
                                    (0.20, -0.18, 0.0175, 0.0, 0.0, 0.0, 1.0),
                                    (0.035, 0.035, 0.035), True),
    }
    return WorldSnapshot(revision=21, age_s=0.05, objects=objects, robot=robot,
                         carry_object=None, source='SIMULATION_GROUND_TRUTH')


def main() -> int:
    from flexcell_wam.types import Observation

    layout_path = ROOT / 'src' / 'flexcell' / 'flexcell_safety' / 'layout.json'
    safety = SafetyLayer.from_file(str(layout_path))
    observation = Observation(world=world(), instruction='put target_box_a into zone_1',
                              captured_wall_s=time.monotonic())
    backend = ShadowWamBackend()
    chunk = backend.predict(observation, observation.instruction)
    bridge = AdmissionBridge(safety, program_id='wam-shadow-offline')
    records = bridge.admit_chunk(chunk, observation)
    report = {
        'no_real_inference': True,
        'backend_capabilities': dict(backend.capabilities()),
        'fixture_sha256': fixture_sha256(),
        'observation_frame': observation.frame,
        'world_source': observation.world.source,
        'records': [record.to_dict() for record in records],
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    backend.close()
    return 0 if any(r.allowed for r in records) and any(not r.allowed for r in records) else 1


if __name__ == '__main__':
    raise SystemExit(main())
