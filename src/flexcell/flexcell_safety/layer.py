"""L2 Independent Safety & Verification layer.

Rule-based admission plus independent ground-truth recheck. This is NOT formal
verification and it does NOT defend against a malicious program: it guards
against out-of-bounds, stale, colliding and unauthorised calls, and it decides
success from ground-truth samples rather than a skill's self-reported verdict.

The agent proposes, this layer adjudicates. It never imports flexcell_agent and
never needs rclpy. Every applicable check is run to completion before a verdict
is returned, so a rejection names every failed check with measured values.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping, Sequence

from . import checks
from .layout import layout_sha256, load_layout
from .model import (
    ActionRequest, CheckRecord, VerificationResult, Verdict,
    RobotSnapshot, WorldSnapshot,
)

REJECT_CODES = {
    'sim_only': 'REJECT_HARDWARE_DISABLED',
    'freshness': 'REJECT_STALE_WORLD',
    'object_known': 'REJECT_OBJECT_UNKNOWN',
    'workspace_box': 'REJECT_WORKSPACE_BOX',
    'joint_limits': 'REJECT_JOINT_LIMITS',
    'velocity_accel': 'REJECT_VELOCITY_ACCEL',
    'collision_aabb': 'REJECT_COLLISION_AABB',
    'deadline': 'REJECT_DEADLINE',
    'rate_limit': 'REJECT_RATE_LIMIT',
    'capability': 'REJECT_UNKNOWN_CAPABILITY',
}
FAILURE_PRIORITY = (
    'sim_only', 'freshness', 'object_known', 'capability', 'workspace_box',
    'joint_limits', 'velocity_accel', 'collision_aabb', 'deadline', 'rate_limit',
)
POSTCONDITIONS = ('world_fresh', 'object_carried', 'object_released',
                  'object_at_zone', 'pose_reached')


def _finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError('%s must be a finite number, got %r' % (field, value))
    number = float(value)
    if not math.isfinite(number):
        raise ValueError('%s must be finite, got %r' % (field, value))
    return number


def _position(value: Any, field: str) -> tuple[float, float, float]:
    if isinstance(value, Mapping):
        value = (value.get('x'), value.get('y'), value.get('z'))
    if not isinstance(value, (list, tuple)) or len(value) < 3:
        raise ValueError('%s must have at least 3 components, got %r' % (field, value))
    return tuple(_finite_number(v, '%s[%d]' % (field, i)) for i, v in enumerate(value[:3]))


class SafetyLayer:
    """Adjudicates broker requests and verifies ground-truth postconditions.

    Usage (do not change this calling convention)::

        layer = SafetyLayer(layout_path=...)     # or SafetyLayer.from_file(path)
        verdict = layer.admit(req, world, robot) # robot may be None
        result = layer.verify('object_at_zone', object_name='target_box_a',
                              zone='zone_1', world_before=b, world_after=a,
                              tolerance_m=0.06)

    verify takes its tolerance from layout.json when the caller omits it.
    A non-finite or unusable snapshot always produces verified=False, never a
    guess and never a silent default.
    """

    def __init__(self, cfg: Mapping[str, Any] | None = None, *,
                 layout_path: str | Path | None = None, audit: Any = None) -> None:
        if cfg is not None and layout_path is not None:
            raise ValueError('pass either cfg or layout_path, not both')
        if layout_path is not None:
            self.cfg: dict[str, Any] = load_layout(layout_path)
            self.layout_path = str(layout_path)
        elif cfg is None:
            self.cfg = load_layout()
            self.layout_path = str(Path(__file__).with_name('layout.json'))
        else:
            self.cfg = dict(cfg)
            self.layout_path = '<in-memory>'
        self.audit = audit
        self._motion_history: dict[str, list[float]] = {}

    @classmethod
    def from_file(cls, path: str | Path, *, audit: Any = None) -> 'SafetyLayer':
        return cls(layout_path=path, audit=audit)

    @property
    def layout_digest(self) -> str:
        return layout_sha256(self.cfg)

    # ------------------------------------------------------------------ admit
    def _history_for(self, req: ActionRequest) -> list[float]:
        try:
            now = _finite_number(req.simulated_s, 'req.simulated_s')
        except ValueError:
            return []
        window = checks.RATE_WINDOW_S
        return [t for t in self._motion_history.get(req.program_id, ())
                if 0.0 <= now - t <= window]

    def _record_motion(self, req: ActionRequest) -> None:
        if req.capability not in checks.MOTION_CAPABILITIES:
            return
        try:
            now = _finite_number(req.simulated_s, 'req.simulated_s')
        except ValueError:
            return
        history = self._motion_history.setdefault(req.program_id, [])
        history.append(now)
        history[:] = [t for t in history if 0.0 <= now - t <= checks.RATE_WINDOW_S]
        if len(history) > 200:
            del history[:-200]

    def reset_rate_history(self, program_id: str | None = None) -> None:
        """Drop recorded motion timestamps (used by tests and program teardown)."""
        if program_id is None:
            self._motion_history.clear()
        else:
            self._motion_history.pop(program_id, None)

    def admit(self, req: ActionRequest, world: WorldSnapshot | None,
              robot: RobotSnapshot | None) -> Verdict:
        """Run every applicable check; any real failure rejects the request.

        The broker's resolved mapping is copied and the program's motion ledger
        is injected for the pure rate_limit check. The caller's request object is
        never mutated and out-of-range values are never clamped.
        """
        augmented = req
        try:
            resolved = dict(req.resolved) if isinstance(req.resolved, Mapping) else {}
            resolved['recent_motion_calls_s'] = self._history_for(req)
            augmented = replace(req, resolved=resolved)
        except Exception:
            augmented = req
        records = list(checks.run_checks(augmented, world, robot, self.cfg))
        if req.capability not in checks.CAPABILITIES:
            records.append(CheckRecord(
                'capability', False,
                {'capability': req.capability, 'allowed': sorted(checks.CAPABILITIES)},
                None, 'unknown capability'))
        failures = tuple(record for record in records if not record.passed)
        allowed = not failures
        if allowed:
            code = 'OK'
            detail = 'all applicable checks passed'
            self._record_motion(req)
        else:
            code = self._reject_code(failures)
            detail = '; '.join('%s: %s' % (record.name, record.reason) for record in failures)
        verdict = Verdict(allowed, code, detail, tuple(records))
        if self.audit is not None:
            self.audit.record_admit(verdict, req, layout_digest=self.layout_digest)
        return verdict

    @staticmethod
    def _reject_code(failures: Sequence[CheckRecord]) -> str:
        names = {record.name for record in failures}
        for name in FAILURE_PRIORITY:
            if name in names:
                return REJECT_CODES[name]
        return 'REJECT_' + sorted(names)[0].upper()

    # ----------------------------------------------------------------- verify
    def _tolerance(self, postcondition: str, tolerance_m: float | None) -> float:
        if postcondition not in POSTCONDITIONS:
            return 0.0  # verify() reports the unknown postcondition; do not raise here
        section = self.cfg['verification'].get(postcondition, {})
        if tolerance_m is not None:
            return _finite_number(tolerance_m, 'tolerance_m')
        if isinstance(section, Mapping) and 'tolerance_m' in section:
            return _finite_number(section['tolerance_m'], 'layout tolerance_m')
        if postcondition == 'object_carried':
            return _finite_number(section.get('min_follow_m', 0.0), 'layout min_follow_m')
        if postcondition == 'object_released':
            return _finite_number(section.get('min_gap_growth_m', 0.0), 'layout min_gap_growth_m')
        if postcondition == 'world_fresh':
            return 0.0
        raise ValueError('no tolerance in layout.json for %r; pass tolerance_m' % postcondition)

    def _zone_membership(self, object_name: str | None, zone: str | None,
                         world: WorldSnapshot | None, tolerance_m: float) -> tuple[bool, dict[str, Any]]:
        """Ground-truth occupancy: horizontal <= zone radius and vertical <= tol."""
        data: dict[str, Any] = {}
        if not object_name or not zone or world is None:
            return False, data
        zone_spec = self.cfg['zones'].get(zone)
        if zone_spec is None:
            return False, {'zone_error': 'unknown zone %r' % zone}
        obj = world.object(object_name)
        if obj is None or not obj.available:
            return False, {'object_error': 'object %r unavailable in after snapshot' % object_name}
        centre = (float(zone_spec['x']), float(zone_spec['y']), float(zone_spec['place_z']))
        actual = _position(obj.position, 'object position')
        horizontal = math.hypot(actual[0] - centre[0], actual[1] - centre[1])
        vertical = abs(actual[2] - centre[2])
        radius = _finite_number(zone_spec['radius'], 'zone radius')
        inside = horizontal <= radius + 1e-12 and vertical <= tolerance_m + 1e-12
        data.update({
            'zone': zone,
            'zone_center_m': list(centre),
            'zone_radius_m': radius,
            'object_position_m': list(actual),
            'horizontal_error_m': horizontal,
            'vertical_error_m': vertical,
        })
        return bool(inside), data

    def verify(self, postcondition: str, *, object_name: str | None = None,
               zone: str | None = None, world_before: WorldSnapshot | None = None,
               world_after: WorldSnapshot | None = None, tolerance_m: float | None = None,
               target_pose: Sequence[float] | None = None) -> VerificationResult:
        """Decide a postcondition from ground-truth snapshots only.

        Skill self-reports are never an input. The measured mapping always
        carries position_error_m (metres, never NaN) and the boolean
        object_at_zone so SAFETY_AUDIT.md can quote one uniform schema.
        target_pose (x,y,z[,quaternion]) is required by pose_reached.
        """
        measured: dict[str, Any] = {'position_error_m': None, 'object_at_zone': False}
        reason = ''
        verified = False
        tolerance = 0.0
        try:
            tolerance = self._tolerance(postcondition, tolerance_m)
            in_zone, zone_data = self._zone_membership(object_name, zone, world_after, tolerance)
            measured.update(zone_data)
            measured['object_at_zone'] = in_zone

            if postcondition == 'world_fresh':
                if world_after is None:
                    reason = 'no after snapshot'
                else:
                    age = _finite_number(world_after.age_s, 'world_after.age_s')
                    maximum = _finite_number(self.cfg['max_world_age_s'], 'max_world_age_s')
                    measured.update({
                        'age_s': age, 'max_age_s': maximum,
                        'revision_before': None if world_before is None else world_before.revision,
                        'revision_after': world_after.revision,
                        'position_error_m': 0.0 if 0.0 <= age <= maximum else age,
                    })
                    if world_after.source != 'SIMULATION_GROUND_TRUTH':
                        reason = 'snapshot source %r is not simulation ground truth' % world_after.source
                    elif not 0.0 <= age <= maximum:
                        reason = 'snapshot age %.6f s outside [0, %.6f] s' % (age, maximum)
                    else:
                        verified = True

            elif postcondition == 'object_carried':
                if not object_name:
                    reason = 'object_name is required'
                elif world_before is None or world_after is None:
                    reason = 'both before and after snapshots are required'
                else:
                    before = world_before.object(object_name)
                    after = world_after.object(object_name)
                    if before is None or after is None or not before.available or not after.available:
                        reason = 'object %r unavailable in before/after snapshot' % object_name
                    else:
                        pos_before = _position(before.position, 'object position before')
                        pos_after = _position(after.position, 'object position after')
                        displacement = math.dist(pos_before, pos_after)
                        rise = pos_after[2] - pos_before[2]
                        ee_rise = None
                        if world_before.robot is not None and world_after.robot is not None:
                            ee_rise = (world_after.robot.ee_position[2]
                                       - world_before.robot.ee_position[2])
                        follow = _finite_number(
                            self.cfg['verification']['object_carried']['min_follow_m'],
                            'object_carried.min_follow_m')
                        required = max(follow, tolerance)
                        gap_after = None
                        ee_after = None
                        if world_after.robot is not None:
                            ee_after = list(world_after.robot.ee_position)
                            gap_after = math.dist(tuple(ee_after), pos_after)
                        measured.update({
                            'object_name': object_name,
                            'position_before_m': list(pos_before),
                            'position_after_m': list(pos_after),
                            'position_error_m': displacement,
                            'object_rise_m': rise,
                            'ee_rise_m': ee_rise,
                            'ee_position_after_m': ee_after,
                            'ee_object_gap_after_m': gap_after,
                            'min_follow_m': required,
                        })
                        if math.isfinite(rise) and rise >= required:
                            verified = True
                        else:
                            reason = ('object did not follow the lift: rise=%.6f m < %.6f m'
                                      % (rise, required))

            elif postcondition == 'object_released':
                if not object_name:
                    reason = 'object_name is required'
                elif world_after is None:
                    reason = 'after snapshot is required'
                else:
                    after = world_after.object(object_name)
                    if after is None or not after.available:
                        reason = 'object %r unavailable in after snapshot' % object_name
                    else:
                        pos_after = _position(after.position, 'object position after')
                        still_carried = world_after.carry_object == object_name
                        gap_after = None
                        gap_growth = None
                        if world_after.robot is not None:
                            gap_after = math.dist(world_after.robot.ee_position, pos_after)
                            if world_before is not None and world_before.robot is not None:
                                before = world_before.object(object_name)
                                if before is not None and before.available:
                                    gap_before = math.dist(world_before.robot.ee_position,
                                                           _position(before.position, 'object before'))
                                    gap_growth = gap_after - gap_before
                        spec = self.cfg['objects'].get(object_name, {})
                        rest_z = spec.get('rest_z')
                        at_rest = (abs(pos_after[2] - float(rest_z)) <= tolerance
                                   if rest_z is not None else False)
                        minimum = max(tolerance, _finite_number(
                            self.cfg['verification']['object_released']['min_gap_growth_m'],
                            'object_released.min_gap_growth_m'))
                        measured.update({
                            'object_name': object_name,
                            'position_after_m': list(pos_after),
                            'position_error_m': gap_after if gap_after is not None else 0.0,
                            'carry_object_after': world_after.carry_object,
                            'still_carried_by_backend': still_carried,
                            'ee_object_gap_after_m': gap_after,
                            'ee_object_gap_growth_m': gap_growth,
                            'rest_z_m': rest_z,
                            'at_rest_height': bool(at_rest),
                            'min_gap_growth_m': minimum,
                        })
                        left_behind = gap_growth is not None and gap_growth >= minimum
                        if not still_carried and (left_behind or at_rest):
                            verified = True
                        else:
                            reason = ('release not established: carry=%r gap_growth=%s at_rest=%s'
                                      % (world_after.carry_object, gap_growth, at_rest))

            elif postcondition == 'object_at_zone':
                if not zone:
                    reason = 'zone is required'
                elif not object_name:
                    reason = 'object_name is required'
                elif world_after is None:
                    reason = 'after snapshot is required'
                elif zone not in self.cfg['zones']:
                    reason = 'unknown zone %r' % zone
                else:
                    obj = world_after.object(object_name)
                    if obj is None or not obj.available:
                        measured['position_error_m'] = None
                    else:
                        centre = (float(self.cfg['zones'][zone]['x']),
                                  float(self.cfg['zones'][zone]['y']),
                                  float(self.cfg['zones'][zone]['place_z']))
                        measured['position_error_m'] = math.dist(_position(obj.position, 'object'), centre)
                    verified = measured['object_at_zone']
                    if not verified:
                        reason = ('object %r is not inside %s (horizontal=%s m, vertical=%s m)'
                                  % (object_name, zone,
                                     measured.get('horizontal_error_m'),
                                     measured.get('vertical_error_m')))

            elif postcondition == 'pose_reached':
                if world_after is None or world_after.robot is None:
                    reason = 'after snapshot with a robot is required'
                elif target_pose is None:
                    reason = 'target_pose is required for pose_reached'
                else:
                    target = _position(target_pose, 'target_pose')
                    actual = _position(world_after.robot.ee_position, 'ee position')
                    error = math.dist(target, actual)
                    measured.update({
                        'target_position_m': list(target),
                        'ee_position_m': list(actual),
                        'position_error_m': error,
                    })
                    if error <= tolerance:
                        verified = True
                    else:
                        reason = 'EE position error %.6f m exceeds %.6f m' % (error, tolerance)

            else:
                reason = 'unknown postcondition %r (allowed: %s)' % (postcondition, POSTCONDITIONS)

            if verified:
                reason = ''
        except Exception as exc:  # fail closed, never turn a bad snapshot into success
            verified = False
            reason = 'verification error: %s: %s' % (type(exc).__name__, exc)

        payload = {
            'postcondition': postcondition,
            'object_name': object_name,
            'zone': zone,
            'verified': verified,
            'tolerance_m': tolerance,
            'revision_before': None if world_before is None else world_before.revision,
            'revision_after': None if world_after is None else world_after.revision,
            'measured': measured,
        }
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode('utf-8'))
        result = VerificationResult(
            verified=bool(verified),
            postcondition=postcondition,
            measured=measured,
            tolerance_m=tolerance,
            evidence_id='ev-' + digest.hexdigest()[:16],
            reason=reason,
            samples=2,
        )
        if self.audit is not None:
            self.audit.record_verification(result, object_name=object_name, zone=zone,
                                           layout_digest=self.layout_digest)
        return result
