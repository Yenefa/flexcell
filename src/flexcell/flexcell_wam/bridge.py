"""AdmissionBridge: every WAM action passes the EXISTING SafetyLayer.admit().

This module is a gate, not an executor. It does not import rclpy, ROS action
clients or the agent broker: it builds a frozen ActionRequest from the frozen
shared model, asks SafetyLayer.admit() for a verdict, and returns an evidence
record. An optional on_allowed callback exists for tests/benchmarks; production
execution must be wired through flexcell_agent.Broker by the integrator.

Rejects happen before safety (unknown backend, stale data, unprojectable
representation) and at safety (workspace/reach/collision/freshness/sim_only...).
All are records with a typed code; none is silently dropped.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Tuple

from flexcell_safety.model import ActionRequest, CheckRecord, Verdict, WorldSnapshot

from .errors import WamContractError, WamError, WamStale, WamUnknownBackend
from .projection import ProjectionResult, project_action
from .types import ActionChunk, Observation, WamAction


@dataclass(frozen=True)
class AdmissionRecord:
    """One action's journey through the bridge (including every rejection)."""

    index: int
    capability: str
    allowed: bool
    code: str
    detail: str
    stage: str
    checks: Tuple[Mapping[str, Any], ...] = ()
    resolved: Mapping[str, Any] = field(default_factory=dict)
    source_backend: str = ''
    source_kind: str = ''
    fixture_sha256: str = ''
    request_id: str = ''

    def to_dict(self) -> Dict[str, Any]:
        return {
            'index': self.index, 'capability': self.capability,
            'allowed': bool(self.allowed), 'code': self.code, 'detail': self.detail,
            'stage': self.stage, 'checks': [dict(c) for c in self.checks],
            'resolved': dict(self.resolved), 'source_backend': self.source_backend,
            'source_kind': self.source_kind, 'fixture_sha256': self.fixture_sha256,
            'request_id': self.request_id,
        }


def _check_dict(record: CheckRecord) -> Dict[str, Any]:
    return {'name': record.name, 'passed': bool(record.passed),
            'observed': record.observed, 'limit': record.limit,
            'reason': record.reason}


class AdmissionBridge:
    """Project a chunk and admit each action via SafetyLayer.admit()."""

    def __init__(self, safety: Any, *, program_id: str = 'wam-shadow',
                 known_backends: Sequence[str] = ('shadow_fixture', 'mock_backend'),
                 max_action_age_s: float = 1.0,
                 max_observation_age_s: float = 1.0,
                 layout: Any = None,
                 world_source: Optional[Callable[[], Optional[WorldSnapshot]]] = None,
                 on_allowed: Optional[Callable[[ActionRequest, Optional[WorldSnapshot], Any], Any]] = None,
                 projector: Callable[..., ProjectionResult] = project_action):
        self.safety = safety
        self.program_id = program_id
        self.known_backends = set(known_backends)
        self.max_action_age_s = float(max_action_age_s)
        self.max_observation_age_s = float(max_observation_age_s)
        self.layout = layout
        self.world_source = world_source
        self.on_allowed = on_allowed
        self.projector = projector
        self.records: Tuple[AdmissionRecord, ...] = ()

    def register_backend(self, name: str, capabilities: Optional[Mapping[str, object]] = None) -> None:
        """Explicitly allow an adapter (e.g. a configured HttpWamBackend)."""
        if not isinstance(name, str) or not name.strip():
            raise ValueError('backend name must be a non-empty string')
        self.known_backends.add(name)

    def _world(self, observation: Observation) -> Optional[WorldSnapshot]:
        if self.world_source is None:
            return observation.world
        try:
            return self.world_source() or observation.world
        except Exception:
            return observation.world

    def admit_chunk(self, chunk: ActionChunk, observation: Observation) -> Tuple[AdmissionRecord, ...]:
        """Admit every action in order; return one record per action."""
        if not isinstance(chunk, ActionChunk) or not isinstance(observation, Observation):
            raise TypeError('admit_chunk needs an ActionChunk and an Observation')
        records = []
        for action in chunk.actions:
            records.append(self.admit_action(action, observation, chunk))
        self.records = tuple(records)
        return self.records

    def admit_action(self, action: WamAction, observation: Observation,
                     chunk: Optional[ActionChunk] = None) -> AdmissionRecord:
        """One action: validate provenance/freshness, project, then ask L2."""
        backend = chunk.source_backend if chunk is not None else ''
        kind = chunk.source_kind if chunk is not None else ''
        digest = chunk.fixture_sha256 if chunk is not None else ''
        request_id = '%s:%s:%d' % (self.program_id, digest or backend or 'no-backend', action.index)

        def rejected(code: str, reason: str, stage: str, **extra: Any) -> AdmissionRecord:
            return AdmissionRecord(
                index=action.index, capability='', allowed=False, code=code,
                detail=reason, stage=stage, source_backend=backend,
                source_kind=kind, fixture_sha256=digest,
                request_id=request_id, **extra)

        # 1. Unknown backend is never admitted, even if the action looks safe.
        if backend not in self.known_backends:
            return rejected(
                'ERR_WAM_UNKNOWN_BACKEND',
                'backend %r is not registered with this bridge (known: %s)'
                % (backend, sorted(self.known_backends)), 'backend')
        # 2. Stale observation / stale chunk.
        now = time.monotonic()
        try:
            observation.validate_fresh(self.max_observation_age_s, now)
            if chunk is not None and chunk.age_s(now) > self.max_action_age_s:
                raise WamStale('action chunk is %.3fs old (max %.3fs)'
                               % (chunk.age_s(now), self.max_action_age_s))
        except WamContractError as exc:
            # A stale observation is a rejection, not a malformed request.
            return rejected('ERR_WAM_STALE', exc.message, 'freshness')
        except WamError as exc:
            return rejected(exc.code, exc.message, 'freshness')
        except Exception as exc:
            return rejected('ERR_WAM_CONTRACT',
                            '%s: %s' % (type(exc).__name__, exc), 'freshness')
        # 3. Projection: 6-DoF rpy / unreachable / gripper are typed rejects.
        try:
            projection = self.projector(action, observation, layout=self.layout)
        except WamError as exc:
            return rejected(exc.code, exc.message, 'projection')
        except Exception as exc:
            return rejected('ERR_WAM_PROJECTION',
                            '%s: %s' % (type(exc).__name__, exc), 'projection')
        # 4. The existing safety layer is authoritative. No bypass, no fallback.
        world = self._world(observation)
        robot = world.robot if world is not None else observation.robot
        request = ActionRequest(
            capability=projection.capability, resolved=dict(projection.resolved),
            request_id=request_id, program_id=self.program_id,
            simulated_s=float(observation.world.age_s), backend='sim')
        try:
            verdict: Verdict = self.safety.admit(request, world, robot)
            checks = tuple(_check_dict(item) for item in (getattr(verdict, 'checks', ()) or ()))
            allowed = bool(getattr(verdict, 'allowed', False))
            code = str(getattr(verdict, 'code', 'REJECT_UNKNOWN'))
            detail = str(getattr(verdict, 'detail', ''))
        except Exception as exc:
            checks, allowed = (), False
            code = 'ERR_WAM_SAFETY_EXCEPTION'
            detail = 'SafetyLayer.admit raised %s: %s' % (type(exc).__name__, exc)
        record = AdmissionRecord(
            index=action.index, capability=projection.capability,
            allowed=allowed, code=code, detail=detail,
            stage='none' if allowed else 'safety',
            checks=checks, resolved=dict(projection.resolved),
            source_backend=backend, source_kind=kind, fixture_sha256=digest,
            request_id=request_id)
        if allowed and self.on_allowed is not None:
            self.on_allowed(request, world, robot)
        return record
