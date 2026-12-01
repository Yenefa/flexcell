"""Capability Broker (L3): registry, zone resolution, safety gate, evidence.

Contract sections 3.1, 3.2 and 3.4. This is the only object that may turn a
CapabilityCall into a ROS goal, and it does so only after the independent safety
layer returns ALLOW (invariant I3). A skill's own SUCCESS is never the verdict:
the result is FAILED unless safety.verify() says the postconditions hold on a
ground-truth snapshot (invariant I4).

Everything below L3 sits behind SkillBackend:

  FakeBackend  pure Python, programmable success/failure/timeout, with a small
               simulated world that actually moves. No ROS import.
  RosBackend   lives in ros_backend.py (imported there, never here) so that
               importing this module never needs rclpy.

The broker deliberately does not import flexcell_safety.layer: any object with
admit()/verify() (including test/fake_safety.py) satisfies the contract.
"""

from __future__ import annotations

import inspect
import math
import time
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Deque, Dict, List, Mapping, Optional, Sequence, Tuple

from flexcell_safety.model import (
    ActionRequest, CheckRecord, ObjectState, RobotSnapshot,
    VerificationResult, Verdict, WorldSnapshot,
)

from .capabilities import (
    CATALOG, ERR_BROKER_BACKEND_ERROR, ERR_BROKER_INVALID_CAPABILITY,
    ERR_BROKER_INVALID_PARAMS, ERR_BROKER_POSTCONDITION_FAILED,
    ERR_BROKER_SAFETY_REJECTED, ERR_BROKER_TIMEOUT, ERR_BROKER_UNKNOWN_ZONE,
    ERR_NONE, STATUS_ERROR, STATUS_EXECUTED, STATUS_FAILED, STATUS_REJECTED,
    STATUS_TIMEOUT, CapabilityCall, CapabilityResult, CapabilitySpec,
    ParamError, jsonable, spec_for, validate_params,
)
from .layout import Layout, ZoneSpec, load_layout
from .records import CallRecord

ERR_BROKER_SAFETY_ERROR = 1009

DEFAULT_ROBOT = RobotSnapshot(
    joint_names=('joint1', 'joint2', 'joint3', 'joint4'),
    positions=(0.0, -0.6, 1.2, 0.0),
    ee_pose=(0.20, 0.0, 0.25, 0.0, 0.0, 0.0, 1.0),
)


# ---------------------------------------------------------------------------
# WorldView: the JSON observation a program can inspect
# ---------------------------------------------------------------------------
def world_view(world: Optional[WorldSnapshot]) -> Dict[str, object]:
    """Convert a ground-truth snapshot into the dict ctx.observe() returns."""
    if world is None:
        return {'revision': 0, 'age_s': -1.0, 'source': 'NO_SNAPSHOT',
                'objects': {}, 'robot': None, 'carry_object': None}
    objects: Dict[str, object] = {}
    for name, obj in world.objects.items():
        objects[name] = {
            'name': obj.name,
            'pose': list(obj.pose),
            'position': list(obj.position),
            'size': list(obj.size),
            'available': bool(obj.available),
            'klass': obj.klass,
            'pose_age_s': obj.pose_age_s,
        }
    robot = None
    if world.robot is not None:
        robot = {
            'ee_pose': list(world.robot.ee_pose),
            'ee_position': list(world.robot.ee_position),
            'joint_names': list(world.robot.joint_names),
            'positions': list(world.robot.positions),
            'gripper_position': world.robot.gripper_position,
            'has_gripper_state': world.robot.has_gripper_state,
        }
    return {
        'revision': world.revision, 'age_s': world.age_s, 'source': world.source,
        'objects': objects, 'robot': robot, 'carry_object': world.carry_object,
    }


def _verification_dict(result: VerificationResult) -> Dict[str, object]:
    return {
        'postcondition': result.postcondition,
        'verified': bool(result.verified),
        'measured': jsonable(result.measured),
        'tolerance_m': result.tolerance_m,
        'evidence_id': result.evidence_id,
        'reason': result.reason,
        'samples': result.samples,
    }


def _check_dict(record: CheckRecord) -> Dict[str, object]:
    return {'name': record.name, 'passed': bool(record.passed),
            'observed': jsonable(record.observed), 'limit': jsonable(record.limit),
            'reason': record.reason}


def _unit_quat(quat: Sequence[float]) -> Tuple[float, float, float, float]:
    q = [float(v) for v in quat]
    norm = math.sqrt(sum(v * v for v in q))
    if norm <= 1e-9:
        return (0.0, 0.0, 0.0, 1.0)
    return (q[0] / norm, q[1] / norm, q[2] / norm, q[3] / norm)


def _accepts_keyword(function: Any, name: str) -> bool:
    """True when callable accepts keyword 'name' (tolerates **kwargs and C funcs)."""
    try:
        parameters = inspect.signature(function).parameters
    except (TypeError, ValueError):
        return False
    if name in parameters:
        return True
    return any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values())


# ---------------------------------------------------------------------------
# Backend abstraction
# ---------------------------------------------------------------------------
@dataclass
class BackendResult:
    """Typed boundary from L1 to the broker; contains RAW skill fields too."""

    ok: bool = False
    data: Mapping[str, object] = field(default_factory=dict)
    error_code: int = ERR_NONE
    error_name: str = 'ERR_NONE'
    execution_started: bool = False
    timed_out: bool = False
    elapsed_s: float = 0.0
    detail: str = ''
    evidence_id: str = ''
    world_after: Optional[WorldSnapshot] = None


class SkillBackend(ABC):
    """Abstract L1 adapter. Implement execute(); optionally snapshot()."""

    backend_name = 'abstract'
    #: True only for a real-hardware adapter; the safety layer must refuse it
    #: (contract check 9, sim_only). Both FakeBackend and RosBackend drive the
    #: simulation stack, so both stay False.
    hardware = False

    @abstractmethod
    def execute(self, spec: CapabilitySpec, request: ActionRequest, *,
                timeout_s: float) -> BackendResult:
        """Send the goal and return its result (never a ROS message)."""

    def snapshot(self) -> Optional[WorldSnapshot]:
        return None


# ---------------------------------------------------------------------------
# Fake backend + fake world
# ---------------------------------------------------------------------------
@dataclass
class FakeWorld:
    """A small, mutable ground-truth model for offline tests and benchmarks."""

    objects: Dict[str, ObjectState] = field(default_factory=dict)
    robot: RobotSnapshot = DEFAULT_ROBOT
    carry_object: Optional[str] = None
    revision: int = 1
    age_s: float = 0.05
    source: str = 'SIMULATION_GROUND_TRUTH'
    layout: Optional[Layout] = None
    place_error_m: float = 0.0
    ee_error_m: float = 0.005

    @classmethod
    def create(cls, names: Sequence[str] = ('target_box_a', 'target_box_b'),
               *, layout: Optional[Layout] = None,
               positions: Optional[Mapping[str, Sequence[float]]] = None,
               age_s: float = 0.05) -> 'FakeWorld':
        objects = {}
        for index, name in enumerate(names):
            xyz = list((positions or {}).get(name, (0.18 + 0.06 * index, 0.0, 0.0175)))
            pose = tuple(xyz) + (0.0, 0.0, 0.0, 1.0)
            objects[name] = ObjectState(name=name, pose=pose, size=(0.035, 0.035, 0.035),
                                        available=True)
        return cls(objects=objects, layout=layout, age_s=age_s)

    def snapshot(self) -> WorldSnapshot:
        return WorldSnapshot(revision=self.revision, age_s=self.age_s,
                             objects=dict(self.objects), robot=self.robot,
                             carry_object=self.carry_object, source=self.source)

    def _bump(self) -> None:
        self.revision += 1
        self.age_s = 0.05

    def set_available(self, name: str, value: bool) -> None:
        obj = self.objects.get(name)
        if obj is not None:
            self.objects[name] = ObjectState(name=obj.name, pose=obj.pose,
                                             size=obj.size, available=value,
                                             klass=obj.klass, pose_age_s=0.0)
            self._bump()

    def set_pose(self, name: str, pose: Sequence[float]) -> None:
        obj = self.objects.get(name)
        if obj is not None:
            self.objects[name] = ObjectState(name=obj.name, pose=tuple(pose),
                                             size=obj.size, available=obj.available,
                                             klass=obj.klass, pose_age_s=0.0)
            self._bump()

    def apply(self, spec: CapabilitySpec, request: ActionRequest) -> None:
        """Mutate ground truth for a successful action."""
        resolved = request.resolved
        name = str(resolved.get('object_name', ''))
        if spec.name == 'pick' and name in self.objects:
            self.carry_object = name
            self.set_available(name, False)
        elif spec.name == 'place' and name in self.objects:
            target = resolved.get('place_pose')
            if target is not None:
                pose = list(target)
                pose[0] += self.place_error_m
                self.set_pose(name, pose)
            self.carry_object = None
            self.set_available(name, True)
        elif spec.name == 'move_ee':
            pose = tuple(float(resolved[k]) for k in
                         ('x', 'y', 'z', 'qx', 'qy', 'qz', 'qw'))
            shifted = list(pose)
            shifted[0] += self.ee_error_m
            self.robot = RobotSnapshot(joint_names=self.robot.joint_names,
                                       positions=self.robot.positions,
                                       ee_pose=tuple(shifted),
                                       ee_frame=self.robot.ee_frame,
                                       gripper_position=self.robot.gripper_position,
                                       has_gripper_state=self.robot.has_gripper_state)
            self._bump()


class FakeBackend(SkillBackend):
    """Programmable backend: success, typed failure, timeout or a lying skill.

    Behaviours: succeed (mutates world), lie (reports success without moving),
    fail (ERR_MOTION_FAILED), grasp_fail, not_carried, timeout, or a callable
    (spec, request, world) -> BackendResult.
    """

    backend_name = 'fake'

    def __init__(self, world: Optional[FakeWorld] = None, *,
                 script: Optional[Mapping[str, Sequence[Any]]] = None,
                 default: str = 'succeed', latency_s: float = 0.0):
        self.world = world or FakeWorld.create()
        self.default = default
        self.latency_s = float(latency_s)
        self.script: Dict[str, Deque[Any]] = {
            name: deque(items) for name, items in (script or {}).items()
        }
        self.calls: List[Tuple[str, Mapping[str, object]]] = []

    def set(self, capability: str, behaviour: Any) -> None:
        """Set the permanent behaviour of one capability."""
        self.script[capability] = deque([behaviour])

    def enqueue(self, capability: str, behaviour: Any) -> None:
        """Queue one behaviour for the next call to this capability."""
        self.script.setdefault(capability, deque()).append(behaviour)

    def snapshot(self) -> WorldSnapshot:
        return self.world.snapshot()

    def _behaviour(self, name: str) -> Any:
        queue = self.script.get(name)
        if not queue:
            return self.default
        item = queue.popleft()
        if len(queue) == 0:
            # A one-shot behaviour is consumed exactly once, then defaults apply.
            self.script.pop(name, None)
        return item

    def execute(self, spec: CapabilitySpec, request: ActionRequest, *,
                timeout_s: float) -> BackendResult:
        started = time.monotonic()
        self.calls.append((spec.name, dict(request.resolved)))
        behaviour = self._behaviour(spec.name)
        if self.latency_s:
            time.sleep(self.latency_s)
        evidence = 'fake:%s:%s' % (request.program_id, request.request_id)
        base = dict(ok=False, error_code=ERR_NONE, error_name='ERR_NONE',
                    execution_started=True, elapsed_s=time.monotonic() - started,
                    evidence_id=evidence)
        if callable(behaviour):
            custom = behaviour(spec, request, self.world)
            if not isinstance(custom, BackendResult):
                raise TypeError('a FakeBackend callable must return BackendResult')
            return custom
        if behaviour == 'timeout':
            return BackendResult(**dict(base, timed_out=True,
                                        error_code=ERR_BROKER_TIMEOUT,
                                        error_name='ERR_BROKER_TIMEOUT',
                                        evidence_id=evidence,
                                        detail='backend did not answer in time'))
        if behaviour == 'fail':
            return BackendResult(**dict(base, error_code=30,
                                        error_name='ERR_MOTION_FAILED',
                                        evidence_id=evidence,
                                        data={'error_code': 30, 'detail': 'fake motion failure'},
                                        detail='fake motion failure'))
        if behaviour == 'grasp_fail':
            return BackendResult(**dict(base, error_code=23,
                                        error_name='ERR_GRASP_FAILED',
                                        evidence_id=evidence,
                                        data={'error_code': 23, 'detail': 'fake grasp failure'},
                                        detail='fake grasp failure'))
        if behaviour == 'not_carried':
            return BackendResult(**dict(base, error_code=24,
                                        error_name='ERR_NOT_CARRIED',
                                        evidence_id=evidence,
                                        detail='fake: nothing is being carried'))
        if behaviour not in ('succeed', 'lie'):
            raise ValueError('unknown FakeBackend behaviour %r' % behaviour)
        if behaviour == 'succeed':
            self.world.apply(spec, request)
        name = str(request.resolved.get('object_name', ''))
        raw = {'detail': 'fake %s succeeded' % spec.name,
               'reported_status': 'SUCCESS', 'error_code': 0,
               'outcome': 0, 'status': 1, 'position_error_m': 0.0}
        if name and name in self.world.objects:
            pose = list(self.world.objects[name].pose)
            raw['object_pose_before'] = pose
            raw['object_pose_after'] = pose
        if spec.name == 'place':
            raw['released'] = True
            raw['position_error_m'] = self.world.place_error_m
        if spec.name == 'verify_at':
            raw['verified'] = True
            raw['position_error_m'] = 0.0
        if spec.name == 'move_ee':
            raw['has_reached_pose'] = True
            raw['position_error_m'] = self.world.ee_error_m
        if spec.name == 'observe':
            raw['world_revision'] = self.world.revision
        return BackendResult(ok=True, execution_started=True,
                             elapsed_s=time.monotonic() - started,
                             evidence_id=evidence, world_after=self.world.snapshot(),
                             data=raw)


# ---------------------------------------------------------------------------
# Broker
# ---------------------------------------------------------------------------
class Broker:
    """Validate -> resolve -> admit -> dispatch -> verify -> record.

    safety is duck-typed (admit/verify from contract 3.2). world_source is an
    optional zero-argument callable returning a WorldSnapshot; when absent the
    backend's snapshot() is used, and when that is absent the most recent
    snapshot is reused.
    """

    def __init__(self, safety: Any, backend: SkillBackend, *,
                 layout: Optional[Layout] = None,
                 program_id: str = 'program',
                 world_source: Optional[Callable[[], Optional[WorldSnapshot]]] = None,
                 catalog: Mapping[str, CapabilitySpec] = CATALOG,
                 clock: Callable[[], float] = time.monotonic,
                 call_timeout_s: float = 90.0):
        self.safety = safety
        self.backend = backend
        self.layout = layout or load_layout()
        self.program_id = program_id
        self.world_source = world_source
        self.catalog = catalog
        self.clock = clock
        self.call_timeout_s = float(call_timeout_s)
        self.records: List[CallRecord] = []
        self._last_world: Optional[WorldSnapshot] = None
        self._seq = 0
        self._last_record: Optional[CallRecord] = None
        # SafetyLayer.verify() may accept target_pose (its extension of the
        # frozen signature, needed for pose_reached). Detect instead of assume.
        self._verify_target_pose = _accepts_keyword(self.safety.verify, 'target_pose')

    @property
    def last_record(self) -> Optional[CallRecord]:
        return self._last_record

    def reset(self, program_id: str) -> None:
        """Start a new program: new evidence chain, no stale records."""
        self.program_id = program_id
        self.records.clear()
        self._last_record = None
        self._seq = 0

    def _world(self) -> Optional[WorldSnapshot]:
        source = self.world_source
        if source is None:
            candidate = getattr(self.backend, 'snapshot', None)
            source = candidate if callable(candidate) else None
        if source is not None:
            try:
                world = source()
            except Exception:
                world = None
            if world is not None:
                self._last_world = world
        return self._last_world

    def _finish(self, *, request_id, spec, params, resolved, status, error_code,
                error_name, data, elapsed, evidence_id, accepted=False,
                executed=False, verified=False, verdict_code='', verdict_detail='',
                checks=(), verification=()) -> CapabilityResult:
        record = CallRecord(
            request_id=request_id,
            name=spec.name if spec else '',
            action=spec.action if spec else '',
            params=jsonable(params), resolved=jsonable(resolved),
            accepted=bool(accepted), executed=bool(executed), verified=bool(verified),
            status=status, error_code=int(error_code), error_name=error_name,
            evidence_id=evidence_id, elapsed_s=elapsed,
            verdict_code=verdict_code, verdict_detail=verdict_detail,
            preconditions=tuple(spec.preconditions) if spec else (),
            postconditions=tuple(spec.postconditions) if spec else (),
            verification=tuple(verification), checks=tuple(checks),
            data=jsonable(data), adapter=getattr(self.backend, 'backend_name', ''),
        )
        self.records.append(record)
        self._last_record = record
        return CapabilityResult(ok=(status == STATUS_EXECUTED), status=status,
                                error_code=int(error_code), error_name=error_name,
                                data=jsonable(data), evidence_id=evidence_id,
                                elapsed_s=elapsed)

    def call(self, call: CapabilityCall) -> CapabilityResult:
        """Process one capability call. Expected failures are results, not raises."""
        start = self.clock()
        self._seq += 1
        request_id = call.request_id or ('rq-%04d' % self._seq)
        evidence_id = '%s:%s' % (self.program_id, request_id)
        params = dict(call.params) if isinstance(call.params, Mapping) else {}

        # 1. Registry: unknown capability is rejected before anything moves.
        try:
            spec = spec_for(call.name)
        except ParamError as exc:
            return self._finish(
                request_id=request_id, spec=None, params=params, resolved={},
                status=STATUS_REJECTED, error_code=exc.code,
                error_name='ERR_BROKER_INVALID_CAPABILITY',
                data={'detail': str(exc), 'requested_name': call.name},
                elapsed=self.clock() - start, evidence_id=evidence_id)

        # 2. Schema: required, type, range, choices, unknown parameters.
        try:
            resolved = validate_params(spec, params)
        except ParamError as exc:
            return self._finish(
                request_id=request_id, spec=spec, params=params, resolved={},
                status=STATUS_REJECTED, error_code=ERR_BROKER_INVALID_PARAMS,
                error_name='ERR_BROKER_INVALID_PARAMS',
                data={'detail': str(exc), 'parameter': exc.param},
                elapsed=self.clock() - start, evidence_id=evidence_id)

        # 3. Resolution and unit normalisation: the only place with coordinates.
        zone = resolved.get('zone')
        try:
            if zone is not None:
                if not self.layout.has_zone(str(zone)):
                    raise ParamError('zone %r is not declared in the layout' % zone,
                                     param='zone', code=ERR_BROKER_UNKNOWN_ZONE)
                zone_spec: ZoneSpec = self.layout.zone(str(zone))
                resolved['position_tolerance_m'] = zone_spec.tolerance_m
                resolved['zone_radius_m'] = zone_spec.radius_m
                if spec.name == 'place':
                    resolved['place_pose'] = list(zone_spec.pose)
                elif spec.name == 'verify_at':
                    resolved['expected_pose'] = list(zone_spec.pose)
            if spec.name == 'move_ee':
                pose = tuple(float(resolved[k]) for k in
                             ('x', 'y', 'z', 'qx', 'qy', 'qz', 'qw'))
                q = _unit_quat(pose[3:])
                resolved.update(x=pose[0], y=pose[1], z=pose[2],
                                qx=q[0], qy=q[1], qz=q[2], qw=q[3])
        except ParamError as exc:
            return self._finish(
                request_id=request_id, spec=spec, params=params, resolved=resolved,
                status=STATUS_REJECTED, error_code=exc.code,
                error_name='ERR_BROKER_UNKNOWN_ZONE',
                data={'detail': str(exc), 'parameter': exc.param},
                elapsed=self.clock() - start, evidence_id=evidence_id)

        world_before = self._world()
        robot = getattr(world_before, 'robot', None) if world_before is not None else None
        request = ActionRequest(capability=spec.name, resolved=resolved,
                                request_id=request_id, program_id=self.program_id,
                                simulated_s=self.clock() - start,
                                backend=('hardware'
                                         if getattr(self.backend, 'hardware', False)
                                         else 'sim'))

        # 4. Independent admission. REJECT means NO dispatch, full stop.
        try:
            verdict = self.safety.admit(request, world_before, robot)
        except Exception as exc:
            return self._finish(
                request_id=request_id, spec=spec, params=params, resolved=resolved,
                status=STATUS_ERROR, error_code=ERR_BROKER_SAFETY_ERROR,
                error_name='ERR_BROKER_SAFETY_ERROR',
                data={'detail': 'safety.admit() raised %s: %s'
                      % (type(exc).__name__, exc)},
                elapsed=self.clock() - start, evidence_id=evidence_id)
        checks = tuple(_check_dict(c) for c in getattr(verdict, 'checks', ()) or ())
        if not verdict.allowed:
            code_name = str(getattr(verdict, 'code', 'REJECT_UNKNOWN'))
            return self._finish(
                request_id=request_id, spec=spec, params=params, resolved=resolved,
                status=STATUS_REJECTED, error_code=ERR_BROKER_SAFETY_REJECTED,
                error_name=(code_name if code_name.startswith('REJECT')
                            else 'ERR_SAFETY_REJECTED'),
                data={'detail': getattr(verdict, 'detail', '')},
                elapsed=self.clock() - start, evidence_id=evidence_id,
                verdict_code=code_name, verdict_detail=str(getattr(verdict, 'detail', '')),
                checks=checks)

        # 5. Dispatch. ACCEPTED = ALLOW plus a goal actually handed to L1.
        dispatch_attempted = False
        try:
            dispatch_attempted = True
            backend_result = self.backend.execute(
                spec, request, timeout_s=min(spec.timeout_s, self.call_timeout_s))
        except Exception as exc:
            return self._finish(
                request_id=request_id, spec=spec, params=params, resolved=resolved,
                status=STATUS_ERROR, error_code=ERR_BROKER_BACKEND_ERROR,
                error_name='ERR_BROKER_BACKEND_ERROR',
                data={'detail': 'backend raised %s: %s' % (type(exc).__name__, exc)},
                elapsed=self.clock() - start, evidence_id=evidence_id,
                accepted=dispatch_attempted, verdict_code=getattr(verdict, 'code', 'OK'),
                checks=checks)

        accepted = dispatch_attempted
        executed = bool(backend_result.execution_started)
        elapsed = self.clock() - start
        if backend_result.evidence_id:
            evidence_id = backend_result.evidence_id
        data: Dict[str, object] = dict(backend_result.data or {})
        world_after = backend_result.world_after or self._world()
        if world_after is not None:
            self._last_world = world_after
        view = world_view(world_after)
        if spec.name == 'observe':
            merged = dict(view)
            merged.update(data)
            data = merged
        else:
            data['world'] = view
        # Raw skill fields survive untouched (Lead's downstream evidence chain).
        data['error_code'] = backend_result.error_code
        data['evidence_id'] = backend_result.evidence_id or evidence_id
        data['action_elapsed_s'] = backend_result.elapsed_s
        data['detail'] = backend_result.detail or data.get('detail', '')

        if backend_result.timed_out:
            return self._finish(
                request_id=request_id, spec=spec, params=params, resolved=resolved,
                status=STATUS_TIMEOUT,
                error_code=backend_result.error_code or ERR_BROKER_TIMEOUT,
                error_name=backend_result.error_name or 'ERR_BROKER_TIMEOUT',
                data=data, elapsed=elapsed, evidence_id=evidence_id,
                accepted=accepted, executed=executed,
                verdict_code=getattr(verdict, 'code', 'OK'), checks=checks)

        if not backend_result.ok:
            return self._finish(
                request_id=request_id, spec=spec, params=params, resolved=resolved,
                status=STATUS_FAILED, error_code=backend_result.error_code,
                error_name=backend_result.error_name, data=data, elapsed=elapsed,
                evidence_id=evidence_id, accepted=accepted, executed=executed,
                verdict_code=getattr(verdict, 'code', 'OK'), checks=checks)

        # 6. Postconditions: safety judges ground truth, not the skill's claim.
        verification: List[Dict[str, object]] = []
        verified = True
        # Tolerance ownership: with a zone the layout's zone tolerance applies;
        # without one pass None so the safety layer uses its own layout values.
        tolerance = (self.layout.tolerance_for(str(zone))
                     if zone is not None else None)
        target_pose = None
        if spec.name == 'move_ee':
            target_pose = [float(resolved[k]) for k in
                           ('x', 'y', 'z', 'qx', 'qy', 'qz', 'qw')]
        elif zone is not None:
            target_pose = list(self.layout.zone(str(zone)).pose)
        for postcondition in spec.postconditions:
            kwargs: Dict[str, object] = {
                'object_name': (str(resolved.get('object_name') or '') or None),
                'zone': (str(zone) if zone is not None else None),
                'world_before': world_before, 'world_after': world_after,
                'tolerance_m': tolerance,
            }
            if target_pose is not None and self._verify_target_pose:
                kwargs['target_pose'] = target_pose
            try:
                outcome = self.safety.verify(postcondition, **kwargs)
                item = _verification_dict(outcome)
            except Exception as exc:
                verified = False
                item = {'postcondition': postcondition, 'verified': False,
                        'measured': {}, 'tolerance_m': tolerance,
                        'evidence_id': evidence_id,
                        'reason': 'safety.verify() raised %s: %s'
                                  % (type(exc).__name__, exc), 'samples': 0}
            verification.append(item)
            verified = verified and bool(item['verified'])

        data['verified'] = bool(verified)
        data['postcondition_results'] = [dict(v) for v in verification]
        status = STATUS_EXECUTED if verified else STATUS_FAILED
        return self._finish(
            request_id=request_id, spec=spec, params=params, resolved=resolved,
            status=status,
            error_code=ERR_NONE if verified else ERR_BROKER_POSTCONDITION_FAILED,
            error_name='ERR_NONE' if verified else 'ERR_POSTCONDITION_FAILED',
            data=data, elapsed=elapsed, evidence_id=evidence_id,
            accepted=accepted, executed=executed, verified=verified,
            verdict_code=getattr(verdict, 'code', 'OK'), checks=checks,
            verification=verification)
