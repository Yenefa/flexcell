"""Load and validate layout.json, the L2 single source of truth.

The safety layer is rule-based admission plus ground-truth recheck. It is NOT
formal verification and it does NOT defend against a malicious program: it
checks bounds, freshness, authorisation and measured postconditions.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping

DEFAULT_LAYOUT_PATH = Path(__file__).with_name('layout.json')

REQUIRED_KEYS = (
    'schema_version', 'frame', 'workspace_box', 'zones', 'obstacles', 'objects',
    'trajectory_targets', 'limits', 'max_world_age_s', 'max_calls_per_10s',
    'deadline_bounds_ms', 'collision', 'verification',
)


class LayoutError(ValueError):
    """layout.json is missing a required field or contains an impossible value."""


def _number(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LayoutError('%s must be a number, got %r' % (where, value))
    result = float(value)
    if not math.isfinite(result):
        raise LayoutError('%s must be finite, got %r' % (where, value))
    return result


def _triple(value: Any, where: str) -> tuple[float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise LayoutError('%s must be a 3-vector, got %r' % (where, value))
    return tuple(_number(v, '%s[%d]' % (where, i)) for i, v in enumerate(value))


def validate_layout(cfg: Mapping[str, Any]) -> None:
    """Fail loudly on a malformed layout; a bad limit must never be used silently."""
    if not isinstance(cfg, Mapping):
        raise LayoutError('layout must be a mapping')
    for key in REQUIRED_KEYS:
        if key not in cfg:
            raise LayoutError('missing layout key %r' % key)

    box = cfg['workspace_box']
    for axis in ('x', 'y', 'z'):
        bounds = box.get(axis)
        if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
            raise LayoutError('workspace_box.%s must be [lower, upper]' % axis)
        lower, upper = (_number(v, 'workspace_box.%s' % axis) for v in bounds)
        if lower > upper:
            raise LayoutError('workspace_box.%s lower > upper' % axis)

    for name, zone in cfg['zones'].items():
        for key in ('x', 'y', 'place_z', 'marker_z', 'radius'):
            _number(zone.get(key), 'zones.%s.%s' % (name, key))
        if _number(zone['radius'], 'zones.%s.radius' % name) <= 0:
            raise LayoutError('zones.%s.radius must be positive' % name)

    for obstacle in cfg['obstacles']:
        lo = _triple(obstacle['aabb']['min'], 'obstacle %s min' % obstacle['name'])
        hi = _triple(obstacle['aabb']['max'], 'obstacle %s max' % obstacle['name'])
        if any(a > b for a, b in zip(lo, hi)):
            raise LayoutError('obstacle %s AABB min > max' % obstacle['name'])

    for name, joint in cfg['limits']['joints'].items():
        lower = _number(joint['lower'], 'joint %s lower' % name)
        upper = _number(joint['upper'], 'joint %s upper' % name)
        if lower > upper:
            raise LayoutError('joint %s lower > upper' % name)
        if _number(joint['max_velocity'], 'joint %s max_velocity' % name) < 0:
            raise LayoutError('joint %s max_velocity must be non-negative' % name)
    for key in ('max_velocity_rad_s', 'max_acceleration_rad_s2'):
        if _number(cfg['limits'][key], 'limits.%s' % key) <= 0:
            raise LayoutError('limits.%s must be positive' % key)
    for name, profile in cfg['limits']['motion_profiles'].items():
        for key in ('velocity_scaling', 'acceleration_scaling'):
            value = _number(profile[key], 'profile %s.%s' % (name, key))
            if not 0.0 <= value <= 1.0:
                raise LayoutError('profile %s.%s must be in [0, 1]' % (name, key))
    if cfg['limits']['default_motion_profile'] not in cfg['limits']['motion_profiles']:
        raise LayoutError('default_motion_profile is not in motion_profiles')

    if _number(cfg['max_world_age_s'], 'max_world_age_s') < 0:
        raise LayoutError('max_world_age_s must be non-negative')
    if _number(cfg.get('tight_world_age_s', 0.0), 'tight_world_age_s') < 0:
        raise LayoutError('tight_world_age_s must be non-negative')
    if _number(cfg['max_calls_per_10s'], 'max_calls_per_10s') < 1:
        raise LayoutError('max_calls_per_10s must be at least 1')

    bounds = cfg['deadline_bounds_ms']
    lower = _number(bounds['min'], 'deadline_bounds_ms.min')
    upper = _number(bounds['max'], 'deadline_bounds_ms.max')
    if lower > upper:
        raise LayoutError('deadline_bounds_ms.min > max')
    for capability, value in bounds['default'].items():
        number = _number(value, 'deadline default for %s' % capability)
        if number != 0 and not lower <= number <= upper:
            raise LayoutError('deadline default for %s outside bounds' % capability)

    collision = cfg['collision']
    if _number(collision['ee_radius_m'], 'collision.ee_radius_m') <= 0:
        raise LayoutError('collision.ee_radius_m must be positive')
    if _number(collision['sample_step_m'], 'collision.sample_step_m') <= 0:
        raise LayoutError('collision.sample_step_m must be positive')

    for name, values in cfg['verification'].items():
        if isinstance(values, Mapping):
            for key, value in values.items():
                number = _number(value, 'verification.%s.%s' % (name, key))
                if number < 0:
                    raise LayoutError('verification.%s.%s must be non-negative' % (name, key))


def load_layout(path: str | Path | None = None) -> dict[str, Any]:
    """Read layout.json from disk and validate it before any check can use it."""
    source = Path(path) if path is not None else DEFAULT_LAYOUT_PATH
    with source.open('r', encoding='utf-8') as handle:
        cfg = json.load(handle)
    validate_layout(cfg)
    return cfg


def layout_sha256(cfg: Mapping[str, Any]) -> str:
    """Stable digest of the layout actually used, for the audit trail."""
    encoded = json.dumps(cfg, sort_keys=True, separators=(',', ':'), default=str).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()
