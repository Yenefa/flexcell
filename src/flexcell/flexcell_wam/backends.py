"""WAM backends: Protocol, deterministic shadow, programmable mock, HTTP adapter.

Only the HTTP adapter can ever talk to a real model server, and it refuses to
be constructed without an explicitly supplied endpoint. Shadow and mock declare
themselves as non-inference in every call; no code here fabricates a model
result, a latency that looks like inference, or an evidence id from a server.

ROS is never imported here. The downstream motion path belongs to the existing
Broker/RosBackend; this module only produces ActionChunk data.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Mapping, Optional, Protocol, runtime_checkable

from .errors import (
    WamBackendUnavailable, WamContractError, WamEndpointNotConfigured, WamTimeout,
)
from .fixture import SHADOW_BACKEND_NAME, SOURCE_DISCLAIMER, fixture_sha256, shadow_chunk
from .types import (
    EEF_SE3_RPY, WORLD_FRAME, ActionChunk, Observation, WamAction,
)

MOCK_BACKEND_NAME = 'mock_backend'
HTTP_BACKEND_NAME = 'http_adapter'


@runtime_checkable
class WamBackend(Protocol):
    """The swap-able model boundary. No ROS handle, no file, no implicit world."""

    def predict(self, observation: Observation, instruction: str) -> ActionChunk:
        ...

    def capabilities(self) -> Mapping[str, object]:
        ...

    def close(self) -> None:
        ...


def _instruction(observation: Observation, instruction: str) -> str:
    text = instruction or observation.instruction
    if not isinstance(text, str) or not text.strip():
        raise WamContractError('predict needs a non-empty instruction')
    return text


class ShadowWamBackend:
    """Replays a pinned, hand-written fixture. There is no model here."""

    backend_name = SHADOW_BACKEND_NAME

    def __init__(self) -> None:
        self.closed = False
        self.predict_calls = 0

    def predict(self, observation: Observation, instruction: str = '') -> ActionChunk:
        if self.closed:
            raise WamBackendUnavailable('shadow backend is closed')
        if not isinstance(observation, Observation):
            raise WamContractError('predict needs an Observation')
        text = _instruction(observation, instruction)
        observation.validate_fresh(max_age_s=5.0)
        self.predict_calls += 1
        chunk = shadow_chunk()
        return ActionChunk(
            actions=chunk.actions, horizon=chunk.horizon, dt_s=chunk.dt_s,
            frame=chunk.frame, source_backend=self.backend_name,
            source_kind=chunk.source_kind, instruction=text,
            created_wall_s=time.monotonic(), fixture_sha256=fixture_sha256(),
        )

    def capabilities(self) -> Mapping[str, object]:
        return {
            'kind': 'shadow_fixture',
            'backend_name': self.backend_name,
            'inference': False,
            'model': None,
            'fixture_sha256': fixture_sha256(),
            'disclaimer': SOURCE_DISCLAIMER,
            'predict_calls': self.predict_calls,
        }

    def close(self) -> None:
        self.closed = True


class MockWamBackend:
    """Programmable failures for bridge tests/benchmarks; never claims inference.

    Script entries: an ActionChunk (returned as-is), a WamError instance
    (raised), or one of: ok, rpy, out_of_range, stale, timeout, fail, garbage.
    """

    backend_name = MOCK_BACKEND_NAME

    def __init__(self, *, latency_s: float = 0.0) -> None:
        self.latency_s = float(latency_s)
        self.script: List[Any] = []
        self.closed = False
        self.predict_calls = 0

    def enqueue(self, behaviour: Any) -> None:
        self.script.append(behaviour)

    def set_default(self, behaviour: Any) -> None:
        self.default = behaviour

    default: Any = 'ok'

    def predict(self, observation: Observation, instruction: str = '') -> ActionChunk:
        if self.closed:
            raise WamBackendUnavailable('mock backend is closed')
        if not isinstance(observation, Observation):
            raise WamContractError('predict needs an Observation')
        _instruction(observation, instruction)
        self.predict_calls += 1
        behaviour = self.script.pop(0) if self.script else self.default
        if self.latency_s:
            time.sleep(self.latency_s)
        if isinstance(behaviour, BaseException):
            raise behaviour
        if isinstance(behaviour, ActionChunk):
            return behaviour
        if behaviour == 'timeout':
            raise WamTimeout('mock backend timed out (injected)')
        if behaviour == 'fail':
            raise WamBackendUnavailable('mock backend failed (injected)')
        if behaviour == 'garbage':
            raise WamContractError('mock backend emitted malformed data (injected)')
        if behaviour == 'rpy':
            return ActionChunk(
                actions=(WamAction(index=0, representation=EEF_SE3_RPY,
                                   values=(0.18, 0.0, 0.24, 0.1, 0.0, 0.0),
                                   frame=WORLD_FRAME, dt_s=0.1,
                                   source='mock:rpy[0]'),),
                horizon=1, dt_s=0.1, frame=WORLD_FRAME,
                source_backend=self.backend_name, source_kind='mock_injected',
                instruction='mock rpy', created_wall_s=time.monotonic())
        if behaviour == 'out_of_range':
            return ActionChunk(
                actions=(WamAction(index=0, representation='eef_se3',
                                   values=(0.9, 0.0, 0.24, 0.0, 0.0, 0.0, 1.0),
                                   frame=WORLD_FRAME, dt_s=0.1,
                                   source='mock:out_of_range[0]'),),
                horizon=1, dt_s=0.1, frame=WORLD_FRAME,
                source_backend=self.backend_name, source_kind='mock_injected',
                instruction='mock out of range', created_wall_s=time.monotonic())
        if behaviour == 'stale':
            chunk = shadow_chunk()
            return ActionChunk(
                actions=chunk.actions, horizon=chunk.horizon, dt_s=chunk.dt_s,
                frame=chunk.frame, source_backend=self.backend_name,
                source_kind='mock_injected', instruction='mock stale',
                created_wall_s=time.monotonic() - 3600.0)
        if behaviour == 'ok':
            chunk = shadow_chunk()
            return ActionChunk(
                actions=chunk.actions, horizon=chunk.horizon, dt_s=chunk.dt_s,
                frame=chunk.frame, source_backend=self.backend_name,
                source_kind='mock_injected', instruction=_instruction(observation, instruction),
                created_wall_s=time.monotonic())
        raise ValueError('unknown MockWamBackend behaviour %r' % behaviour)

    def capabilities(self) -> Mapping[str, object]:
        return {'kind': 'mock', 'backend_name': self.backend_name, 'inference': False,
                'model': None, 'queued': len(self.script), 'predict_calls': self.predict_calls}

    def close(self) -> None:
        self.closed = True


class HttpWamBackend:
    """OpenAI-compatible-ish action endpoint ADAPTER SKELETON.

    It makes a real HTTP request only when an endpoint was explicitly given,
    and it never invents a response. There is no retry that could be presented
    as a second inference, no local fallback to shadow/mock, and no ROS import.
    """

    backend_name = HTTP_BACKEND_NAME

    def __init__(self, endpoint: str = '', *, model: str = '',
                 api_key: str = '', timeout_s: float = 20.0) -> None:
        if not isinstance(endpoint, str) or not endpoint.strip():
            raise WamEndpointNotConfigured(
                'HttpWamBackend requires an explicit endpoint; no default is invented')
        parsed = urllib.parse.urlparse(endpoint)
        if parsed.scheme not in ('http', 'https') or not parsed.netloc:
            raise WamEndpointNotConfigured('invalid endpoint %r' % endpoint)
        self.endpoint = endpoint
        self.model = model
        self.api_key = api_key        # explicit argument only; never read from env
        self.timeout_s = float(timeout_s)
        self.closed = False
        self.predict_calls = 0
        self.last_response_meta: Dict[str, Any] = {}

    def predict(self, observation: Observation, instruction: str = '') -> ActionChunk:
        if self.closed:
            raise WamBackendUnavailable('HTTP backend is closed')
        if not isinstance(observation, Observation):
            raise WamContractError('predict needs an Observation')
        text = _instruction(observation, instruction)
        observation.validate_fresh(max_age_s=5.0)
        payload = {
            'model': self.model,
            'instruction': text,
            'observation': observation.to_dict(),
        }
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        headers = {'Content-Type': 'application/json'}
        if self.api_key:
            headers['Authorization'] = 'Bearer ' + self.api_key
        request = urllib.request.Request(self.endpoint, data=body,
                                         headers=headers, method='POST')
        self.predict_calls += 1
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                raw = response.read().decode('utf-8', errors='replace')
                status = int(getattr(response, 'status', 0) or 0)
        except (urllib.error.URLError, OSError) as exc:
            if 'timed out' in str(exc).lower() or isinstance(exc, TimeoutError):
                raise WamTimeout('HTTP backend timed out: %s' % exc) from None
            raise WamBackendUnavailable('HTTP backend request failed: %s' % exc) from None
        try:
            document = json.loads(raw)
        except ValueError as exc:
            raise WamContractError('HTTP backend returned invalid JSON: %s' % exc) from None
        if not isinstance(document, Mapping):
            raise WamContractError('HTTP backend response must be a JSON object')
        chunk_payload = document.get('action_chunk', document)
        self.last_response_meta = {
            'http_status': status,
            'response_keys': sorted(str(key) for key in document.keys()),
        }
        try:
            return ActionChunk.from_dict(chunk_payload)
        except (WamContractError, TypeError, ValueError, KeyError) as exc:
            raise WamContractError('HTTP backend returned an invalid ActionChunk: %s'
                                   % exc) from None

    def capabilities(self) -> Mapping[str, object]:
        return {
            'kind': 'http_adapter', 'backend_name': self.backend_name,
            'inference': False,          # adapter only; a response is not claimed here
            'verified_inference': False,  # no benchmark has established it in this repo
            'endpoint_configured': True,
            'model': self.model or None,
            'predict_calls': self.predict_calls,
            'last_response_meta': dict(self.last_response_meta),
        }

    def close(self) -> None:
        self.closed = True
