"""Deterministic stand-in for flexcell_safety.layer.SafetyLayer.

Same signatures as contract section 3.2. Used by the agent's offline tests
until (and alongside) the real safety layer; it applies the declared checks
on the frozen model types and never imports the agent package.

It can also be told to reject or to fail verification, which is what the
broker unit tests use to prove that a REJECT is never dispatched and that a
skill reporting SUCCESS is not itself a verdict.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional

from flexcell_safety.model import (
    ActionRequest, CheckRecord, RobotSnapshot, VerificationResult, Verdict,
    WorldSnapshot,
)


def _distance(a, b) -> float:
    return math.sqrt(sum((float(x) - float(y)) ** 2 for x, y in zip(a, b)))


@dataclass
class FakeSafety:
    """Configurable all-Allow/all-Verify safety layer (contract 3.2)."""

    reject_code: str = ''
    verify_ok: Optional[bool] = None
    max_age_s: float = 1.0
    tolerance_m: float = 0.06
    max_motion_per_10s: int = 10
    layout: object = None
    admitted: List[ActionRequest] = field(default_factory=list)
    verified: List[str] = field(default_factory=list)
    _motion_times: List[float] = field(default_factory=list)

    def admit(self, req: ActionRequest, world: Optional[WorldSnapshot],
              robot: Optional[RobotSnapshot]) -> Verdict:
        checks: List[CheckRecord] = []
        if self.reject_code:
            checks.append(CheckRecord(name='injected_reject', passed=False,
                                      observed=self.reject_code, limit='OK',
                                      reason='injected by the test'))
            return Verdict(allowed=False, code=self.reject_code,
                           detail='injected fake rejection', checks=tuple(checks))
        age = float(getattr(world, 'age_s', 999.0)) if world is not None else 999.0
        checks.append(CheckRecord(name='freshness', passed=0.0 <= age <= self.max_age_s,
                                  observed=age, limit=self.max_age_s))
        if req.capability in ('pick', 'place', 'verify_at'):
            name = str(req.resolved.get('object_name', ''))
            known = world is not None and name in world.objects
            checks.append(CheckRecord(name='object_known', passed=bool(known),
                                      observed=name, limit='available object'))
        if req.capability in ('pick', 'place', 'move_ee'):
            target = None
            if req.capability == 'place':
                target = req.resolved.get('place_pose')
            elif req.capability == 'move_ee':
                target = [req.resolved.get(k) for k in
                          ('x', 'y', 'z', 'qx', 'qy', 'qz', 'qw')]
            elif world is not None:
                obj = world.objects.get(str(req.resolved.get('object_name', '')))
                target = obj.pose if obj is not None else None
            if target is not None and self.layout is not None:
                box = getattr(self.layout, 'workspace', None)
                if box is not None and hasattr(box, 'contains'):
                    inside = bool(box.contains(list(target)[:3]))
                    checks.append(CheckRecord(name='workspace_box', passed=inside,
                                              observed=list(target)[:3],
                                              limit=getattr(box, 'as_dict', lambda: {})()))
        deadline = int(req.resolved.get('deadline_ms', 0) or 0)
        checks.append(CheckRecord(name='deadline',
                                  passed=(deadline == 0 or 500 <= deadline <= 60000),
                                  observed=deadline, limit=[500, 60000]))
        checks.append(CheckRecord(name='sim_only', passed=req.backend == 'sim',
                                  observed=req.backend, limit='sim'))
        checks.append(CheckRecord(name='rate_limit', passed=True,
                                  observed=len(self._motion_times),
                                  limit=self.max_motion_per_10s))
        allowed = all(check.passed for check in checks)
        if allowed:
            self.admitted.append(req)
        return Verdict(allowed=allowed,
                       code='OK' if allowed else 'REJECT_' + next(
                           (c.name.upper() for c in checks if not c.passed), 'UNKNOWN'),
                       detail='fake safety admit', checks=tuple(checks))

    def verify(self, postcondition: str, *, object_name: str, zone: Optional[str],
               world_before: Optional[WorldSnapshot],
               world_after: Optional[WorldSnapshot],
               tolerance_m: float) -> VerificationResult:
        self.verified.append(postcondition)
        if self.verify_ok is not None:
            return VerificationResult(verified=bool(self.verify_ok),
                                      postcondition=postcondition,
                                      measured={'injected': self.verify_ok},
                                      tolerance_m=tolerance_m,
                                      evidence_id='fake-verify:%s' % postcondition,
                                      reason='injected by the test')
        after = world_after
        before = world_before
        if postcondition == 'world_fresh':
            age = float(getattr(after, 'age_s', 999.0)) if after is not None else 999.0
            ok = 0.0 <= age <= self.max_age_s
            return VerificationResult(ok, postcondition, {'age_s': age},
                                      tolerance_m, 'fake-verify:fresh',
                                      '' if ok else 'stale world')
        if object_name and after is not None and object_name not in after.objects:
            return VerificationResult(False, postcondition, {'object_name': object_name},
                                      tolerance_m, 'fake-verify:missing', 'object unknown')
        if postcondition == 'object_carried':
            ok = bool(after is not None and after.carry_object == object_name)
            measured = {'carry_object': getattr(after, 'carry_object', None)}
        elif postcondition == 'object_released':
            ok = bool(after is not None and after.carry_object != object_name)
            measured = {'carry_object': getattr(after, 'carry_object', None)}
        elif postcondition == 'object_at_zone':
            pose = None
            if after is not None and object_name in after.objects:
                pose = after.objects[object_name].position
            target = None
            if self.layout is not None and zone is not None and hasattr(self.layout, 'zone'):
                try:
                    target = list(self.layout.zone(zone).position)
                except KeyError:
                    target = None
            error = _distance(pose, target) if pose is not None and target is not None else 999.0
            ok = error <= tolerance_m
            measured = {'position_error_m': error, 'zone': zone, 'position': pose}
        elif postcondition == 'pose_reached':
            target = None
            if self.admitted:
                resolved = self.admitted[-1].resolved
                if 'x' in resolved:
                    target = [float(resolved[k]) for k in ('x', 'y', 'z')]
            ee = getattr(getattr(after, 'robot', None), 'ee_position', None)
            error = _distance(ee, target) if ee is not None and target is not None else 999.0
            ok = error <= tolerance_m
            measured = {'position_error_m': error, 'target': target, 'ee': ee}
        else:
            return VerificationResult(False, postcondition, {'reason': 'unsupported'},
                                      tolerance_m, 'fake-verify:unsupported',
                                      'no fake verifier for ' + postcondition)
        return VerificationResult(bool(ok), postcondition, measured, tolerance_m,
                                  'fake-verify:%s' % postcondition,
                                  '' if ok else 'measured value outside tolerance')
