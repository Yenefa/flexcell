"""Observations and action chunks for the WAM adapter (pure Python data).

Every geometric quantity carries its coordinate frame and its provenance.
Nothing in this module imports rclpy, ROS messages, numpy or a model runtime;
the frozen shared model types from flexcell_safety are plain dataclasses.

No claim of model inference is made anywhere here: source_kind / source_backend
are mandatory and are copied verbatim into the evidence records.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional, Tuple

from flexcell_safety.model import WorldSnapshot

from .errors import WamContractError

SCHEMA_VERSION = 1

# Frames are explicit strings, never implicit. Cartesian targets use WORLD;
# deltas are expressed in the world axes; joint/gripper values name their own
# coordinate space. A backend that cannot name its frame fails validation.
WORLD_FRAME = 'world'
EE_FRAME = 'end_effector_link'
CAMERA_FRAME = 'camera_color_optical_frame'
JOINT_FRAME = 'joint_space'
GRIPPER_FRAME = 'gripper_joint'
FRAMES = frozenset({WORLD_FRAME, EE_FRAME, CAMERA_FRAME, JOINT_FRAME, GRIPPER_FRAME})

# Representation -> exact value length. A representation is NEVER inferred
# from a vector length: 6-DoF rpy is a distinct value that must be rejected.
EEF_SE3 = 'eef_se3'                     # x,y,z,qx,qy,qz,qw (quaternion)
EEF_SE3_RPY = 'eef_se3_rpy'             # x,y,z,roll,pitch,yaw -> explicitly rejected
EEF_DELTA_SE3 = 'eef_delta_se3'         # dx,dy,dz,dqx,dqy,dqz,dqw
JOINT_POSITIONS = 'joint_positions'     # joint values in joint_space
GRIPPER_APERTURE = 'gripper_aperture'   # aperture scalar in gripper_joint
REPRESENTATIONS = frozenset({EEF_SE3, EEF_SE3_RPY, EEF_DELTA_SE3,
                             JOINT_POSITIONS, GRIPPER_APERTURE})
VALUE_LENGTHS: Mapping[str, int] = {
    EEF_SE3: 7, EEF_SE3_RPY: 6, EEF_DELTA_SE3: 7,
    JOINT_POSITIONS: 4, GRIPPER_APERTURE: 1,
}

DEFAULT_FIELD_SOURCES: Mapping[str, str] = {
    'world.objects': 'flexcell_safety.model.WorldSnapshot.objects (SIMULATION_GROUND_TRUTH)',
    'world.robot': 'flexcell_safety.model.WorldSnapshot.robot',
    'world.age_s': 'flexcell_safety.model.WorldSnapshot.age_s (sample age at decision time)',
    'instruction': 'caller-provided natural language text (never fabricated by a backend)',
    'frame': 'caller-declared frame; Cartesian targets must be "world"',
    'captured_wall_s': 'time.monotonic() in the process that constructed Observation',
}


def _finite(values: Any) -> bool:
    if not isinstance(values, (list, tuple)):
        return False
    return all(isinstance(v, (int, float)) and not isinstance(v, bool)
               and math.isfinite(float(v)) for v in values)


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if hasattr(value, '__dataclass_fields__'):
        return {k: _jsonable(getattr(value, k)) for k in value.__dataclass_fields__}
    return repr(value)


@dataclass(frozen=True)
class Observation:
    """Ground-truth world + instruction, with explicit frame and field provenance.

    This is the only input a WamBackend.predict() receives. The world snapshot
    comes from the independent safety layer's frozen model; a backend cannot
    invent its own perception.
    """

    world: WorldSnapshot
    instruction: str
    frame: str = WORLD_FRAME
    captured_wall_s: float = field(default_factory=time.monotonic)
    source: Mapping[str, str] = field(default_factory=lambda: dict(DEFAULT_FIELD_SOURCES))
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.world, WorldSnapshot):
            raise WamContractError('Observation.world must be a WorldSnapshot')
        if not isinstance(self.instruction, str) or not self.instruction.strip():
            raise WamContractError('Observation.instruction must be a non-empty string')
        if self.frame not in FRAMES:
            raise WamContractError('unknown Observation.frame %r (allowed: %s)'
                                   % (self.frame, sorted(FRAMES)))
        if not isinstance(self.captured_wall_s, (int, float)) or not math.isfinite(self.captured_wall_s):
            raise WamContractError('captured_wall_s must be a finite monotonic timestamp')
        if self.captured_wall_s < 0:
            raise WamContractError('captured_wall_s must be non-negative')
        if not isinstance(self.source, Mapping) or not self.source:
            raise WamContractError('Observation.source must name where every field came from')
        if self.schema_version != SCHEMA_VERSION:
            raise WamContractError('unsupported Observation schema_version %r' % self.schema_version)

    @property
    def robot(self):
        return self.world.robot

    def age_s(self, now: Optional[float] = None) -> float:
        return max(0.0, (time.monotonic() if now is None else now) - self.captured_wall_s)

    def validate_fresh(self, max_age_s: float, now: Optional[float] = None) -> None:
        if max_age_s <= 0:
            raise WamContractError('max_age_s must be > 0')
        if self.world.age_s < 0 or self.world.age_s > max_age_s:
            raise WamContractError('WorldSnapshot.age_s=%s outside [0, %s]'
                                   % (self.world.age_s, max_age_s))
        if self.age_s(now) > max_age_s:
            raise WamContractError('Observation is %ss old (max %ss)'
                                   % (round(self.age_s(now), 3), max_age_s))

    def to_dict(self) -> Dict[str, Any]:
        """JSON-safe view for an HTTP backend. No ROS message crosses this line."""
        world = self.world
        return {
            'schema_version': self.schema_version,
            'instruction': self.instruction,
            'frame': self.frame,
            'captured_wall_s': self.captured_wall_s,
            'age_s': world.age_s,
            'revision': world.revision,
            'source_of_fields': dict(self.source),
            'world_source': world.source,
            'objects': {
                name: {'position': list(obj.position), 'pose': list(obj.pose),
                       'available': obj.available, 'size': list(obj.size),
                       'klass': obj.klass, 'pose_age_s': obj.pose_age_s}
                for name, obj in world.objects.items()
            },
            'carry_object': world.carry_object,
            'robot': None if world.robot is None else {
                'ee_pose': list(world.robot.ee_pose),
                'ee_frame': world.robot.ee_frame,
                'joint_names': list(world.robot.joint_names),
                'positions': list(world.robot.positions),
                'gripper_position': world.robot.gripper_position,
                'has_gripper_state': world.robot.has_gripper_state,
            },
        }


@dataclass(frozen=True)
class WamAction:
    """One action in a chunk. Representation and frame are mandatory."""

    index: int
    representation: str
    values: Tuple[float, ...]
    frame: str
    dt_s: float
    source: str
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.index, int) or self.index < 0:
            raise WamContractError('WamAction.index must be a non-negative int')
        if self.representation not in REPRESENTATIONS:
            raise WamContractError('unknown action representation %r (allowed: %s)'
                                   % (self.representation, sorted(REPRESENTATIONS)))
        expected = VALUE_LENGTHS[self.representation]
        if len(self.values) != expected or not _finite(self.values):
            raise WamContractError('%s needs exactly %d finite numbers, got %r'
                                   % (self.representation, expected, self.values))
        if self.frame not in FRAMES:
            raise WamContractError('unknown action frame %r (allowed: %s)'
                                   % (self.frame, sorted(FRAMES)))
        if not isinstance(self.dt_s, (int, float)) or self.dt_s <= 0:
            raise WamContractError('action dt_s must be > 0')
        if not isinstance(self.source, str) or not self.source.strip():
            raise WamContractError('each action must declare its source (no anonymous actions)')

    def to_dict(self) -> Dict[str, Any]:
        return {'index': self.index, 'representation': self.representation,
                'values': list(self.values), 'frame': self.frame, 'dt_s': self.dt_s,
                'source': self.source, 'metadata': _jsonable(self.metadata)}


@dataclass(frozen=True)
class ActionChunk:
    """A horizon of actions, each explicit about representation and frame.

    source_backend/source_kind are mandatory: a chunk without provenance is
    rejected, so a fixture can never be mistaken for model inference.
    """

    actions: Tuple[WamAction, ...]
    horizon: int
    dt_s: float
    frame: str
    source_backend: str
    source_kind: str
    instruction: str = ''
    created_wall_s: float = field(default_factory=time.monotonic)
    fixture_sha256: str = ''
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.actions or self.horizon != len(self.actions):
            raise WamContractError('ActionChunk.horizon %s does not match %d actions'
                                   % (self.horizon, len(self.actions)))
        if not isinstance(self.dt_s, (int, float)) or self.dt_s <= 0:
            raise WamContractError('ActionChunk.dt_s must be > 0')
        if self.frame not in FRAMES:
            raise WamContractError('unknown ActionChunk.frame %r' % (self.frame,))
        for index, action in enumerate(self.actions):
            if not isinstance(action, WamAction):
                raise WamContractError('action %d is not a WamAction' % index)
            if action.index != index:
                raise WamContractError('action index %d does not match position %d'
                                       % (action.index, index))
            if not math.isclose(action.dt_s, float(self.dt_s), rel_tol=1e-9, abs_tol=1e-12):
                raise WamContractError('action %d dt_s differs from chunk dt_s' % index)
        if not isinstance(self.source_backend, str) or not self.source_backend.strip():
            raise WamContractError('ActionChunk.source_backend is mandatory')
        if not isinstance(self.source_kind, str) or not self.source_kind.strip():
            raise WamContractError('ActionChunk.source_kind is mandatory')
        if self.schema_version != SCHEMA_VERSION:
            raise WamContractError('unsupported ActionChunk schema_version %r'
                                   % self.schema_version)

    def age_s(self, now: Optional[float] = None) -> float:
        return max(0.0, (time.monotonic() if now is None else now) - self.created_wall_s)

    def to_dict(self) -> Dict[str, Any]:
        return {
            'schema_version': self.schema_version,
            'horizon': self.horizon,
            'dt_s': self.dt_s,
            'frame': self.frame,
            'source_backend': self.source_backend,
            'source_kind': self.source_kind,
            'instruction': self.instruction,
            'created_wall_s': self.created_wall_s,
            'fixture_sha256': self.fixture_sha256,
            'actions': [a.to_dict() for a in self.actions],
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> 'ActionChunk':
        """Strict reconstruction for the HTTP adapter; never guesses fields."""
        if not isinstance(payload, Mapping):
            raise WamContractError('ActionChunk payload must be a mapping')
        required = ('horizon', 'dt_s', 'frame', 'source_backend', 'source_kind', 'actions')
        missing = [key for key in required if key not in payload]
        if missing:
            raise WamContractError('ActionChunk payload missing %s' % ', '.join(missing))
        actions = []
        for index, raw in enumerate(payload['actions']):
            if not isinstance(raw, Mapping):
                raise WamContractError('action %d is not an object' % index)
            actions.append(WamAction(
                index=int(raw.get('index', index)),
                representation=str(raw['representation']),
                values=tuple(float(v) for v in raw['values']),
                frame=str(raw['frame']),
                dt_s=float(raw['dt_s']),
                source=str(raw['source']),
                metadata=dict(raw.get('metadata') or {}),
            ))
        return cls(
            actions=tuple(actions), horizon=int(payload['horizon']),
            dt_s=float(payload['dt_s']), frame=str(payload['frame']),
            source_backend=str(payload['source_backend']),
            source_kind=str(payload['source_kind']),
            instruction=str(payload.get('instruction', '')),
            created_wall_s=float(payload.get('created_wall_s', time.monotonic())),
            fixture_sha256=str(payload.get('fixture_sha256', '')),
            schema_version=int(payload.get('schema_version', SCHEMA_VERSION)),
        )
