"""Shared fixtures: offline broker, layout and fake safety layer.

Nothing here imports rclpy or starts a simulator: the whole agent package must
be testable with plain python3 and PYTHONPATH=src/flexcell.
"""

from __future__ import annotations

import pytest

from flexcell_agent.broker import Broker, FakeBackend, FakeWorld
from flexcell_agent.layout import load_layout

from .fake_safety import FakeSafety


@pytest.fixture()
def layout():
    return load_layout()


@pytest.fixture()
def world(layout):
    return FakeWorld.create(layout=layout)


@pytest.fixture()
def safety(layout):
    return FakeSafety(layout=layout)


@pytest.fixture()
def backend(world):
    return FakeBackend(world=world)


@pytest.fixture()
def broker(safety, backend, layout):
    return Broker(safety, backend, layout=layout, program_id='test')
