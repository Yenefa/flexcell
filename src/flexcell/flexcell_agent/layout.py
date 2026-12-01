"""Zone -> pose resolution, read (never written) from the safety layer's layout.

Contract section 3.1: "place's zone is resolved by L3 into an actual place_pose
(zone name -> world coordinates, configured in flexcell_safety/layout.json,
never hardcoded in a program)". This module is that resolution, and it is the
only place in the agent package that knows a coordinate.

The layout file belongs to the safety layer (owner: safety-verifier). If it is
absent -- for example while that layer is still being written -- we fall back to
the coordinates the running workcell already declares in
flexcell_skills/config/week1.yaml, and say so in Layout.source so an evidence
record can never pretend a fallback was the authoritative configuration.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from typing import Dict, Mapping, Sequence, Tuple

# Defaults mirror src/flexcell/flexcell_skills/config/week1.yaml (zone_1/zone_2)
# and the tolerance the place/verify servers use by default.
_DEFAULT_ZONE_XY = {
    'zone_1': (0.12, -0.15, 0.0175),
    'zone_2': (0.25, 0.05, 0.0175),
}
DEFAULT_ZONE_RADIUS_M = 0.06
DEFAULT_TOLERANCE_M = 0.06
DEFAULT_MAX_AGE_S = 2.0
DEFAULT_WORKSPACE_MIN = (-0.05, -0.35, 0.0)
DEFAULT_WORKSPACE_MAX = (0.45, 0.35, 0.45)
DEFAULT_OBJECT_SIZE = (0.035, 0.035, 0.035)

_IDENTITY_QUAT = (0.0, 0.0, 0.0, 1.0)


class UnknownZone(KeyError):
    """A program named a zone that the layout does not declare."""

    def __init__(self, name: str, known: Sequence[str]):
        self.zone = name
        self.known = tuple(known)
        super().__init__('zone %r is not declared in the layout; known zones: %s'
                         % (name, ', '.join(self.known) or '(none)'))


@dataclass(frozen=True)
class ZoneSpec:
    """A named destination: world pose (7) plus the tolerance it must be met in."""

    name: str
    pose: Tuple[float, float, float, float, float, float, float]
    radius_m: float = DEFAULT_ZONE_RADIUS_M
    tolerance_m: float = DEFAULT_TOLERANCE_M

    @property
    def position(self) -> Tuple[float, float, float]:
        return self.pose[0], self.pose[1], self.pose[2]


@dataclass(frozen=True)
class WorkspaceBox:
    """The axis-aligned volume the arm may place things into."""

    minimum: Tuple[float, float, float] = DEFAULT_WORKSPACE_MIN
    maximum: Tuple[float, float, float] = DEFAULT_WORKSPACE_MAX

    def contains(self, point: Sequence[float], margin: float = 0.0) -> bool:
        if len(point) < 3:
            return False
        return all(self.minimum[i] - margin <= float(point[i]) <= self.maximum[i] + margin
                   for i in range(3))

    def as_dict(self) -> Dict[str, object]:
        return {'min': list(self.minimum), 'max': list(self.maximum)}


@dataclass(frozen=True)
class Layout:
    """Everything the broker needs to turn a zone name into a pose."""

    zones: Mapping[str, ZoneSpec]
    workspace: WorkspaceBox = WorkspaceBox()
    tolerance_m: float = DEFAULT_TOLERANCE_M
    max_age_s: float = DEFAULT_MAX_AGE_S
    source: str = 'builtin'
    path: str = ''
    object_sizes: Mapping[str, Tuple[float, float, float]] = field(default_factory=dict)

    def has_zone(self, name: str) -> bool:
        return name in self.zones

    def zone(self, name: str) -> ZoneSpec:
        spec = self.zones.get(name)
        if spec is None:
            raise UnknownZone(name, sorted(self.zones))
        return spec

    def zone_pose(self, name: str) -> Tuple[float, float, float, float, float, float, float]:
        return self.zone(name).pose

    def zone_names(self) -> Tuple[str, ...]:
        return tuple(sorted(self.zones))

    def tolerance_for(self, name: str) -> float:
        return self.zone(name).tolerance_m

    def object_size(self, name: str) -> Tuple[float, float, float]:
        return self.object_sizes.get(name, DEFAULT_OBJECT_SIZE)

    def as_dict(self) -> Dict[str, object]:
        return {
            'source': self.source,
            'path': self.path,
            'zones': {n: {'pose': list(z.pose), 'radius_m': z.radius_m,
                          'tolerance_m': z.tolerance_m} for n, z in sorted(self.zones.items())},
            'workspace': self.workspace.as_dict(),
            'tolerance_m': self.tolerance_m,
            'max_age_s': self.max_age_s,
        }


def _unit_quat(quat: Sequence[float]) -> Tuple[float, float, float, float]:
    q = [float(v) for v in quat]
    norm = math.sqrt(sum(v * v for v in q))
    if norm <= 1e-9:
        return (0.0, 0.0, 0.0, 1.0)
    return (q[0] / norm, q[1] / norm, q[2] / norm, q[3] / norm)


def _zone_from(value: object, name: str, default_tolerance: float) -> ZoneSpec:
    """Accept every layout shape the safety layer is likely to write."""
    pose = None
    radius = DEFAULT_ZONE_RADIUS_M
    tolerance = default_tolerance
    if isinstance(value, (list, tuple)) and len(value) in (3, 7):
        pose = [float(v) for v in value] + ([0.0, 0.0, 0.0, 1.0] if len(value) == 3 else [])
    elif isinstance(value, Mapping):
        if 'pose' in value:
            raw = value['pose']
            if not isinstance(raw, (list, tuple)) or len(raw) not in (3, 7):
                raise ValueError('zone %r: pose must be 3 or 7 numbers' % name)
            pose = [float(v) for v in raw] + ([0.0, 0.0, 0.0, 1.0] if len(raw) == 3 else [])
        else:
            try:
                z = value.get('z', value.get('place_z', value.get('marker_z')))
                if z is None:
                    raise KeyError('z')
                pose = [float(value['x']), float(value['y']), float(z)] + list(_IDENTITY_QUAT)
            except (KeyError, TypeError) as exc:
                raise ValueError('zone %r: needs x/y/z or a pose list' % name) from exc
            if all(k in value for k in ('qx', 'qy', 'qz', 'qw')):
                pose[3:] = [float(value['qx']), float(value['qy']),
                            float(value['qz']), float(value['qw'])]
        radius = float(value.get('radius_m', value.get('radius', radius)))
        tolerance = float(value.get('tolerance_m', tolerance))
    else:
        raise ValueError('zone %r: unsupported value %r' % (name, value))
    pose[3:] = _unit_quat(pose[3:])
    return ZoneSpec(name=name, pose=tuple(pose), radius_m=radius, tolerance_m=tolerance)


def _parse_workspace(raw: object) -> WorkspaceBox:
    if isinstance(raw, Mapping) and all(k in raw for k in ('x', 'y', 'z')):
        try:
            ranges = [raw[k] for k in ('x', 'y', 'z')]
            if all(isinstance(r, (list, tuple)) and len(r) == 2 for r in ranges):
                return WorkspaceBox(
                    tuple(float(r[0]) for r in ranges),
                    tuple(float(r[1]) for r in ranges))
        except (TypeError, ValueError):
            pass
    if isinstance(raw, Mapping):
        try:
            lo = raw.get('min') or raw.get('minimum') or raw.get('lower')
            hi = raw.get('max') or raw.get('maximum') or raw.get('upper')
            if lo is not None and hi is not None and len(lo) == 3 and len(hi) == 3:
                return WorkspaceBox(tuple(float(v) for v in lo),
                                    tuple(float(v) for v in hi))
        except (TypeError, ValueError):
            pass
    return WorkspaceBox()


def from_mapping(data: Mapping[str, object], *, source: str = 'mapping',
                 path: str = '') -> Layout:
    """Build a Layout from a decoded layout document (tolerant on shape)."""
    if not isinstance(data, Mapping):
        raise ValueError('layout document must be a JSON object')
    verification = data.get('verification') or {}
    zone_verification = verification.get('object_at_zone') or {} if isinstance(verification, Mapping) else {}
    tolerance = float(data.get('tolerance_m', zone_verification.get('tolerance_m', DEFAULT_TOLERANCE_M)))
    max_age = float(data.get('max_age_s', data.get('max_world_age_s',
                                                     data.get('max_age', DEFAULT_MAX_AGE_S))))
    raw_zones = data.get('zones') or {}
    zones: Dict[str, ZoneSpec] = {}
    if isinstance(raw_zones, Mapping):
        for name, value in raw_zones.items():
            zones[str(name)] = _zone_from(value, str(name), tolerance)
    elif isinstance(raw_zones, (list, tuple)):
        for item in raw_zones:
            if isinstance(item, Mapping) and 'name' in item:
                zones[str(item['name'])] = _zone_from(item, str(item['name']), tolerance)
    else:
        raise ValueError('layout zones must be an object or a list')
    # Shape 2: flat zone_<name>_x / _y / _z keys (the week1.yaml parameter style).
    flat: Dict[str, Dict[str, float]] = {}
    for key, value in data.items():
        if not isinstance(key, str) or not key.startswith('zone_'):
            continue
        head, _, tail = key.rpartition('_')
        if tail in ('x', 'y', 'z', 'qx', 'qy', 'qz', 'qw', 'radius'):
            flat.setdefault(head[len('zone_'):] if head.startswith('zone_') else head, {})
            flat[head[len('zone_'):] if head.startswith('zone_') else head][tail] = float(value)
    for name, fields in flat.items():
        if name and name not in zones:
            zones[name] = _zone_from(fields, name, tolerance)
    object_sizes: Dict[str, Tuple[float, float, float]] = {}
    raw_sizes = data.get('object_sizes') or {}
    if isinstance(raw_sizes, Mapping):
        for name, size in raw_sizes.items():
            if isinstance(size, (list, tuple)) and len(size) == 3:
                object_sizes[str(name)] = tuple(float(v) for v in size)
    raw_object_defs = data.get('objects') or {}
    if isinstance(raw_object_defs, Mapping):
        for name, definition in raw_object_defs.items():
            if isinstance(definition, Mapping) and isinstance(definition.get('size'), (list, tuple)):
                object_sizes[str(name)] = tuple(float(v) for v in definition['size'][:3])
    return Layout(zones=zones, workspace=_parse_workspace(
        data.get('workspace') or data.get('workspace_box')),
                  tolerance_m=tolerance, max_age_s=max_age, source=source,
                  path=path, object_sizes=object_sizes)


def default_layout(source: str = 'builtin:week1.yaml-defaults') -> Layout:
    zones = {name: ZoneSpec(name=name,
                            pose=tuple(xyz) + _IDENTITY_QUAT,
                            radius_m=DEFAULT_ZONE_RADIUS_M,
                            tolerance_m=DEFAULT_TOLERANCE_M)
             for name, xyz in _DEFAULT_ZONE_XY.items()}
    return Layout(zones=zones, workspace=WorkspaceBox(), tolerance_m=DEFAULT_TOLERANCE_M,
                  max_age_s=DEFAULT_MAX_AGE_S, source=source)


def default_layout_path() -> str:
    """Where the safety layer is expected to publish the layout."""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(os.path.dirname(here), 'flexcell_safety', 'layout.json')


def load_layout(path: str | None = None) -> Layout:
    """Load the layout, falling back to built-in defaults when it is absent.

    Never writes anything. A malformed file is a hard error (we do not silently
    guess coordinates that a robot would then be sent to).
    """
    candidates = [path] if path else [default_layout_path()]
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            with open(candidate, 'r', encoding='utf-8') as handle:
                data = json.load(handle)
            return from_mapping(data, source='file:%s' % os.path.basename(candidate),
                                path=candidate)
    return default_layout(source='builtin:no-layout-file')
