"""Frozen shared data model: the only types that cross the L2/L3 boundary.

Owner: safety-verifier. Consumers: flexcell_agent (broker), scripts/evo.
Nothing in this module imports rclpy, ROS messages, numpy or the agent package:
every snapshot is plain data so the safety layer can be reasoned about and
unit-tested without a simulator.

Coordinates are metres in the world frame, angles radians, time seconds
(monotonic unless suffixed _wall).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Tuple

SCHEMA_VERSION = 1


@dataclass(frozen=True)
class ObjectState:
    name: str
    pose: Tuple[float, float, float, float, float, float, float]  # x,y,z,qx,qy,qz,qw
    size: Tuple[float, float, float]
    available: bool
    klass: str = 'box'
    pose_age_s: float = 0.0

    @property
    def position(self) -> Tuple[float, float, float]:
        return self.pose[0], self.pose[1], self.pose[2]


@dataclass(frozen=True)
class RobotSnapshot:
    joint_names: Tuple[str, ...]
    positions: Tuple[float, ...]
    ee_pose: Tuple[float, float, float, float, float, float, float]
    ee_frame: str = 'link5'
    gripper_position: float = 0.0
    has_gripper_state: bool = False

    @property
    def ee_position(self) -> Tuple[float, float, float]:
        return self.ee_pose[0], self.ee_pose[1], self.ee_pose[2]


@dataclass(frozen=True)
class WorldSnapshot:
    """One observation of the workcell.

    age_s is the age of the sample at the moment the decision is taken; the
    freshness check reads this field, never a timestamp the caller also
    supplied.
    """
    revision: int
    age_s: float
    objects: Mapping[str, ObjectState] = field(default_factory=dict)
    robot: RobotSnapshot | None = None
    carry_object: str | None = None
    source: str = 'SIMULATION_GROUND_TRUTH'

    def object(self, name: str) -> ObjectState | None:
        return self.objects.get(name)

    def is_fresh(self, max_age_s: float) -> bool:
        return 0.0 <= self.age_s <= max_age_s


@dataclass(frozen=True)
class ActionRequest:
    """What the broker wants to do after the program asked for it.

    resolved holds zone->pose expansion, clamping and unit normalisation
    already applied by the broker: the safety layer validates, it never
    silently repairs.
    """
    capability: str
    resolved: Mapping[str, object]
    request_id: str
    program_id: str
    simulated_s: float
    backend: str = 'sim'


@dataclass(frozen=True)
class CheckRecord:
    name: str
    passed: bool
    observed: object
    limit: object = None
    reason: str = ''


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    code: str
    detail: str = ''
    checks: Tuple[CheckRecord, ...] = ()

    @property
    def rejected_checks(self) -> Tuple[CheckRecord, ...]:
        return tuple(c for c in self.checks if not c.passed)


@dataclass(frozen=True)
class VerificationResult:
    verified: bool
    postcondition: str
    measured: Mapping[str, object]
    tolerance_m: float
    evidence_id: str
    reason: str = ''
    samples: int = 1


@dataclass(frozen=True)
class RobotLimits:
    joint_names: Tuple[str, ...]
    lower: Tuple[float, ...]
    upper: Tuple[float, ...]
    max_velocity: Tuple[float, ...]
    max_acceleration: Tuple[float, ...]
