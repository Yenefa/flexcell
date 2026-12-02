"""Tests for the real-LLM program author.

Hard rules for this file:
  * no network: every test injects a fake transport (and one test monkeypatches
    urllib.request.urlopen to prove nothing escapes);
  * no ROS, no simulator: the integration test uses the offline fake broker;
  * every "success" assertion checks the *evidence* (model, endpoint, prompt
    hash, usage numbers, program hash), not just that a string came back.
"""

import hashlib
import json
import urllib.request

import pytest

from flexcell_agent import llm_author
from flexcell_agent.capabilities import CATALOG
from flexcell_agent.llm_author import (
    AUTHOR_LLM, AUTHOR_LLM_FAILED, ERROR_BAD_RESPONSE, ERROR_BUDGET_EXHAUSTED,
    ERROR_BUDGET_SETTLE_REJECTED, ERROR_CAPABILITY_REJECT, ERROR_CONFIG,
    ERROR_NO_CAPABILITY_CALL, ERROR_SHAPE_REJECT, ERROR_STATIC_REJECT,
    ERROR_TRANSPORT, LLMProgramAuthor, LLMAuthorError, HTTPResponse,
    AuthorConfigError, BadResponse, BudgetExhausted, BudgetSettleRejected,
    CapabilityReject, NoCapabilityCall, ShapeReject, StaticReject, TransportError,
    build_capability_schema, build_system_prompt, extract_program, sha256_text,
    validate_program,
)
from flexcell_agent.runtime import RunLimits, run_program

ENDPOINT = 'https://api.deepseek.com/chat/completions'
MODEL = 'deepseek-flash'
FENCE = chr(96) * 3

# A realistic answer of the shape the prompt asks for: state, a bounded loop, a
# re-observe before every retry, a branch on the Result, and a raise at the end.
PROGRAM = '''# bounded retry controller: observe -> pick -> place -> verify_at
MAX_ATTEMPTS = 3
obj = 'target_box_a'
zone = 'zone_1'
done = False
attempt = 0
while attempt < MAX_ATTEMPTS and not done:
    attempt += 1
    ctx.state['attempt'] = attempt
    prior = ctx.state.get('last_error', '')
    if prior:
        ctx.log('attempt ' + str(attempt) + ' after error ' + prior)
    world = ctx.observe()
    entry = world.get('objects', {}).get(obj)
    if entry is None or not entry.get('available', False):
        ctx.log('object not visible, re-observing')
        continue
    picked = ctx.call('pick', object_name=obj, deadline_ms=20000)
    if not picked.ok:
        ctx.state['last_error'] = picked.error_name
        ctx.log('pick failed: ' + picked.error_name)
        continue
    placed = ctx.call('place', object_name=obj, zone=zone, deadline_ms=20000)
    if not placed.ok:
        ctx.state['last_error'] = placed.error_name
        ctx.log('place failed: ' + placed.error_name)
        continue
    check = ctx.call('verify_at', object_name=obj, zone=zone)
    if check.ok and check.verified:
        done = True
        ctx.state['ok'] = True
    else:
        ctx.state['last_error'] = check.error_name
if not done:
    raise RuntimeError('could not put ' + obj + ' into ' + zone)
ctx.log('done after ' + str(attempt) + ' attempt(s)')
'''

WORLD = {
    'revision': 7,
    'age_s': 0.04,
    'source': 'SIMULATION_GROUND_TRUTH',
    'objects': {
        'target_box_a': {'name': 'target_box_a', 'available': True,
                         'pose': [0.18, 0.0, 0.0175, 0.0, 0.0, 0.0, 1.0]},
        'target_box_b': {'name': 'target_box_b', 'available': True,
                         'pose': [0.24, 0.0, 0.0175, 0.0, 0.0, 0.0, 1.0]},
    },
    'carry_object': None,
}


# ---------------------------------------------------------------------------
# Test doubles: a transport and a ledger, both in memory
# ---------------------------------------------------------------------------
class FakeTransport:
    """Replays HTTPResponses (or raises) and records what was sent."""

    name = 'fake'

    def __init__(self, responses=(), *, raise_error=None):
        self.responses = list(responses)
        self.raise_error = raise_error
        self.calls = []

    def post_json(self, url, headers, payload, timeout_s):
        self.calls.append({'url': url, 'headers': dict(headers),
                           'payload': payload, 'timeout_s': timeout_s})
        if self.raise_error is not None:
            raise self.raise_error
        if not self.responses:
            raise AssertionError('the fake transport ran out of responses')
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class BudgetExceeded(RuntimeError):
    """Same class name the real ledger raises; the author translates by name."""


class FakeBudget:
    """A ledger with the real one's reserve/settle shape (and its price table)."""

    def __init__(self, *, fail=None, limit_microyuan=5_000_000,
                 committed_microyuan=598_354, path='fake-ledger.json'):
        self.path = path
        self.fail = fail
        self.limit_microyuan = limit_microyuan
        self.committed_microyuan = committed_microyuan
        self.reservations = []
        self.settlements = []

    def reserve(self, endpoint, payload):
        if self.fail == 'exhausted':
            raise BudgetExceeded('DeepSeek RMB 5 budget exhausted; no request sent')
        if self.fail == 'tariff':
            raise ValueError('budget tariff only permits official deepseek-flash')
        call_id = 'call-%d' % (len(self.reservations) + 1)
        self.reservations.append({'call_id': call_id, 'endpoint': endpoint,
                                  'payload': payload})
        return call_id

    def settle(self, call_id, response):
        if self.fail == 'settle':
            raise ValueError('provider usage exceeded reservation assumptions')
        usage = (response or {}).get('usage') or {}
        prompt, completion = usage.get('prompt_tokens'), usage.get('completion_tokens')
        if not isinstance(prompt, int) or not isinstance(completion, int):
            self.settlements.append({'call_id': call_id,
                                     'status': 'RESERVED_OR_UNKNOWN'})
            return {'call_id': call_id, 'status': 'RESERVED_OR_UNKNOWN'}
        cost = prompt * 2 + completion * 8      # microyuan, the ledger's tariff
        self.settlements.append({'call_id': call_id, 'cost_microyuan': cost})
        return {'call_id': call_id, 'upper_bound_cny': cost / 1_000_000,
                'status': 'USAGE_SETTLED_AT_PEAK_UNCACHED_CEILING'}


def completion(content, *, prompt_tokens=1180, completion_tokens=420,
               finish_reason='stop', with_usage=True, response_model='deepseek-flash',
               request_id='resp-abc123'):
    document = {'id': request_id, 'model': response_model, 'object': 'chat.completion',
                'choices': [{'index': 0, 'finish_reason': finish_reason,
                             'message': {'role': 'assistant', 'content': content}}]}
    if with_usage:
        document['usage'] = {'prompt_tokens': prompt_tokens,
                             'completion_tokens': completion_tokens,
                             'total_tokens': prompt_tokens + completion_tokens}
    return HTTPResponse(status=200, body=json.dumps(document), latency_ms=321.0)


def make_author(transport, *, budget=None, api_key_file=None, **kwargs):
    return LLMProgramAuthor(endpoint=ENDPOINT, model=MODEL, transport=transport,
                            budget=budget, api_key_file=api_key_file, env={},
                            **kwargs)


# ---------------------------------------------------------------------------
# Success path: a real 200, real usage numbers, a checked program
# ---------------------------------------------------------------------------
def test_success_records_usage_hashes_and_cost():
    transport = FakeTransport([completion(PROGRAM)])
    budget = FakeBudget()
    author = make_author(transport, budget=budget)
    authored = author.author('put target_box_a into zone_1, retry if the grasp fails',
                             WORLD, spec={'require_shape': True})
    provenance = authored.provenance

    # the program itself
    assert authored.source == PROGRAM.strip()
    assert authored.program.author == AUTHOR_LLM
    assert isinstance(authored.program, str)

    # identity of the call
    assert provenance.author == AUTHOR_LLM and provenance.ok is True
    assert provenance.model == MODEL
    assert provenance.endpoint == ENDPOINT
    assert provenance.calls == 1
    assert len(provenance.attempts) == 1
    attempt = provenance.attempts[0]
    assert attempt.outcome == 'ok'
    assert attempt.http_status == 200
    assert attempt.finish_reason == 'stop'
    assert attempt.response_model == 'deepseek-flash'
    assert attempt.provider_request_id == 'resp-abc123'

    # usage comes from the provider response, never from this code
    assert attempt.prompt_tokens == 1180
    assert attempt.completion_tokens == 420
    assert attempt.total_tokens == 1600
    assert provenance.prompt_tokens == 1180
    assert provenance.completion_tokens == 420
    assert provenance.total_tokens == 1600
    assert provenance.tokens_complete is True

    # cost comes from the ledger's settle()
    assert attempt.cost_microyuan == 1180 * 2 + 420 * 8
    assert provenance.cost_microyuan == 1180 * 2 + 420 * 8
    assert provenance.cost_complete is True
    assert len(budget.settlements) == 1

    # hashes are of the exact bytes we saw
    system = provenance.prompt_system
    user = provenance.prompt_user
    assert provenance.prompt_sha256 == hashlib.sha256(
        (system + '\x00' + user).encode()).hexdigest()
    assert provenance.source_sha256 == hashlib.sha256(
        PROGRAM.strip().encode()).hexdigest()
    assert attempt.prompt_sha256 == provenance.prompt_sha256
    assert provenance.catalog_sha256 == sha256_text(
        json.dumps(build_capability_schema(CATALOG), indent=1, sort_keys=True,
                   ensure_ascii=False))

    # the gates actually ran
    assert set(provenance.capabilities_used) == {'observe', 'pick', 'place', 'verify_at'}
    features = provenance.validation['features']
    assert features == {'branch': True, 'loop': True, 'retry': True, 'state': True,
                        'multi_capability': True, 'raise_on_exhaustion': True}
    assert provenance.response_extraction == 'raw'
    assert provenance.source_bytes == len(PROGRAM.strip().encode())


def test_payload_is_ledger_compatible_and_carries_the_task():
    transport = FakeTransport([completion(PROGRAM)])
    author = make_author(transport, budget=FakeBudget())
    author.author('把 target_box_a 放入 zone_1，若抓取失败重新观测再试', WORLD,
                  spec={'require_shape': True})
    payload = transport.calls[0]['payload']
    assert payload['model'] == MODEL
    assert isinstance(payload['max_tokens'], int) and payload['max_tokens'] > 0
    # the ledger's reserve() requires exactly this shape
    assert payload['thinking'] == {'type': 'disabled'}
    system, user = payload['messages'][0], payload['messages'][1]
    assert system['role'] == 'system' and user['role'] == 'user'
    assert 'target_box_a' in user['content'] and 'zone_1' in user['content']
    assert '若抓取失败重新观测再试' in user['content']
    for name in CATALOG:
        assert name in system['content']
    assert 'ctx.call' in system['content'] and 'ctx.state' in system['content']
    assert 'deadline_ms' in system['content']
    # the fake transport got no credential header because none was configured
    assert 'Authorization' not in transport.calls[0]['headers']


def test_without_a_ledger_the_thinking_field_is_not_sent():
    transport = FakeTransport([completion(PROGRAM)])
    author = make_author(transport, budget=None)
    author.author('put target_box_a into zone_1', WORLD)
    payload = transport.calls[0]['payload']
    assert 'thinking' not in payload
    assert author.last_provenance.cost_microyuan is None
    assert author.last_provenance.cost_complete is False


# ---------------------------------------------------------------------------
# Failure paths: typed, retried only when a repair can help, never faked
# ---------------------------------------------------------------------------
def test_http_500_then_success_is_a_retry_with_evidence_of_both():
    transport = FakeTransport([HTTPResponse(500, 'upstream exploded'),
                               completion(PROGRAM)])
    author = make_author(transport, budget=FakeBudget())
    authored = author.author('put target_box_a into zone_1', WORLD,
                             spec={'require_shape': True})
    assert authored.provenance.calls == 2
    first, second = authored.provenance.attempts
    assert first.outcome == 'transport'
    assert first.http_status == 500
    assert first.failure_code == ERROR_TRANSPORT
    assert 'HTTP 500' in first.failure_message
    assert second.outcome == 'ok'
    # only the successful answer is billed
    assert authored.provenance.total_tokens == 1600


def test_auth_failure_is_not_retried():
    transport = FakeTransport([HTTPResponse(401, 'invalid api key')])
    author = make_author(transport, budget=FakeBudget())
    with pytest.raises(TransportError) as excinfo:
        author.author('put target_box_a into zone_1', WORLD)
    assert excinfo.value.code == ERROR_TRANSPORT
    assert excinfo.value.http_status == 401
    assert len(transport.calls) == 1          # no pointless retry loop
    provenance = author.last_provenance
    assert provenance is not None and provenance.ok is False
    assert provenance.author == AUTHOR_LLM_FAILED
    assert provenance.attempts[0].failure_code == ERROR_TRANSPORT


def test_budget_refusal_sends_no_request_and_is_typed():
    transport = FakeTransport([completion(PROGRAM)])
    author = make_author(transport, budget=FakeBudget(fail='exhausted'))
    with pytest.raises(BudgetExhausted) as excinfo:
        author.author('put target_box_a into zone_1', WORLD)
    assert excinfo.value.code == ERROR_BUDGET_EXHAUSTED
    assert transport.calls == []              # nothing was paid for
    result = author.author_result('put target_box_a into zone_1', WORLD)
    assert result.author == AUTHOR_LLM_FAILED and result.ok is False
    assert result.error['code'] == ERROR_BUDGET_EXHAUSTED


def test_static_reject_exhausts_attempts_and_feeds_the_reason_back():
    transport = FakeTransport([completion('import os\nos.system("id")\n')] * 3)
    author = make_author(transport, budget=FakeBudget(), max_attempts=3)
    with pytest.raises(StaticReject) as excinfo:
        author.author('put target_box_a into zone_1', WORLD)
    error = excinfo.value
    assert error.code == ERROR_STATIC_REJECT
    assert error.rule == 'import-allowlist'
    assert error.lineno == 1
    assert error.exhausted is True
    assert len(transport.calls) == 3
    # the second and third prompts carry the gate's own verdict, not a guess
    second_user = transport.calls[1]['payload']['messages'][1]['content']
    assert 'REJECTED BY THE STATIC GATE' in second_user
    assert 'only math may be imported' in second_user
    assert len(error.attempts) == 3
    assert all(record.failure_code == ERROR_STATIC_REJECT
               for record in error.attempts)
    # and the failed result still carries the full attempt history
    transport.responses = [completion('import os\n')] * 3
    result = author.author_result('put target_box_a into zone_1', WORLD)
    assert result.author == AUTHOR_LLM_FAILED and result.program is None
    assert len(result.to_dict()['attempts']) == 3


def test_unknown_capability_from_the_model_is_a_capability_reject():
    bad = "ctx.observe()\nctx.call('teleport', object_name='target_box_a')\n"
    transport = FakeTransport([completion(bad)])
    author = make_author(transport, budget=FakeBudget(), max_attempts=1)
    with pytest.raises(CapabilityReject) as excinfo:
        author.author('teleport the box', WORLD)
    assert excinfo.value.code == ERROR_CAPABILITY_REJECT
    assert excinfo.value.rule == 'unknown-capability'
    assert 'teleport' in excinfo.value.message


def test_empty_program_is_a_static_reject():
    transport = FakeTransport([completion('')])
    author = make_author(transport, budget=FakeBudget(), max_attempts=1)
    with pytest.raises(StaticReject) as excinfo:
        author.author('put target_box_a into zone_1', WORLD)
    assert excinfo.value.rule == 'empty-program'


@pytest.mark.parametrize('source,rule', [
    ("ctx.observe()\nctx.call('grab', object_name='a')\n", 'unknown-capability'),
    ("ctx.observe()\nctx.call('place', object_name='a')\n", 'missing-parameter'),
    ("ctx.observe()\nctx.call('pick', object_name='a', zone='zone_1')\n",
     'unknown-parameter'),
    ("ctx.observe()\nctx.call('place', object_name='a', zone='zone_1',"
     " deadline_ms=-5)\n", 'invalid-parameter'),
    ("ctx.observe()\nctx.call('move_ee', x=0.1, y=0.0, z=0.2, qx=0.0, qy=0.0,"
     " qz=0.0, qw=1.0, profile='demo_fast')\n", 'invalid-parameter'),
    ("name = 'pick'\nctx.observe()\nctx.call(name, object_name='a')\n",
     'capability-name'),
])
def test_the_registry_gate_catches_each_parameter_mistake(source, rule):
    with pytest.raises(CapabilityReject) as excinfo:
        validate_program(source)
    assert excinfo.value.rule == rule
    assert excinfo.value.code == ERROR_CAPABILITY_REJECT


def test_a_program_without_a_capability_call_is_not_a_robot_program():
    with pytest.raises(NoCapabilityCall) as excinfo:
        validate_program('answer = 42\nctx.log(str(answer))\n')
    assert excinfo.value.code == ERROR_NO_CAPABILITY_CALL


def test_shape_gate_rejects_a_straight_line_sequence():
    straight = "ctx.call('pick', object_name='target_box_a')\n" \
               "ctx.call('place', object_name='target_box_a', zone='zone_1')\n"
    with pytest.raises(ShapeReject) as excinfo:
        validate_program(straight, require_shape=True)
    assert excinfo.value.code == ERROR_SHAPE_REJECT
    assert 'loop' in excinfo.value.missing


def test_settle_failure_is_typed_and_does_not_claim_success():
    transport = FakeTransport([completion(PROGRAM), completion(PROGRAM)])
    author = make_author(transport, budget=FakeBudget(fail='settle'),
                         max_attempts=1)
    with pytest.raises(BudgetSettleRejected) as excinfo:
        author.author('put target_box_a into zone_1', WORLD)
    assert excinfo.value.code == ERROR_BUDGET_SETTLE_REJECTED
    result = author.author_result('put target_box_a into zone_1', WORLD)
    assert result.author == AUTHOR_LLM_FAILED


def test_truncated_answer_is_a_bad_response():
    transport = FakeTransport([completion('ctx.observe()\nwhile True:',
                                          finish_reason='length')])
    author = make_author(transport, budget=FakeBudget(), max_attempts=1)
    with pytest.raises(BadResponse) as excinfo:
        author.author('put target_box_a into zone_1', WORLD)
    assert excinfo.value.code == ERROR_BAD_RESPONSE
    assert 'max_tokens' in excinfo.value.message


def test_missing_usage_is_reported_as_null_not_zero():
    transport = FakeTransport([completion(PROGRAM, with_usage=False)])
    author = make_author(transport, budget=FakeBudget())
    authored = author.author('put target_box_a into zone_1', WORLD,
                             spec={'require_shape': True})
    provenance = authored.provenance
    assert provenance.prompt_tokens is None
    assert provenance.completion_tokens is None
    assert provenance.tokens_complete is False
    assert provenance.cost_microyuan is None
    assert provenance.cost_complete is False
    assert provenance.attempts[0].budget_status == 'RESERVED_OR_UNKNOWN'


def test_llm_failed_result_never_contains_a_program():
    transport = FakeTransport([HTTPResponse(503, 'no model')] * 2)
    author = make_author(transport, budget=FakeBudget(), max_attempts=1)
    result = author.author_result('put target_box_a into zone_1', WORLD)
    assert result.author == AUTHOR_LLM_FAILED
    assert result.program is None
    assert result.source == ''
    assert 'author=template' not in json.dumps(result.to_dict())
    assert result.to_dict()['source'] == ''
    with pytest.raises(LLMAuthorError):
        result.to_program_source()


# ---------------------------------------------------------------------------
# Response extraction: raw, fenced, JSON-wrapped, fenced JSON, prose + fence
# ---------------------------------------------------------------------------
@pytest.mark.parametrize('content,kind', [
    (PROGRAM, 'raw'),
    (FENCE + 'python\n' + PROGRAM + FENCE, 'fenced'),
    (FENCE + '\n' + PROGRAM + FENCE, 'fenced'),
    (json.dumps({'program': PROGRAM}), 'json.raw'),
    (json.dumps({'source': PROGRAM}), 'json.raw'),
    (FENCE + 'json\n' + json.dumps({'program': PROGRAM}) + FENCE,
     'fenced.json.raw'),
    ('Here is the program you asked for:\n' + FENCE + 'python\n' + PROGRAM + FENCE
     + '\nIt retries three times.', 'fenced'),
])
def test_extraction_accepts_every_shape_a_chat_model_produces(content, kind):
    program, extraction = extract_program(content)
    assert program.strip() == PROGRAM.strip()
    assert extraction == kind


def test_json_wrapped_answer_is_accepted_end_to_end():
    transport = FakeTransport([completion(json.dumps({'program': PROGRAM}))])
    author = make_author(transport, budget=FakeBudget())
    authored = author.author('put target_box_a into zone_1', WORLD,
                             spec={'require_shape': True})
    assert authored.source == PROGRAM.strip()
    assert authored.provenance.response_extraction == 'json.raw'


def test_extraction_does_not_invent_a_program():
    assert extract_program('') == ('', 'empty')
    program, kind = extract_program('I cannot do that with these capabilities.')
    assert program == 'I cannot do that with these capabilities.'
    assert kind == 'raw'          # and the AST gate is what rejects it


# ---------------------------------------------------------------------------
# The prompt itself: registry, safety, API, constraints
# ---------------------------------------------------------------------------
def test_the_prompt_carries_the_registry_the_api_and_the_safety_rules():
    prompt = build_system_prompt()
    for name in CATALOG:
        assert name in prompt
    for needle in ('ctx.call', 'ctx.observe', 'ctx.state', 'ctx.iters',
                   'SafetyLayer.admit', 'deadline_ms', 'AST whitelist',
                   'RuntimeError', 'max_source_bytes', 'forbidden_names',
                   'retry a recoverable failure', 'explicit attempt bound'):
        assert needle in prompt, needle


def test_a_capability_subset_shrinks_the_registry_the_model_sees():
    transport = FakeTransport([completion(PROGRAM)])
    author = make_author(transport, budget=FakeBudget())
    author.author('put target_box_a into zone_1', WORLD,
                  spec={'capabilities': ['observe', 'pick', 'place', 'verify_at',
                                         'move_ee'],
                        'forbid_capabilities': 'move_ee'})
    system = transport.calls[0]['payload']['messages'][0]['content']
    assert '"move_ee"' not in system
    user = transport.calls[0]['payload']['messages'][1]['content']
    assert 'capabilities you must NOT call: move_ee' in user
    assert author.last_provenance.catalog_names == ('observe', 'pick', 'place',
                                                    'verify_at')


# ---------------------------------------------------------------------------
# Configuration errors are loud, and no test ever touches the network
# ---------------------------------------------------------------------------
def test_configuration_errors_are_loud():
    with pytest.raises(AuthorConfigError) as excinfo:
        LLMProgramAuthor(model=MODEL, env={})
    assert excinfo.value.code == ERROR_CONFIG
    with pytest.raises(AuthorConfigError):
        LLMProgramAuthor(endpoint=ENDPOINT, env={})
    with pytest.raises(AuthorConfigError):
        make_author(FakeTransport(), api_key_file='/nonexistent/key')
    with pytest.raises(AuthorConfigError):
        LLMProgramAuthor(endpoint=ENDPOINT, model=MODEL, transport=FakeTransport(),
                         budget_file='/nonexistent/ledger.json', env={})
    with pytest.raises(AuthorConfigError):
        make_author(FakeTransport(), max_tokens=10 ** 9)
    with pytest.raises(AuthorConfigError):
        make_author(FakeTransport()).author('   ', WORLD)


def test_endpoint_normalisation():
    assert llm_author._normalise_endpoint(ENDPOINT) == ENDPOINT
    assert (llm_author._normalise_endpoint('https://api.deepseek.com/v1/') ==
            'https://api.deepseek.com/v1/chat/completions')
    assert (llm_author._normalise_endpoint('http://127.0.0.1:8081') ==
            'http://127.0.0.1:8081/v1/chat/completions')


def test_no_test_can_reach_the_network(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('a test tried to open a URL')

    monkeypatch.setattr(urllib.request, 'urlopen', forbidden)
    transport = FakeTransport([completion(PROGRAM)])
    author = make_author(transport, budget=FakeBudget())
    authored = author.author('put target_box_a into zone_1', WORLD,
                             spec={'require_shape': True})
    assert authored.provenance.ok is True
    assert len(transport.calls) == 1


# ---------------------------------------------------------------------------
# The authored program is not just text: the runtime accepts and runs it
# ---------------------------------------------------------------------------
def test_the_validated_program_runs_through_the_runtime(broker):
    validate_program(PROGRAM, require_shape=True)     # the same gate the author uses
    result = run_program(PROGRAM, broker, RunLimits(wall_s=30))
    assert result.outcome == 'COMPLETED', result.failure
    assert result.failure is None
    assert any(call.verified for call in result.calls)
    assert any(event.kind in ('branch', 'loop', 'call') for event in result.trace)


def test_the_retry_branch_really_retries_after_a_failed_grasp(broker, backend):
    from flexcell_agent.broker import FakeWorld

    backend.world = FakeWorld.create()
    backend.enqueue('pick', 'grasp_fail')            # first grasp fails, once
    result = run_program(PROGRAM, broker, RunLimits(wall_s=30))
    assert result.outcome == 'COMPLETED', result.failure
    names = [name for name, _ in backend.calls]
    assert names.count('pick') == 2                  # the retry is real
    assert names.count('place') == 1
    assert names.count('observe') >= 2               # re-observed before the retry
    assert result.state['attempt'] == 2


def test_extract_program_skips_leading_prose():
    from flexcell_agent.llm_author import extract_program
    text = "Here is the program:\n\nimport math\nMAX = 3\nctx.state[\"x\"] = 1\n"
    program, kind = extract_program(text)
    assert program.startswith("import math"), program[:60]
    assert "Here is" not in program


def test_extract_program_keeps_plain_source():
    from flexcell_agent.llm_author import extract_program
    text = "import math\nctx.state[\"x\"] = 1\n"
    program, kind = extract_program(text)
    assert program.startswith("import math")
