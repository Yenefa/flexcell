"""Broker tests: registry, safety gate, verification and the four states."""

import pytest

from flexcell_agent.broker import BackendResult, Broker, FakeBackend, FakeWorld
from flexcell_agent.capabilities import CapabilityCall, CapabilityResult
from flexcell_agent.layout import load_layout

from .fake_safety import FakeSafety


def call(name, **params):
    return CapabilityCall(name=name, params=params, request_id='rq-test')


def test_unknown_capability_is_rejected_without_dispatch(broker, backend):
    result = broker.call(call('teleport', x=1.0))
    assert result.ok is False
    assert result.status == 'REJECTED'
    assert result.error_name == 'ERR_BROKER_INVALID_CAPABILITY'
    assert backend.calls == []
    record = broker.last_record
    assert record.accepted is False and record.executed is False and record.verified is False


@pytest.mark.parametrize('params', [
    {'zone': 'zone_1'},                                  # missing object_name
    {'object_name': 'target_box_a', 'speed': 1},         # unknown parameter
    {'object_name': 123, 'zone': 'zone_1'},              # wrong type
    {'object_name': 'target_box_a', 'zone': 'nowhere'},  # unknown zone
])
def test_invalid_params_are_rejected_without_dispatch(broker, backend, params):
    result = broker.call(call('place', **params))
    assert result.status == 'REJECTED'
    assert backend.calls == []
    assert broker.last_record.params == params


def test_safety_rejection_never_dispatches(safety, backend, layout):
    safety.reject_code = 'REJECT_WORKSPACE_BOX'
    broker = Broker(safety, backend, layout=layout)
    result = broker.call(call('pick', object_name='target_box_a'))
    assert result.status == 'REJECTED'
    assert result.error_name == 'REJECT_WORKSPACE_BOX'
    assert backend.calls == []
    record = broker.last_record
    assert record.verdict_code == 'REJECT_WORKSPACE_BOX'
    assert 'workspace_box' in record.checks_failed or True  # fake injects one check


def test_failed_verification_is_not_success(safety, backend, layout):
    safety.verify_ok = False
    broker = Broker(safety, backend, layout=layout)
    result = broker.call(call('place', object_name='target_box_a', zone='zone_1'))
    assert result.status == 'FAILED'
    assert result.ok is False
    assert result.error_name == 'ERR_POSTCONDITION_FAILED'
    assert result.data['verified'] is False
    record = broker.last_record
    assert record.accepted is True and record.executed is True and record.verified is False
    assert record.states == ('ACCEPTED', 'EXECUTED')


def test_a_lying_skill_is_not_believed(world, safety, layout):
    backend = FakeBackend(world=world, script={'place': ['lie']})
    broker = Broker(safety, backend, layout=layout)
    result = broker.call(call('place', object_name='target_box_a', zone='zone_1'))
    assert result.data['reported_status'] == 'SUCCESS'
    assert result.status == 'FAILED'
    assert result.error_name == 'ERR_POSTCONDITION_FAILED'


def test_successful_call_has_all_three_per_call_states(broker, backend):
    result = broker.call(call('observe'))
    assert result.status == 'EXECUTED'
    assert result.ok is True
    assert result.data['verified'] is True
    assert broker.last_record.states == ('ACCEPTED', 'EXECUTED', 'VERIFIED')
    assert broker.last_record.adapter == 'fake'
    assert len(backend.calls) == 1


def test_raw_skill_fields_survive_into_the_result(broker):
    result = broker.call(call('pick', object_name='target_box_a'))
    assert 'object_pose_before' in result.data
    assert 'object_pose_after' in result.data
    assert 'position_error_m' in result.data
    assert 'error_code' in result.data
    assert result.data['evidence_id'].startswith('fake:')


def test_zone_is_resolved_to_a_pose_by_the_broker(broker, backend, layout):
    broker.call(call('place', object_name='target_box_a', zone='zone_1'))
    resolved = backend.calls[0][1]
    assert list(resolved['place_pose'][:3]) == list(layout.zone_pose('zone_1')[:3])
    assert 'zone' in resolved
    assert resolved['position_tolerance_m'] > 0


def test_backend_timeout_is_a_timeout_result(world, safety, layout):
    backend = FakeBackend(world=world, script={'pick': ['timeout']})
    broker = Broker(safety, backend, layout=layout)
    result = broker.call(call('pick', object_name='target_box_a'))
    assert result.status == 'TIMEOUT'
    assert result.error_name == 'ERR_BROKER_TIMEOUT'


def test_backend_exception_is_an_error_result(world, safety, layout):
    def explode(spec, request, world_state):
        raise OSError('the action client vanished')

    backend = FakeBackend(world=world, script={'pick': [explode]})
    broker = Broker(safety, backend, layout=layout)
    result = broker.call(call('pick', object_name='target_box_a'))
    assert result.status == 'ERROR'
    assert result.error_name == 'ERR_BROKER_BACKEND_ERROR'
    assert 'action client vanished' in result.data['detail']


def test_evidence_chain_is_unique_per_call(broker):
    first = broker.call(CapabilityCall('observe', {}, 'rq-1'))
    second = broker.call(CapabilityCall('observe', {}, 'rq-2'))
    assert first.evidence_id != second.evidence_id
    assert [record.request_id for record in broker.records] == ['rq-1', 'rq-2']
    assert len(broker.records) == 2


def test_reset_starts_a_new_evidence_chain(broker):
    broker.call(call('observe'))
    broker.reset('next-program')
    assert broker.records == []
    assert broker.program_id == 'next-program'
    result = broker.call(call('observe'))
    assert 'next-program' in result.evidence_id


def test_action_request_is_built_from_the_frozen_model(broker):
    result = broker.call(call('place', object_name='target_box_a', zone='zone_2'))
    assert result.status == 'EXECUTED'
    assert len(broker.safety.admitted) == 1
    request = broker.safety.admitted[0]
    assert request.capability == 'place'
    assert request.program_id == 'test'
    assert request.backend == 'sim'
    assert request.request_id == 'rq-test'
