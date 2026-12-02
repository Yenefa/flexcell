"""Backend tests: shadow is a fixture, mock is programmable, HTTP never fakes."""

from __future__ import annotations

import json
import urllib.error

import pytest

from flexcell_wam.backends import (
    HTTP_BACKEND_NAME, MOCK_BACKEND_NAME, SHADOW_BACKEND_NAME, HttpWamBackend,
    MockWamBackend, ShadowWamBackend, WamBackend,
)
from flexcell_wam.errors import (
    WamBackendUnavailable, WamContractError, WamEndpointNotConfigured, WamTimeout,
)
from flexcell_wam.fixture import SHADOW_FIXTURE, fixture_sha256


def test_backends_satisfy_the_protocol(shadow, mock_backend):
    assert isinstance(shadow, WamBackend)
    assert isinstance(mock_backend, WamBackend)
    assert isinstance(HttpWamBackend('http://127.0.0.1:9/actions'), WamBackend)


def test_shadow_replays_the_pinned_fixture(shadow, observation):
    chunk = shadow.predict(observation, 'put target_box_a into zone_1')
    assert chunk.source_backend == SHADOW_BACKEND_NAME
    assert chunk.source_kind == 'hand_written_fixture'
    assert chunk.fixture_sha256 == fixture_sha256()
    assert chunk.horizon == len(SHADOW_FIXTURE['actions'])
    assert [a.representation for a in chunk.actions] == [
        raw['representation'] for raw in SHADOW_FIXTURE['actions']]


def test_shadow_is_deterministic_but_timestamped(shadow, observation):
    first = shadow.predict(observation, 'x')
    second = shadow.predict(observation, 'x')
    assert [a.values for a in first.actions] == [a.values for a in second.actions]
    assert second.created_wall_s >= first.created_wall_s
    assert SHADOW_FIXTURE['actions'][0]['values'] == [0.18, 0.0, 0.24, 0.0, 0.0, 0.0, 1.0]


def test_shadow_capabilities_deny_inference(shadow):
    caps = shadow.capabilities()
    assert caps['inference'] is False
    assert caps['model'] is None
    assert caps['kind'] == 'shadow_fixture'
    assert 'NOT model inference' in caps['disclaimer']


def test_shadow_rejects_non_observation(shadow):
    with pytest.raises(WamContractError):
        shadow.predict('not an observation', 'x')


def test_closed_backend_refuses_to_predict(shadow, mock_backend, observation):
    shadow.close()
    mock_backend.close()
    with pytest.raises(WamBackendUnavailable):
        shadow.predict(observation, 'x')
    with pytest.raises(WamBackendUnavailable):
        mock_backend.predict(observation, 'x')


def test_mock_defaults_to_ok(mock_backend, observation):
    chunk = mock_backend.predict(observation, 'x')
    assert chunk.source_backend == MOCK_BACKEND_NAME
    assert mock_backend.capabilities()['inference'] is False


@pytest.mark.parametrize('behaviour,error', [
    ('fail', WamBackendUnavailable),
    ('timeout', WamTimeout),
    ('garbage', WamContractError),
])
def test_mock_injects_typed_failures(mock_backend, observation, behaviour, error):
    mock_backend.enqueue(behaviour)
    with pytest.raises(error):
        mock_backend.predict(observation, 'x')


def test_mock_can_inject_rpy_and_out_of_range(mock_backend, observation):
    mock_backend.enqueue('rpy')
    mock_backend.enqueue('out_of_range')
    rpy = mock_backend.predict(observation, 'x')
    far = mock_backend.predict(observation, 'x')
    assert rpy.actions[0].representation == 'eef_se3_rpy'
    assert far.actions[0].values[0] == pytest.approx(0.9)


def test_mock_can_inject_stale_chunk(mock_backend, observation):
    mock_backend.enqueue('stale')
    chunk = mock_backend.predict(observation, 'x')
    assert chunk.age_s() > 3000.0


def test_mock_can_raise_a_behaviour_exception(mock_backend, observation):
    mock_backend.enqueue(ValueError('custom'))
    with pytest.raises(ValueError):
        mock_backend.predict(observation, 'x')


def test_http_without_endpoint_is_a_typed_error():
    with pytest.raises(WamEndpointNotConfigured) as excinfo:
        HttpWamBackend()
    assert excinfo.value.code == 'ERR_WAM_ENDPOINT_NOT_CONFIGURED'
    with pytest.raises(WamEndpointNotConfigured):
        HttpWamBackend('   ')


def test_http_rejects_a_non_http_endpoint():
    with pytest.raises(WamEndpointNotConfigured):
        HttpWamBackend('file:///etc/passwd')


def _response(payload):
    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return json.dumps(payload).encode('utf-8')

    return Response()


def test_http_predict_parses_a_well_formed_chunk(monkeypatch, observation, shadow):
    chunk = shadow.predict(observation, 'x')
    payload = chunk.to_dict()
    payload['source_backend'] = HTTP_BACKEND_NAME
    payload['source_kind'] = 'http_response'
    monkeypatch.setattr('urllib.request.urlopen', lambda *a, **k: _response({'action_chunk': payload}))
    backend = HttpWamBackend('http://127.0.0.1:9/actions', model='wam-test')
    result = backend.predict(observation, 'x')
    assert result.source_backend == HTTP_BACKEND_NAME
    assert backend.capabilities()['verified_inference'] is False
    assert backend.predict_calls == 1


def test_http_timeout_maps_to_typed_timeout(monkeypatch, observation):
    def explode(*args, **kwargs):
        raise urllib.error.URLError('timed out')

    monkeypatch.setattr('urllib.request.urlopen', explode)
    backend = HttpWamBackend('http://127.0.0.1:9/actions', timeout_s=1.0)
    with pytest.raises(WamTimeout):
        backend.predict(observation, 'x')


def test_http_network_failure_is_not_swallowed(monkeypatch, observation):
    def explode(*args, **kwargs):
        raise urllib.error.URLError('connection refused')

    monkeypatch.setattr('urllib.request.urlopen', explode)
    backend = HttpWamBackend('http://127.0.0.1:9/actions')
    with pytest.raises(WamBackendUnavailable):
        backend.predict(observation, 'x')


def test_http_invalid_json_is_a_contract_error(monkeypatch, observation):
    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b'not json'

    monkeypatch.setattr('urllib.request.urlopen', lambda *a, **k: Response())
    backend = HttpWamBackend('http://127.0.0.1:9/actions')
    with pytest.raises(WamContractError):
        backend.predict(observation, 'x')
