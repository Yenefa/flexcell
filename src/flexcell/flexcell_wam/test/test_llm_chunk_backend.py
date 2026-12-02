"""Offline tests for the LLM action-chunk proposer (fake transport, no network)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from flexcell_wam.llm_chunk_backend import LlmActionChunkBackend
from flexcell_wam.types import Observation
from flexcell_safety.model import ObjectState, WorldSnapshot


def world():
    obj = ObjectState("target_box_a", (0.22, 0.0, 0.0175, 0, 0, 0, 1), (0.035, 0.035, 0.035), True)
    return WorldSnapshot(revision=1, age_s=0.0, objects={"target_box_a": obj})


def ok_transport(_url, _headers, _payload, _timeout):
    return 200, {"choices": [{"message": {"content": '{"actions":[{"representation":"eef_se3","values":[0.22,0.0,0.20,0,0,0,1]}]}'}}],
                 "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}


def test_valid_chunk_and_provenance(tmp_path):
    key = tmp_path / "k"; key.write_text("secret")
    b = LlmActionChunkBackend(endpoint="http://x/v1/chat/completions", model="group/group",
                              api_key_file=str(key), transport=ok_transport)
    chunk = b.predict(Observation(world=world(), instruction="pick"), "put target_box_a into zone_1")
    assert chunk.horizon == 1 and chunk.source_kind == "llm_action_chunk"
    assert chunk.actions[0].values[:3] == (0.22, 0.0, 0.20)
    assert b.last_record.total_tokens == 15
    assert b.capabilities()["is_world_action_model"] is False


def test_http_error_is_typed(tmp_path):
    key = tmp_path / "k"; key.write_text("secret")
    b = LlmActionChunkBackend(endpoint="http://x", model="m", api_key_file=str(key),
                              transport=lambda *a: (500, {"error": "boom"}))
    try:
        b.predict(Observation(world=world(), instruction="x"), "x")
    except Exception as exc:
        assert "HTTP 500" in str(exc)
    else:
        raise AssertionError("must raise")


def test_bad_schema_is_typed(tmp_path):
    key = tmp_path / "k"; key.write_text("secret")
    bad = lambda *a: (200, {"choices": [{"message": {"content": "not json"}}]})
    b = LlmActionChunkBackend(endpoint="http://x", model="m", api_key_file=str(key), transport=bad)
    try:
        b.predict(Observation(world=world(), instruction="x"), "x")
    except Exception as exc:
        assert "action schema" in str(exc)
    else:
        raise AssertionError("must raise")


def test_missing_endpoint_is_typed(tmp_path):
    try:
        LlmActionChunkBackend(env={})
    except Exception as exc:
        assert "endpoint" in str(exc)
    else:
        raise AssertionError("must raise")
