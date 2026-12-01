"""Malformed layouts must fail loudly, never become permissive limits."""
import copy

import pytest

from flexcell_safety.layout import LayoutError, load_layout, validate_layout


def test_valid_packaged_layout_passes(cfg):
    validate_layout(cfg)


def test_bad_workspace_order_rejected(cfg):
    broken = copy.deepcopy(cfg)
    broken['workspace_box']['x'] = [0.45, -0.05]
    with pytest.raises(LayoutError, match='lower > upper'):
        validate_layout(broken)


def test_nonfinite_limit_rejected(cfg):
    broken = copy.deepcopy(cfg)
    broken['limits']['max_velocity_rad_s'] = float('inf')
    with pytest.raises(LayoutError, match='finite'):
        validate_layout(broken)


def test_missing_key_rejected(cfg):
    broken = copy.deepcopy(cfg)
    del broken['deadline_bounds_ms']
    with pytest.raises(LayoutError, match='missing layout key'):
        validate_layout(broken)
