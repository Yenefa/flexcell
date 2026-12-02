"""Bridge tests: unknown/stale/rpy/out-of-range rejects, safety is authoritative."""

from __future__ import annotations

import json
import time

import pytest

from flexcell_wam.bridge import AdmissionBridge, AdmissionRecord
from flexcell_wam.errors import WamError
from flexcell_wam.fixture import fixture_sha256, shadow_chunk
from flexcell_wam.types import (
    EEF_SE3, EEF_SE3_RPY, WORLD_FRAME, ActionChunk, WamAction,
)


def action(representation, values, frame=WORLD_FRAME, index=0):
    return WamAction(index=index, representation=representation, values=tuple(values),
                     frame=frame, dt_s=0.1, source='test:bridge[%d]' % index)


def chunk(actions=None, *, backend='shadow_fixture', kind='hand_written_fixture',
          created_wall_s=None):
    actions = tuple(actions or (action(EEF_SE3, (0.18, 0.0, 0.24, 0.0, 0.0, 0.0, 1.0)),))
    return ActionChunk(actions=actions, horizon=len(actions), dt_s=0.1, frame=WORLD_FRAME,
                       source_backend=backend, source_kind=kind,
                       instruction='put target_box_a into zone_1',
                       created_wall_s=time.monotonic()
                       if created_wall_s is None else created_wall_s,
                       fixture_sha256=fixture_sha256())


def test_shadow_chunk_is_admitted_per_action(bridge, observation):
    records = bridge.admit_chunk(shadow_chunk(), observation)
    assert len(records) == 3
    assert [record.allowed for record in records] == [True, True, False]
    assert records[0].code == 'OK' and records[0].stage == 'none'
    assert records[0].capability == 'move_ee'
    assert len(records[0].checks) == 9
    assert all(check['passed'] for check in records[0].checks)
    assert records[2].code == 'ERR_WAM_GRIPPER_REQUIRES_SKILL'
    assert records[2].stage == 'projection'


def test_unknown_backend_is_rejected_before_safety(safety, observation):
    bridge = AdmissionBridge(safety)
    record = bridge.admit_action(
        action(EEF_SE3, (0.18, 0.0, 0.24, 0.0, 0.0, 0.0, 1.0)),
        observation, chunk(backend='mystery_model'))
    assert record.allowed is False
    assert record.code == 'ERR_WAM_UNKNOWN_BACKEND'
    assert record.stage == 'backend'


def test_registering_an_adapter_allows_it(safety, observation):
    bridge = AdmissionBridge(safety, known_backends=('shadow_fixture',))
    http_chunk = chunk(backend='http_adapter', kind='http_response')
    assert bridge.admit_action(http_chunk.actions[0], observation, http_chunk).allowed is False
    bridge.register_backend('http_adapter', {'kind': 'http_adapter'})
    assert bridge.admit_action(http_chunk.actions[0], observation, http_chunk).allowed is True


def test_stale_action_chunk_is_rejected(bridge, observation):
    stale = chunk(created_wall_s=time.monotonic() - 3600.0)
    record = bridge.admit_action(stale.actions[0], observation, stale)
    assert record.allowed is False
    assert record.code == 'ERR_WAM_STALE'
    assert record.stage == 'freshness'


def test_stale_observation_is_rejected(bridge):
    from .conftest import make_world
    from flexcell_wam.types import Observation
    observation = Observation(world=make_world(), instruction='x',
                              captured_wall_s=time.monotonic() - 3600.0)
    record = bridge.admit_action(chunk().actions[0], observation, chunk())
    assert record.allowed is False
    assert record.code == 'ERR_WAM_STALE'


def test_rpy_action_is_rejected_at_projection(bridge, observation):
    rpy = chunk((action(EEF_SE3_RPY, (0.18, 0.0, 0.24, 0.1, 0.0, 0.0)),))
    record = bridge.admit_action(rpy.actions[0], observation, rpy)
    assert record.allowed is False
    assert record.code == 'ERR_WAM_RPY_NOT_SUPPORTED'
    assert record.stage == 'projection'


def test_out_of_reach_is_rejected_at_projection(bridge, observation):
    far = chunk((action(EEF_SE3, (0.4, 0.29, 0.24, 0.0, 0.0, 0.0, 1.0)),))
    record = bridge.admit_action(far.actions[0], observation, far)
    assert record.allowed is False
    assert record.code == 'ERR_WAM_UNREACHABLE'
    assert record.stage == 'projection'


def test_outside_workspace_box_is_rejected_by_safety(bridge, observation):
    outside = chunk((action(EEF_SE3, (0.0, 0.355, 0.10, 0.0, 0.0, 0.0, 1.0)),))
    record = bridge.admit_action(outside.actions[0], observation, outside)
    assert record.allowed is False
    assert record.stage == 'safety'
    assert record.code == 'REJECT_WORKSPACE_BOX'
    failed = [check['name'] for check in record.checks if not check['passed']]
    assert failed == ['workspace_box']


def test_safety_exception_is_recorded_not_swallowed(observation):
    class ExplodingSafety:
        def admit(self, *args, **kwargs):
            raise RuntimeError('safety exploded')

    bridge = AdmissionBridge(ExplodingSafety())
    record = bridge.admit_action(chunk().actions[0], observation, chunk())
    assert record.allowed is False
    assert record.code == 'ERR_WAM_SAFETY_EXCEPTION'
    assert record.stage == 'safety'
    assert 'RuntimeError' in record.detail


def test_dispatch_callback_runs_only_for_allowed_actions(bridge, observation):
    dispatched = []
    bridge.on_allowed = lambda request, world, robot: dispatched.append(request.capability)
    bridge.admit_chunk(shadow_chunk(), observation)
    assert dispatched == ['move_ee', 'move_ee']


def test_records_are_json_serialisable(bridge, observation):
    records = bridge.admit_chunk(shadow_chunk(), observation)
    payload = [record.to_dict() for record in records]
    text = json.dumps(payload)
    assert 'shadow_fixture' in text and fixture_sha256() in text
    assert bridge.records == records


def test_request_id_traces_fixture_and_index(bridge, observation):
    records = bridge.admit_chunk(shadow_chunk(), observation)
    assert records[0].request_id.startswith('test-wam:' + fixture_sha256())
    assert records[0].request_id.endswith(':0')
    assert records[1].request_id.endswith(':1')


def test_world_source_overrides_observation_snapshot(safety, observation):
    from .conftest import make_world
    fresh = make_world(age_s=0.01, revision=99)
    bridge = AdmissionBridge(safety, world_source=lambda: fresh)
    record = bridge.admit_action(chunk().actions[0], observation, chunk())
    freshness = [check for check in record.checks if check['name'] == 'freshness'][0]
    assert freshness['observed']['revision'] == 99


def test_admit_chunk_rejects_wrong_types(bridge):
    with pytest.raises(TypeError):
        bridge.admit_chunk('not a chunk', 'not an observation')
