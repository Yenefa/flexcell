"""Project WAM action representations onto OMX's 4-DOF + gripper space.

Hard rules (all enforced with typed errors, never by silent conversion):

* a 6-DoF roll/pitch/yaw action is REJECTED. OMX has four revolute joints and
  a prismatic gripper; there is no wrist to command an arbitrary rpy, and
  quietly reinterpreting rpy as a quaternion would be a lie in the evidence.
* a non-unit quaternion is REJECTED (the agent broker normalises its own
  numeric input, but a WAM backend must state a valid orientation).
* a non-identity orientation is REJECTED: not reachable on this arm.
* a target beyond the declared kinematic reach is REJECTED before safety.
* standalone gripper aperture is REJECTED: gripper state is owned by the
  registered pick/place capabilities, not by an unadmitted raw command.

The projection output is an ActionRequest-shaped resolved mapping; the
AdmissionBridge is the only place that sends it to SafetyLayer.admit().
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence, Tuple

from flexcell_safety.model import RobotSnapshot

from .errors import (
    WamGripRequiresSkill, WamNonUnitQuaternion, WamOrientationUnreachable,
    WamOutOfReach, WamProjectionRejected, WamRpyUnsupported,
)
from .types import (
    EEF_DELTA_SE3, EEF_SE3, EEF_SE3_RPY, GRIPPER_APERTURE, JOINT_POSITIONS,
    WORLD_FRAME, ActionChunk, Observation, WamAction,
)

# OMX chain: 0.012 + 0.1302 + 0.124 + 0.126 m (open_manipulator_x.urdf),
# recorded in flexcell_safety/layout.json notes. IK reachability remains
# MoveToPose's job; this is a coarse pre-filter, not an IK solver.
DEFAULT_MAX_REACH_M = 0.392
DEFAULT_BASE = (0.0, 0.0, 0.0)
DEFAULT_PROFILE = 'demo_slow'
IDENTITY_Q = (0.0, 0.0, 0.0, 1.0)


@dataclass(frozen=True)
class ProjectionResult:
    """One admitted-for-safety Cartesian/joint target, with audit notes."""

    capability: str
    resolved: Mapping[str, Any]
    notes: Tuple[str, ...] = ()
    orientation_enforced: bool = False


def _quaternion_angle(q: Sequence[float]) -> float:
    return 2.0 * math.acos(min(1.0, abs(float(q[3]))))


def _target_for(action: WamAction, observation: Observation,
                max_reach_m: float) -> Tuple[Tuple[float, float, float], Tuple[str, ...]]:
    values = tuple(float(v) for v in action.values)
    notes: list[str] = []

    if action.representation == EEF_SE3_RPY:
        raise WamRpyUnsupported(
            '6-DoF rpy action is not admissible on OMX (4 revolute + gripper); '
            'supply a unit quaternion pose or a joint-space target instead',
            detail={'representation': action.representation, 'values': list(values)})
    if action.representation == EEF_SE3:
        q = values[3:]
        norm = math.sqrt(sum(v * v for v in q))
        if abs(norm - 1.0) > 1e-3:
            raise WamNonUnitQuaternion(
                'action quaternion norm %.6f is not 1; no silent renormalisation'
                % norm, detail={'values': list(values)})
        if _quaternion_angle(q) > 0.05:
            raise WamOrientationUnreachable(
                'orientation %.3f rad away from identity cannot be executed by a 4-DOF arm'
                % _quaternion_angle(q),
                detail={'quaternion': list(q)})
        notes.append('quaternion identity within 0.05 rad; orientation not enforced')
        return (values[0], values[1], values[2]), tuple(notes)
    if action.representation == EEF_DELTA_SE3:
        if any(abs(v) > 1e-6 for v in values[3:]):
            raise WamOrientationUnreachable(
                'rotation delta in a WAM action is not executable on OMX',
                detail={'rotation_delta': list(values[3:])})
        robot: Optional[RobotSnapshot] = observation.robot
        if robot is None:
            raise WamProjectionRejected('delta action needs a robot state in the observation')
        origin = robot.ee_position
        target = (float(origin[0]) + values[0], float(origin[1]) + values[1],
                  float(origin[2]) + values[2])
        notes.append('delta expressed in %s axes from RobotSnapshot.ee_pose' % action.frame)
        return target, tuple(notes)
    if action.representation == JOINT_POSITIONS:
        raw_target = action.metadata.get('target_position')
        if (not isinstance(raw_target, (list, tuple)) or len(raw_target) != 3
                or not all(isinstance(v, (int, float)) for v in raw_target)):
            raise WamProjectionRejected(
                'joint-space action needs metadata.target_position (3 numbers) '
                'for the workspace safety check; OMX FK is not simulated here')
        notes.append('joint targets declared; workspace check uses metadata.target_position')
        return (float(raw_target[0]), float(raw_target[1]), float(raw_target[2])), tuple(notes)
    if action.representation == GRIPPER_APERTURE:
        raise WamGripRequiresSkill(
            'standalone gripper aperture is not an admitted capability; '
            'route grasping through pick/place in flexcell_agent')
    raise WamProjectionRejected('unhandled action representation %r' % action.representation)


def project_action(action: WamAction, observation: Observation, *,
                   max_reach_m: float = DEFAULT_MAX_REACH_M,
                   base: Sequence[float] = DEFAULT_BASE,
                   profile: str = DEFAULT_PROFILE,
                   layout: Any = None) -> ProjectionResult:
    """Project one action; raise a typed WamRejected subclass for any violation."""
    if (action.representation in (EEF_SE3, EEF_SE3_RPY, EEF_DELTA_SE3)
            and action.frame != observation.frame):
        raise WamProjectionRejected('action frame %r does not match observation frame %r'
                                    % (action.frame, observation.frame))
    target, notes = _target_for(action, observation, max_reach_m)
    reach = math.sqrt(sum((target[i] - float(base[i])) ** 2 for i in range(3)))
    if reach > max_reach_m:
        raise WamOutOfReach(
            'target %s is %.4f m from base, beyond declared reach %.4f m'
            % (list(target), reach, max_reach_m),
            detail={'target_position_m': list(target), 'reach_m': reach,
                    'limit_m': max_reach_m})
    resolved: dict[str, Any] = {
        'x': target[0], 'y': target[1], 'z': target[2],
        'qx': IDENTITY_Q[0], 'qy': IDENTITY_Q[1],
        'qz': IDENTITY_Q[2], 'qw': IDENTITY_Q[3],
        'target_position': list(target),
        'profile': profile,
        'deadline_ms': 0,
        # Audit fields: the safety layer ignores unknown keys, but the record
        # must say which representation/frame/source produced this target.
        'action_representation': action.representation,
        'action_frame': action.frame,
        'action_source': action.source,
    }
    if action.representation == JOINT_POSITIONS:
        names = tuple(observation.world.robot.joint_names) if observation.robot else ()
        arm_names = [name for name in names if name.startswith('joint') and 'gripper' not in name][:4]
        resolved['joint_targets'] = {
            name: float(value) for name, value in zip(arm_names or
                                                     ('joint1', 'joint2', 'joint3', 'joint4'),
                                                     action.values)
        }
    return ProjectionResult(capability='move_ee', resolved=resolved,
                            notes=notes, orientation_enforced=False)


def project_chunk(chunk: ActionChunk, observation: Observation, **kwargs: Any):
    """Project every action, keeping indices for the admission record."""
    return [(action.index, project_action(action, observation, **kwargs))
            for action in chunk.actions]
