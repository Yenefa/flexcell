"""Capability registry: what a program is allowed to ask the robot to do.

Contract: docs/evolution/ARCHITECTURE.md section 3.1 (frozen dataclass field
names, and the first batch of capabilities with fixed semantics). This module
is pure data plus validation: it imports nothing but the standard library, so
the runtime, the broker and the author can be reasoned about -- and
unit-tested -- without ROS, rclpy, a simulator or the safety layer.

A program never names a ROS action: it names a *capability* (pick, place, ...).
The broker is the only place that maps capability to action, so the frozen
action interface can evolve without rewriting authored programs.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, Iterable, Mapping, Optional, Tuple

# ---------------------------------------------------------------------------
# Broker-local error codes (1xxx). Skill/action codes (0..999) are passed
# through from the action result untouched, so a diagnosis can tell "the
# safety layer said no" from "the gripper said no".
# ---------------------------------------------------------------------------
ERR_NONE = 0
ERR_BROKER_INVALID_CAPABILITY = 1001
ERR_BROKER_INVALID_PARAMS = 1002
ERR_BROKER_UNKNOWN_ZONE = 1003
ERR_BROKER_SAFETY_REJECTED = 1004
ERR_BROKER_BACKEND_ERROR = 1005
ERR_BROKER_TIMEOUT = 1006
ERR_BROKER_POSTCONDITION_FAILED = 1007
ERR_BROKER_VERIFY_ERROR = 1008

ERROR_NAMES: Mapping[int, str] = {
    ERR_NONE: 'ERR_NONE',
    ERR_BROKER_INVALID_CAPABILITY: 'ERR_BROKER_INVALID_CAPABILITY',
    ERR_BROKER_INVALID_PARAMS: 'ERR_BROKER_INVALID_PARAMS',
    ERR_BROKER_UNKNOWN_ZONE: 'ERR_BROKER_UNKNOWN_ZONE',
    ERR_BROKER_SAFETY_REJECTED: 'ERR_BROKER_SAFETY_REJECTED',
    ERR_BROKER_BACKEND_ERROR: 'ERR_BROKER_BACKEND_ERROR',
    ERR_BROKER_TIMEOUT: 'ERR_BROKER_TIMEOUT',
    ERR_BROKER_POSTCONDITION_FAILED: 'ERR_BROKER_POSTCONDITION_FAILED',
    ERR_BROKER_VERIFY_ERROR: 'ERR_BROKER_VERIFY_ERROR',
}

# Terminal statuses a CapabilityResult may carry (contract section 3.1).
STATUS_ACCEPTED = 'ACCEPTED'
STATUS_EXECUTED = 'EXECUTED'
STATUS_REJECTED = 'REJECTED'
STATUS_FAILED = 'FAILED'
STATUS_TIMEOUT = 'TIMEOUT'
STATUS_ERROR = 'ERROR'
STATUSES = frozenset({STATUS_ACCEPTED, STATUS_EXECUTED, STATUS_REJECTED,
                      STATUS_FAILED, STATUS_TIMEOUT, STATUS_ERROR})

SAFETY_CLASS_MOTION = 'motion'
SAFETY_CLASS_SENSING = 'sensing'
SAFETY_CLASSES = frozenset({SAFETY_CLASS_MOTION, SAFETY_CLASS_SENSING})

PARAM_KINDS = frozenset({'str', 'int', 'float', 'bool', 'pose7'})


class ParamError(ValueError):
    """A capability call was rejected by the registry (bad name or params).

    Carries enough structure for the broker to build an honest CallRecord, and
    for the program author to be told *which* parameter broke and why.
    """

    def __init__(self, message: str, *, param: str = '',
                 code: int = ERR_BROKER_INVALID_PARAMS):
        super().__init__(message)
        self.param = param
        self.code = code


# ---------------------------------------------------------------------------
# Parameter and capability specification
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ParamSpec:
    """One declared parameter: type, range, required-ness, unit.

    'kind' is a *type tag*, not a Python type: it is what the JSON pipe can
    actually carry. 'pose7' means a 7-element x,y,z,qx,qy,qz,qw sequence in
    metres/radians, world frame.
    """

    name: str
    kind: str
    required: bool = True
    default: object = None
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    choices: Optional[Tuple[str, ...]] = None
    unit: str = ''
    description: str = ''

    def __post_init__(self) -> None:
        if self.kind not in PARAM_KINDS:
            raise ValueError('ParamSpec(%s): unknown kind %r' % (self.name, self.kind))
        if self.choices is not None and self.kind != 'str':
            raise ValueError('ParamSpec(%s): choices only apply to str' % self.name)


@dataclass(frozen=True)
class CapabilitySpec:
    """A capability: the program-facing name and what it promises.

    preconditions/postconditions are *semantic* names, not code: the safety
    layer adjudicates them (contract: "by L2"). The broker carries them into
    the evidence record and asks verify() about the postconditions -- it never
    decides them itself (invariant I4: a skill's self-report is not a verdict).
    """

    name: str
    action: str
    params: Mapping[str, ParamSpec]
    preconditions: Tuple[str, ...]
    postconditions: Tuple[str, ...]
    timeout_s: float
    safety_class: str

    def __post_init__(self) -> None:
        if self.safety_class not in SAFETY_CLASSES:
            raise ValueError('CapabilitySpec(%s): bad safety_class %r'
                             % (self.name, self.safety_class))
        if self.timeout_s <= 0:
            raise ValueError('CapabilitySpec(%s): timeout_s must be > 0' % self.name)

    @property
    def is_motion(self) -> bool:
        return self.safety_class == SAFETY_CLASS_MOTION

    def param(self, name: str) -> Optional[ParamSpec]:
        return self.params.get(name)

    @property
    def required_params(self) -> Tuple[str, ...]:
        return tuple(p.name for p in self.params.values() if p.required)


@dataclass(frozen=True)
class CapabilityCall:
    """What a program asked for. Only JSON scalars/lists/dicts may appear."""

    name: str
    params: Mapping[str, object] = field(default_factory=dict)
    request_id: str = ''

    def to_dict(self) -> Dict[str, object]:
        return {'name': self.name, 'params': dict(self.params),
                'request_id': self.request_id}


@dataclass
class CapabilityResult:
    """What came back. 'status' is the *terminal* state of this one call.

    The four-state distinction from contract section 3.4 lives in
    flexcell_agent.records.CallRecord (ACCEPTED / EXECUTED / VERIFIED, plus the
    program-level COMPLETED); 'status' here is the coarser value a program
    branches on. A call whose postconditions were all verified by the safety
    layer reports EXECUTED here and verified=True in 'data'.
    """

    ok: bool = False
    status: str = STATUS_FAILED
    error_code: int = ERR_NONE
    error_name: str = 'ERR_NONE'
    data: Mapping[str, object] = field(default_factory=dict)
    evidence_id: str = ''
    elapsed_s: float = 0.0

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            raise ValueError('CapabilityResult: bad status %r' % (self.status,))

    @property
    def detail(self) -> str:
        return str(self.data.get('detail', '')) if self.data else ''

    def to_dict(self) -> Dict[str, object]:
        return {
            'ok': bool(self.ok),
            'status': self.status,
            'error_code': int(self.error_code),
            'error_name': self.error_name,
            'data': jsonable(self.data),
            'evidence_id': self.evidence_id,
            'elapsed_s': round(float(self.elapsed_s), 6),
        }


# ---------------------------------------------------------------------------
# The first batch of capabilities (contract section 3.1, semantics fixed)
# ---------------------------------------------------------------------------
def _p(name, kind, required=True, default=None, minimum=None, maximum=None,
       choices=None, unit='', description=''):
    return ParamSpec(name=name, kind=kind, required=required, default=default,
                     minimum=minimum, maximum=maximum, choices=choices,
                     unit=unit, description=description)


_OBJECT_PARAM = _p('object_name', 'str',
                   description='object id as it appears in the world view')
_ZONE_PARAM = _p('zone', 'str',
                 description='zone name; the broker resolves it to a pose from layout.json')
_DEADLINE_PARAM = _p('deadline_ms', 'int', required=False, default=0, minimum=0,
                     maximum=600000, unit='ms', description='0 = server default')
_PROFILE_PARAM = _p('profile', 'str', required=False, default='demo_slow',
                    choices=('demo_veryslow', 'demo_slow', 'demo_default'),
                    description='named motion profile; raw scaling is never accepted')

CATALOG: Dict[str, CapabilitySpec] = {
    spec.name: spec for spec in (
        CapabilitySpec(
            name='observe',
            action='Observe',
            params={},
            preconditions=(),
            postconditions=('world_fresh',),
            timeout_s=15.0,
            safety_class=SAFETY_CLASS_SENSING,
        ),
        CapabilitySpec(
            name='pick',
            action='PickObject',
            params={'object_name': _OBJECT_PARAM, 'deadline_ms': _DEADLINE_PARAM},
            preconditions=('object_known',),
            postconditions=('object_carried',),
            timeout_s=60.0,
            safety_class=SAFETY_CLASS_MOTION,
        ),
        CapabilitySpec(
            name='place',
            action='PlaceObject',
            params={'object_name': _OBJECT_PARAM, 'zone': _ZONE_PARAM,
                    'deadline_ms': _DEADLINE_PARAM},
            preconditions=('object_carried', 'zone_known'),
            postconditions=('object_released', 'object_at_zone'),
            timeout_s=60.0,
            safety_class=SAFETY_CLASS_MOTION,
        ),
        CapabilitySpec(
            name='verify_at',
            action='VerifyObject',
            params={'object_name': _OBJECT_PARAM, 'zone': _ZONE_PARAM},
            preconditions=('zone_known',),
            # Judgement capability: its answer *is* a ground-truth pose check,
            # so it declares the postcondition it adjudicates and the broker
            # still asks the safety layer for the verdict (invariant I4).
            postconditions=('object_at_zone',),
            timeout_s=20.0,
            safety_class=SAFETY_CLASS_SENSING,
        ),
        CapabilitySpec(
            name='move_ee',
            action='MoveToPose',
            params={
                'x': _p('x', 'float', unit='m'), 'y': _p('y', 'float', unit='m'),
                'z': _p('z', 'float', unit='m'),
                'qx': _p('qx', 'float'), 'qy': _p('qy', 'float'),
                'qz': _p('qz', 'float'), 'qw': _p('qw', 'float'),
                'profile': _PROFILE_PARAM,
                'deadline_ms': _DEADLINE_PARAM,
            },
            preconditions=('world_fresh',),
            postconditions=('pose_reached',),
            timeout_s=60.0,
            safety_class=SAFETY_CLASS_MOTION,
        ),
    )
}

MOTION_CAPABILITIES = tuple(sorted(n for n, s in CATALOG.items() if s.is_motion))
SENSING_CAPABILITIES = tuple(sorted(n for n, s in CATALOG.items() if not s.is_motion))


def names() -> Tuple[str, ...]:
    return tuple(sorted(CATALOG))


def spec_for(name: str) -> CapabilitySpec:
    """Look a capability up, raising ParamError for unknown names."""
    spec = CATALOG.get(name)
    if spec is None:
        raise ParamError(
            'capability %r is not registered; available: %s'
            % (name, ', '.join(sorted(CATALOG))),
            code=ERR_BROKER_INVALID_CAPABILITY,
        )
    return spec


def is_motion(name: str) -> bool:
    spec = CATALOG.get(name)
    return bool(spec and spec.is_motion)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_scalar(p: ParamSpec, value: object) -> object:
    if p.kind == 'str':
        if not isinstance(value, str):
            raise ParamError('%s must be a string, got %s'
                             % (p.name, type(value).__name__), param=p.name)
        if p.choices is not None and value not in p.choices:
            raise ParamError('%s=%r is not one of %s'
                             % (p.name, value, list(p.choices)), param=p.name)
        return value
    if p.kind == 'bool':
        if not isinstance(value, bool):
            raise ParamError('%s must be a bool, got %s'
                             % (p.name, type(value).__name__), param=p.name)
        return value
    if p.kind == 'int':
        if isinstance(value, bool) or not isinstance(value, int):
            if _is_number(value) and float(value).is_integer():
                value = int(value)          # unit normalisation: 500.0 -> 500
            else:
                raise ParamError('%s must be an integer, got %r' % (p.name, value),
                                 param=p.name)
        return int(_check_range(p, int(value)))
    if p.kind == 'float':
        if not _is_number(value):
            raise ParamError('%s must be a number, got %s'
                             % (p.name, type(value).__name__), param=p.name)
        number = float(value)
        if not math.isfinite(number):
            raise ParamError('%s must be finite, got %r' % (p.name, value),
                             param=p.name)
        return float(_check_range(p, number))
    raise ParamError('%s has unsupported kind %r' % (p.name, p.kind),
                     param=p.name)  # pragma: no cover


def _check_range(p: ParamSpec, value):
    if p.minimum is not None and value < p.minimum:
        raise ParamError('%s=%r is below the minimum %r%s'
                         % (p.name, value, p.minimum, (' ' + p.unit) if p.unit else ''),
                         param=p.name)
    if p.maximum is not None and value > p.maximum:
        raise ParamError('%s=%r is above the maximum %r%s'
                         % (p.name, value, p.maximum, (' ' + p.unit) if p.unit else ''),
                         param=p.name)
    return value


def _check_pose(p: ParamSpec, value: object) -> Tuple[float, ...]:
    if isinstance(value, (list, tuple)) and len(value) == 7 and all(_is_number(v) for v in value):
        pose = tuple(float(v) for v in value)
        if not all(math.isfinite(v) for v in pose):
            raise ParamError('%s must contain finite numbers' % p.name, param=p.name)
        return pose
    raise ParamError('%s must be 7 numbers (x,y,z,qx,qy,qz,qw), got %r'
                     % (p.name, value), param=p.name)


def validate_params(spec: CapabilitySpec, params: Mapping[str, object]) -> Dict[str, object]:
    """Validate and normalise params for spec.

    Rejects, with a message that names the offending parameter: unknown
    parameters, missing required parameters, wrong types, out-of-range numbers
    and non-JSON values. Returns a plain dict with defaults filled in and
    numeric types normalised (int stays int, float becomes float).
    """
    if not isinstance(params, Mapping):
        raise ParamError('params must be a mapping, got %s' % type(params).__name__)
    unknown = [key for key in params if key not in spec.params]
    if unknown:
        raise ParamError(
            '%s does not accept parameter(s) %s; accepted: %s'
            % (spec.name, ', '.join(sorted(repr(k) for k in unknown)),
               ', '.join(sorted(spec.params))),
            param=str(unknown[0]),
        )
    resolved: Dict[str, object] = {}
    for p in spec.params.values():
        if p.name in params:
            value = params[p.name]
            resolved[p.name] = (_check_pose(p, value) if p.kind == 'pose7'
                                else _check_scalar(p, value))
        elif p.required:
            raise ParamError('%s requires parameter %r' % (spec.name, p.name),
                             param=p.name)
        else:
            resolved[p.name] = p.default
    return resolved


# ---------------------------------------------------------------------------
# JSON safety net used by records/runtime when serialising evidence
# ---------------------------------------------------------------------------
def jsonable(value: object) -> object:
    """Convert a payload to something JSON-serialisable, defensively."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Mapping):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [jsonable(v) for v in value]
    if hasattr(value, '__dataclass_fields__'):
        return {k: jsonable(getattr(value, k)) for k in value.__dataclass_fields__}
    return repr(value)


def describe_catalog(specs: Iterable[CapabilitySpec] = ()) -> str:
    """Human/LLM readable catalogue, used by the author prompt and the docs."""
    lines = []
    for spec in (list(specs) or list(CATALOG.values())):
        params = []
        for p in spec.params.values():
            bit = '%s: %s' % (p.name, p.kind)
            if not p.required:
                bit += ' = %r' % (p.default,)
            if p.unit:
                bit += ' [%s]' % p.unit
            params.append(bit)
        lines.append('%s(%s) -> postconditions: %s; class %s; timeout %.0fs'
                     % (spec.name, ', '.join(params) or '(no params)',
                        ', '.join(spec.postconditions) or '-',
                        spec.safety_class, spec.timeout_s))
    return '\n'.join(lines)
