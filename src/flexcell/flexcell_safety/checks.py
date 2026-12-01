"""The nine admission checks of the evolution contract (section 3.2).

Each check is a PURE function of (req, world, robot, cfg) -> CheckRecord. It
never mutates its inputs, never reads a ROS handle and never clamps: an
out-of-range request is rejected with the observed number in the record.
Clamping is the broker's job and must leave a trace there, not here.

Units / frames: positions and AABBs are metres in the world frame (gz world
"empty"); joint angles are radians; prismatic joints are metres; velocities are
rad/s (or m/s for prismatic); accelerations rad/s^2; time seconds; deadlines ms.

This is rule-based admission plus ground-truth recheck, NOT formal verification.
It guards against out-of-bounds, stale and unauthorised calls; it does not
defend against a malicious program.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from .model import ActionRequest, CheckRecord, RobotSnapshot, WorldSnapshot

CHECK_NAMES = (
    'workspace_box', 'joint_limits', 'velocity_accel', 'collision_aabb',
    'freshness', 'deadline', 'object_known', 'rate_limit', 'sim_only',
)
CAPABILITIES = frozenset({'observe', 'pick', 'place', 'verify_at', 'move_ee'})
MOTION_CAPABILITIES = frozenset({'pick', 'place', 'move_ee'})
RATE_WINDOW_S = 10.0


class _Invalid(Exception):
    """A request field is missing, malformed or non-finite."""


def _fail(name: str, reason: str, observed: Any = None, limit: Any = None) -> CheckRecord:
    return CheckRecord(name, False, {} if observed is None else observed, limit, reason)


def _pass(name: str, observed: Any = None, limit: Any = None, reason: str = '') -> CheckRecord:
    return CheckRecord(name, True, {} if observed is None else observed, limit, reason)


def _skip(name: str, reason: str) -> CheckRecord:
    """Recorded for diagnostics but not applicable to this capability."""
    return CheckRecord(name, True, {'applicable': False}, None, 'not applicable: ' + reason)


def _number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _Invalid('%s must be a finite number, got %r' % (field, value))
    number = float(value)
    if not math.isfinite(number):
        raise _Invalid('%s must be finite, got %r' % (field, value))
    return number


def _vector3(value: Any, field: str) -> tuple[float, float, float]:
    if isinstance(value, Mapping):
        try:
            value = (value['x'], value['y'], value['z'])
        except KeyError as exc:
            raise _Invalid('%s is missing %s' % (field, exc)) from exc
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise _Invalid('%s must be a 3-vector, got %r' % (field, value))
    return tuple(_number(v, '%s[%d]' % (field, i)) for i, v in enumerate(value))


def _resolved(req: ActionRequest) -> Mapping[str, Any]:
    if not isinstance(req.resolved, Mapping):
        raise _Invalid('resolved must be a mapping, got %r' % (req.resolved,))
    return req.resolved


def _target_point(req: ActionRequest, world: WorldSnapshot | None,
                  cfg: Mapping[str, Any]) -> tuple[tuple[float, float, float], tuple[str, ...]]:
    """The EE point the robot is actually sent to, plus obstacles to exempt.

    move_ee: the Cartesian target in resolved. pick: the object's ground-truth
    position plus the declared approach hover. place: the zone centre plus the
    declared release hover. These hover offsets come from the shipped skill
    config and are what MoveToPose really receives; testing the box centre would
    put the tool sphere below the table and reject every legal grasp.
    """
    resolved = _resolved(req)
    capability = req.capability
    if 'target_position' in resolved:
        return _vector3(resolved['target_position'], 'resolved.target_position'), ()
    if capability == 'move_ee':
        point = tuple(_number(resolved.get(axis), 'resolved.%s' % axis) for axis in ('x', 'y', 'z'))
        return point, ()
    if capability == 'pick':
        name = resolved.get('object_name')
        if not isinstance(name, str) or not name:
            raise _Invalid('resolved.object_name is required for pick')
        obj = None if world is None else world.object(name)
        if obj is None:
            raise _Invalid('target object %r is absent from the snapshot' % name)
        x, y, z = _vector3(obj.position, 'object %s position' % name)
        hover = _number(cfg['trajectory_targets']['pick_hover_m'], 'pick_hover_m')
        return (x, y, z + hover), (name,)
    if capability == 'place':
        name = resolved.get('zone')
        zone = cfg['zones'].get(name) if isinstance(name, str) else None
        if zone is None:
            raise _Invalid('unknown zone %r in layout.json' % (name,))
        hover = _number(cfg['trajectory_targets']['place_hover_m'], 'place_hover_m')
        return (float(zone['x']), float(zone['y']),
                _number(zone['place_z'], 'zone.place_z') + hover), ()
    raise _Invalid('capability %r has no EE target' % (capability,))


def _segment_hits_aabb(start: Sequence[float], end: Sequence[float],
                       lower: Sequence[float], upper: Sequence[float]) -> bool:
    """Exact segment/AABB overlap by the slab method (no sampling, no gaps)."""
    t_min, t_max = 0.0, 1.0
    for axis in range(3):
        delta = end[axis] - start[axis]
        if abs(delta) < 1e-12:
            if start[axis] < lower[axis] or start[axis] > upper[axis]:
                return False
            continue
        near = (lower[axis] - start[axis]) / delta
        far = (upper[axis] - start[axis]) / delta
        if near > far:
            near, far = far, near
        t_min = max(t_min, near)
        t_max = min(t_max, far)
        if t_min > t_max:
            return False
    return True


def check_workspace_box(req: ActionRequest, world: WorldSnapshot | None,
                        robot: RobotSnapshot | None, cfg: Mapping[str, Any]) -> CheckRecord:
    """Target EE position must lie in the declared world-frame box, inclusive."""
    if req.capability not in MOTION_CAPABILITIES:
        return _skip('workspace_box', '%s has no EE target' % req.capability)
    try:
        point, _ = _target_point(req, world, cfg)
    except _Invalid as exc:
        return _fail('workspace_box', str(exc), {'target': None})
    box = cfg['workspace_box']
    observed: dict[str, Any] = {'target_position_m': list(point)}
    for axis, value in zip(('x', 'y', 'z'), point):
        lower = _number(box[axis][0], 'workspace_box.%s[0]' % axis)
        upper = _number(box[axis][1], 'workspace_box.%s[1]' % axis)
        if not lower <= value <= upper:
            return _fail('workspace_box',
                         'target %s=%.6f m outside [%.6f, %.6f] m' % (axis, value, lower, upper),
                         observed, {'box_m': {axis: [lower, upper]}})
    return _pass('workspace_box', observed,
                 {'box_m': {axis: list(box[axis]) for axis in ('x', 'y', 'z')}})


def check_joint_limits(req: ActionRequest, world: WorldSnapshot | None,
                       robot: RobotSnapshot | None, cfg: Mapping[str, Any]) -> CheckRecord:
    """Joint-space targets must be declared by the URDF and within its limits."""
    try:
        targets = _resolved(req).get('joint_targets')
    except _Invalid as exc:
        return _fail('joint_limits', str(exc))
    if targets is None:
        return _skip('joint_limits', 'resolved has no joint_targets (Cartesian target)')
    if not isinstance(targets, Mapping):
        return _fail('joint_limits', 'joint_targets must be a name -> value mapping')
    limits = cfg['limits']['joints']
    observed: dict[str, Any] = {'joint_targets': {}}
    for name, raw in targets.items():
        if not isinstance(name, str) or name not in limits:
            return _fail('joint_limits', 'joint name %r is not in the URDF joint list' % (name,),
                         {'joint_name': name, 'known_joints': sorted(limits)})
        try:
            value = _number(raw, 'joint_targets.%s' % name)
        except _Invalid as exc:
            return _fail('joint_limits', str(exc), observed)
        observed['joint_targets'][name] = value
        lower = _number(limits[name]['lower'], 'joint %s lower' % name)
        upper = _number(limits[name]['upper'], 'joint %s upper' % name)
        if not lower <= value <= upper:
            return _fail('joint_limits',
                         'joint %s=%.6f outside [%.6f, %.6f]' % (name, value, lower, upper),
                         observed, {'joint': name, 'lower': lower, 'upper': upper})
    return _pass('joint_limits', observed,
                 {'joints': {name: [limits[name]['lower'], limits[name]['upper']] for name in observed['joint_targets']}})


def check_velocity_accel(req: ActionRequest, world: WorldSnapshot | None,
                         robot: RobotSnapshot | None, cfg: Mapping[str, Any]) -> CheckRecord:
    """Profile scaling and any explicit joint rates must not exceed the hard limits.

    Profile scalings are dimensionless MoveIt factors in [0,1]. The effective
    ceiling is scaling x URDF max_velocity (rad/s) and scaling x declared
    max_acceleration (rad/s^2). A caller may not raise a profile's scaling: that
    is exactly what MoveToPose.action:22-24 forbids.
    """
    if req.capability not in MOTION_CAPABILITIES:
        return _skip('velocity_accel', '%s issues no motion' % req.capability)
    try:
        resolved = _resolved(req)
        limits = cfg['limits']
        profiles = limits['motion_profiles']
        profile_name = resolved.get('profile') or limits['default_motion_profile']
        if not isinstance(profile_name, str) or profile_name not in profiles:
            raise _Invalid('unknown motion profile %r (whitelist: %s)'
                           % (profile_name, sorted(profiles)))
        profile = profiles[profile_name]
        allowed_v = _number(profile['velocity_scaling'], 'profile.velocity_scaling')
        allowed_a = _number(profile['acceleration_scaling'], 'profile.acceleration_scaling')
        requested_v = (_number(resolved['velocity_scaling'], 'resolved.velocity_scaling')
                       if 'velocity_scaling' in resolved else allowed_v)
        requested_a = (_number(resolved['acceleration_scaling'], 'resolved.acceleration_scaling')
                       if 'acceleration_scaling' in resolved else allowed_a)
        if requested_v > allowed_v + 1e-12:
            raise _Invalid('velocity_scaling %.6f exceeds profile %s ceiling %.6f'
                           % (requested_v, profile_name, allowed_v))
        if requested_a > allowed_a + 1e-12:
            raise _Invalid('acceleration_scaling %.6f exceeds profile %s ceiling %.6f'
                           % (requested_a, profile_name, allowed_a))
        hard_v = _number(limits['max_velocity_rad_s'], 'max_velocity_rad_s')
        hard_a = _number(limits['max_acceleration_rad_s2'], 'max_acceleration_rad_s2')
        effective_v = requested_v * hard_v
        effective_a = requested_a * hard_a
        rates = resolved.get('joint_velocities')
        if rates is not None:
            if not isinstance(rates, Mapping):
                raise _Invalid('joint_velocities must be a mapping')
            for name, raw in rates.items():
                if not isinstance(name, str) or name not in limits['joints']:
                    raise _Invalid('joint velocity name %r is not in the URDF joint list' % (name,))
                speed = abs(_number(raw, 'joint_velocities.%s' % name))
                joint_ceiling = _number(limits['joints'][name]['max_velocity'],
                                        'joint %s max_velocity' % name) * requested_v
                if speed > joint_ceiling + 1e-9:
                    raise _Invalid('joint %s speed %.6f exceeds %.6f for profile %s'
                                   % (name, speed, joint_ceiling, profile_name))
    except _Invalid as exc:
        return _fail('velocity_accel', str(exc))
    observed = {
        'profile': profile_name,
        'velocity_scaling': requested_v,
        'acceleration_scaling': requested_a,
        'effective_max_velocity_rad_s': effective_v,
        'effective_max_acceleration_rad_s2': effective_a,
        'joint_velocities_checked': bool(rates),
    }
    return _pass('velocity_accel', observed,
                 {'max_velocity_rad_s': hard_v, 'max_acceleration_rad_s2': hard_a})


def check_collision_aabb(req: ActionRequest, world: WorldSnapshot | None,
                         robot: RobotSnapshot | None, cfg: Mapping[str, Any]) -> CheckRecord:
    """Straight EE sweep from the measured pose to the target clears all AABBs.

    The tool is modelled as a sphere of collision.ee_radius_m; the segment is
    tested against every collidable AABB inflated by that radius. The object
    being picked is exempt (grasping it is the goal); zone markers are exempt
    because the SDF gives them no collision geometry.
    """
    if req.capability not in MOTION_CAPABILITIES:
        return _skip('collision_aabb', '%s issues no motion' % req.capability)
    try:
        target, exempt = _target_point(req, world, cfg)
        if robot is None:
            raise _Invalid('robot snapshot is missing: the EE sweep origin is unknown')
        start = _vector3(robot.ee_position, 'robot.ee_position')
        radius = _number(cfg['collision']['ee_radius_m'], 'collision.ee_radius_m')
    except _Invalid as exc:
        return _fail('collision_aabb', str(exc))
    hits: list[str] = []
    checked: list[str] = []
    for obstacle in cfg['obstacles']:
        name = obstacle.get('name', '<unnamed>')
        if obstacle.get('collides') is False or name in exempt:
            continue
        checked.append(name)
        lower = [float(v) - radius for v in obstacle['aabb']['min']]
        upper = [float(v) + radius for v in obstacle['aabb']['max']]
        if _segment_hits_aabb(start, target, lower, upper):
            hits.append(name)
    observed = {
        'ee_position_m': list(start),
        'target_position_m': list(target),
        'ee_radius_m': radius,
        'obstacles_checked': checked,
        'collisions': hits,
    }
    if hits:
        return _fail('collision_aabb',
                     'EE sweep intersects %s (inflated by %.3f m)' % (','.join(hits), radius),
                     observed, {'collisions': hits})
    return _pass('collision_aabb', observed, {'ee_radius_m': radius})


def check_freshness(req: ActionRequest, world: WorldSnapshot | None,
                    robot: RobotSnapshot | None, cfg: Mapping[str, Any]) -> CheckRecord:
    """WorldSnapshot.age_s must be finite, non-negative and within the bound."""
    if world is None:
        return _fail('freshness', 'world snapshot is missing')
    try:
        age = _number(world.age_s, 'world.age_s')
    except _Invalid as exc:
        return _fail('freshness', str(exc))
    limit = _number(cfg['max_world_age_s'], 'max_world_age_s')
    observed = {'age_s': age, 'revision': world.revision, 'source': world.source}
    if age < 0.0:
        return _fail('freshness', 'negative age %.6f s (clock went backwards)' % age,
                     observed, {'max_age_s': limit})
    if age > limit:
        return _fail('freshness', 'snapshot age %.6f s exceeds %.6f s' % (age, limit),
                     observed, {'max_age_s': limit})
    return _pass('freshness', observed, {'max_age_s': limit})


def check_deadline(req: ActionRequest, world: WorldSnapshot | None,
                   robot: RobotSnapshot | None, cfg: Mapping[str, Any]) -> CheckRecord:
    """deadline_ms must be inside the declared bounds and the program budget.

    The action contract uses 0 to mean "server default"; the resolved value is
    reported in the record so the default is visible and not a silent repair.
    """
    if req.capability not in MOTION_CAPABILITIES:
        return _skip('deadline', '%s takes no deadline' % req.capability)
    try:
        resolved = _resolved(req)
        bounds = cfg['deadline_bounds_ms']
        lower = _number(bounds['min'], 'deadline_bounds_ms.min')
        upper = _number(bounds['max'], 'deadline_bounds_ms.max')
        raw = resolved.get('deadline_ms', 0)
        defaulted = raw in (None, 0)
        value = (float(bounds['default'].get(req.capability, 0)) if defaulted
                 else _number(raw, 'resolved.deadline_ms'))
        remaining = (None if 'program_remaining_ms' not in resolved
                     else _number(resolved['program_remaining_ms'], 'resolved.program_remaining_ms'))
    except _Invalid as exc:
        return _fail('deadline', str(exc))
    observed = {'deadline_ms': value, 'defaulted': defaulted, 'program_remaining_ms': remaining}
    if not lower <= value <= upper:
        return _fail('deadline', 'deadline %.3f ms outside [%.3f, %.3f] ms' % (value, lower, upper),
                     observed, {'min_ms': lower, 'max_ms': upper})
    if remaining is not None and value > remaining:
        return _fail('deadline', 'deadline %.3f ms exceeds remaining program budget %.3f ms'
                     % (value, remaining), observed, {'min_ms': lower, 'max_ms': upper})
    return _pass('deadline', observed, {'min_ms': lower, 'max_ms': upper})


def check_object_known(req: ActionRequest, world: WorldSnapshot | None,
                       robot: RobotSnapshot | None, cfg: Mapping[str, Any]) -> CheckRecord:
    """The named object must be present and available in the ground-truth snapshot."""
    try:
        name = _resolved(req).get('object_name')
    except _Invalid as exc:
        return _fail('object_known', str(exc))
    if not name:
        return _skip('object_known', 'resolved has no object_name')
    if not isinstance(name, str):
        return _fail('object_known', 'object_name must be a string, got %r' % (name,))
    obj = None if world is None else world.object(name)
    if obj is None:
        return _fail('object_known', 'object %r is missing from the snapshot' % name,
                     {'object_name': name, 'available_objects': sorted(world.objects) if world else []})
    if not obj.available:
        return _fail('object_known', 'object %r is marked unavailable' % name,
                     {'object_name': name, 'available': False})
    return _pass('object_known', {
        'object_name': name,
        'available': True,
        'pose': list(obj.pose),
        'pose_age_s': obj.pose_age_s,
        'revision': world.revision if world else None,
    })


def check_rate_limit(req: ActionRequest, world: WorldSnapshot | None,
                     robot: RobotSnapshot | None, cfg: Mapping[str, Any]) -> CheckRecord:
    """At most max_calls_per_10s motion calls in the trailing 10 s program window.

    The ledger is supplied by SafetyLayer in resolved['recent_motion_calls_s'];
    a bare direct call to this pure function sees an empty history.
    """
    if req.capability not in MOTION_CAPABILITIES:
        return _skip('rate_limit', '%s issues no motion' % req.capability)
    try:
        now = _number(req.simulated_s, 'req.simulated_s')
        history = _resolved(req).get('recent_motion_calls_s', ())
        if isinstance(history, (str, bytes)) or not isinstance(history, (list, tuple)):
            raise _Invalid('recent_motion_calls_s must be a list of timestamps')
        stamps = [_number(t, 'recent_motion_calls_s[%d]' % i) for i, t in enumerate(history)]
    except _Invalid as exc:
        return _fail('rate_limit', str(exc))
    window = RATE_WINDOW_S
    limit = int(cfg['max_calls_per_10s'])
    recent = [t for t in stamps if 0.0 <= now - t <= window]
    observed = {
        'simulated_s': now,
        'window_s': window,
        'calls_in_window': len(recent),
        'recent_calls_s': stamps,
    }
    if len(recent) >= limit:
        return _fail('rate_limit', '%d motion calls in the last %.1f s (limit %d)'
                     % (len(recent), window, limit), observed, {'max_calls_per_10s': limit})
    return _pass('rate_limit', observed, {'max_calls_per_10s': limit})


def check_sim_only(req: ActionRequest, world: WorldSnapshot | None,
                   robot: RobotSnapshot | None, cfg: Mapping[str, Any]) -> CheckRecord:
    """Only the simulated ground-truth backend is admitted (contract I5)."""
    backend = getattr(req, 'backend', None)
    observed = {'backend': backend, 'sim_only': True, 'source': None if world is None else world.source}
    if backend != 'sim':
        return _fail('sim_only', 'backend %r is not enabled; hardware is disabled' % (backend,),
                     observed, {'backend': 'sim'})
    if world is None:
        return _fail('sim_only', 'no world snapshot: cannot establish a simulated ground truth',
                     observed, {'source': 'SIMULATION_GROUND_TRUTH'})
    if world.source != 'SIMULATION_GROUND_TRUTH':
        return _fail('sim_only', 'snapshot source %r is not simulation ground truth' % (world.source,),
                     observed, {'source': 'SIMULATION_GROUND_TRUTH'})
    return _pass('sim_only', observed, {'backend': 'sim', 'source': 'SIMULATION_GROUND_TRUTH'},
                 'hardware backend disabled')


CHECKS = {
    'workspace_box': check_workspace_box,
    'joint_limits': check_joint_limits,
    'velocity_accel': check_velocity_accel,
    'collision_aabb': check_collision_aabb,
    'freshness': check_freshness,
    'deadline': check_deadline,
    'object_known': check_object_known,
    'rate_limit': check_rate_limit,
    'sim_only': check_sim_only,
}


def run_checks(req: ActionRequest, world: WorldSnapshot | None,
               robot: RobotSnapshot | None, cfg: Mapping[str, Any]) -> tuple[CheckRecord, ...]:
    """Run ALL nine checks in contract order; an internal error is a rejection."""
    records: list[CheckRecord] = []
    for name in CHECK_NAMES:
        try:
            records.append(CHECKS[name](req, world, robot, cfg))
        except Exception as exc:  # fail closed, with the failing check named
            records.append(_fail(name, 'check raised %s: %s' % (type(exc).__name__, exc)))
    return tuple(records)
