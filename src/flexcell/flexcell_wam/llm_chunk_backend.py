"""LLM action-chunk proposer: the routing-group model proposes, the gate decides.

HONEST SCOPE: this is NOT a World Action Model. It has no world model, no
rollout and no learned dynamics; it is a general chat model asked for a short
sequence of end-effector waypoints. It exists to exercise the same WamBackend
contract and the same AdmissionBridge with a REAL model call, and its
capabilities() says so explicitly (is_world_action_model=False).
"""

from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from .errors import WamContractError, WamEndpointNotConfigured, WamBackendUnavailable
from .types import ActionChunk, Observation, WamAction

ENV_ENDPOINT = "FLEXCELL_LLM_ENDPOINT"
ENV_MODEL = "FLEXCELL_LLM_MODEL"
ENV_KEY_FILE = "FLEXCELL_LLM_API_KEY_FILE"


class WamLlmError(WamContractError):
    """Typed failure of the LLM action-chunk proposer."""


@dataclass
class LlmCallRecord:
    model: str
    endpoint: str
    prompt_sha256: str
    response_sha256: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_s: float
    http_status: int


def _read_key(path: str) -> str:
    if not path:
        raise WamEndpointNotConfigured("no api key file configured")
    try:
        text = open(path, "r", encoding="utf-8").read().strip()
    except OSError as exc:
        raise WamEndpointNotConfigured("cannot read api key file: %s" % exc)
    if not text:
        raise WamEndpointNotConfigured("api key file is empty")
    return text


def _urllib_post(url: str, headers: Mapping[str, str], payload: Mapping[str, Any],
                 timeout_s: float) -> Tuple[int, Dict[str, Any]]:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers=dict(headers), method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return int(response.status), json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return int(exc.code), {"error": exc.read().decode("utf-8", "replace")[:500]}


ACTION_SCHEMA = {
    "type": "object",
    "required": ["actions"],
    "properties": {
        "actions": {
            "type": "array",
            "minItems": 1,
            "maxItems": 5,
            "items": {
                "type": "object",
                "required": ["representation", "values"],
                "properties": {
                    "representation": {"enum": ["eef_se3", "eef_delta_se3"]},
                    "values": {"type": "array", "items": {"type": "number"},
                               "minItems": 7, "maxItems": 7},
                    "note": {"type": "string"},
                },
            },
        }
    },
}


class LlmActionChunkBackend:
    """WamBackend-compatible proposer backed by a real chat model."""

    name = "llm_action_chunk"

    def __init__(self, *, endpoint: Optional[str] = None, model: Optional[str] = None,
                 api_key_file: Optional[str] = None, timeout_s: float = 60.0,
                 max_tokens: int = 900, temperature: float = 0.0,
                 transport: Optional[Callable[..., Tuple[int, Dict[str, Any]]]] = None,
                 env: Optional[Mapping[str, str]] = None):
        environ = dict(os.environ if env is None else env)
        self.endpoint = str(endpoint or environ.get(ENV_ENDPOINT, "")).strip()
        self.model = str(model or environ.get(ENV_MODEL, "")).strip()
        if not self.endpoint:
            raise WamEndpointNotConfigured("no endpoint configured (%s)" % ENV_ENDPOINT)
        if not self.model:
            raise WamEndpointNotConfigured("no model configured (%s)" % ENV_MODEL)
        self.api_key_file = str(api_key_file or environ.get(ENV_KEY_FILE, "")).strip()
        self._api_key = _read_key(self.api_key_file)
        self.timeout_s = float(timeout_s)
        self.max_tokens = int(max_tokens)
        self.temperature = float(temperature)
        self.transport = transport or _urllib_post
        self.last_record: Optional[LlmCallRecord] = None
        self.last_raw: Dict[str, Any] = {}

    # -- WamBackend contract -------------------------------------------
    def capabilities(self) -> Dict[str, Any]:
        return {
            "backend": self.name,
            "model": self.model,
            "kind": "llm_action_chunk",
            "is_world_action_model": False,
            "inference": True,
            "note": "general chat model proposing waypoints; no world model",
        }

    def close(self) -> None:
        self._api_key = ""

    def predict(self, observation: Observation, instruction: str) -> ActionChunk:
        world = observation.world
        objects = {name: {"position": list(obj.position), "available": obj.available}
                   for name, obj in (world.objects or {}).items()}
        prompt = (
            "You are an action-chunk proposer for a 4-DOF OpenMANIPULATOR-X arm "
            "with a parallel gripper. The world frame is metres. "
            "Given the instruction and the observed objects, propose 1-3 end-effector "
            "waypoints as JSON only, matching this schema: "
            + json.dumps(ACTION_SCHEMA) +
            ". Use eef_se3 with absolute [x,y,z,qx,qy,qz,qw] in world frame; "
            "keep orientation identity and stay within reach 0.39 m. "
            "Instruction: " + instruction + ". Observed objects: " + json.dumps(objects)
        )
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "response_format": {"type": "json_object"},
        }
        headers = {"Authorization": "Bearer %s" % self._api_key,
                   "Content-Type": "application/json"}
        started = __import__("time").monotonic()
        status, response = self.transport(self.endpoint, headers, payload, self.timeout_s)
        elapsed = __import__("time").monotonic() - started
        if status != 200:
            raise WamBackendUnavailable("LLM endpoint returned HTTP %s: %s"
                                  % (status, str(response)[:300]))
        try:
            content = response["choices"][0]["message"]["content"]
            usage = response.get("usage") or {}
        except (KeyError, IndexError, TypeError) as exc:
            raise WamBackendUnavailable("malformed chat response: %s" % exc)
        try:
            document = json.loads(content)
            raw_actions = document["actions"]
        except (ValueError, KeyError, TypeError) as exc:
            raise WamBackendUnavailable("model did not return the action schema: %s" % exc)
        actions = []
        for index, item in enumerate(raw_actions):
            values = item.get("values") or []
            if len(values) != 7:
                raise WamBackendUnavailable("action %d has %d values, want 7" % (index, len(values)))
            actions.append(WamAction(
                index=index,
                representation=str(item.get("representation", "eef_se3")),
                values=tuple(float(v) for v in values),
                frame="world",
                dt_s=0.1,
                source="llm:%s" % self.model,
                metadata={"note": str(item.get("note", ""))},
            ))
        chunk = ActionChunk(
            actions=tuple(actions), horizon=len(actions), dt_s=0.1, frame="world",
            source_backend=self.name, source_kind="llm_action_chunk",
            instruction=instruction,
        )
        self.last_record = LlmCallRecord(
            model=self.model, endpoint=self.endpoint,
            prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
            response_sha256=hashlib.sha256(content.encode()).hexdigest(),
            prompt_tokens=int(usage.get("prompt_tokens", 0) or 0),
            completion_tokens=int(usage.get("completion_tokens", 0) or 0),
            total_tokens=int(usage.get("total_tokens", 0) or 0),
            latency_s=round(elapsed, 3), http_status=status,
        )
        self.last_raw = response
        return chunk


def provenance(backend: "LlmActionChunkBackend") -> Dict[str, Any]:
    record = backend.last_record
    if record is None:
        return {}
    return {"model": record.model, "endpoint": record.endpoint,
            "prompt_sha256": record.prompt_sha256,
            "response_sha256": record.response_sha256,
            "prompt_tokens": record.prompt_tokens,
            "completion_tokens": record.completion_tokens,
            "total_tokens": record.total_tokens,
            "latency_s": record.latency_s, "http_status": record.http_status,
            "is_world_action_model": False}
