"""LLM Program Author (L5): a real model authors the program, the gate decides.

WHAT THIS MODULE IS
-------------------
The generation stage of the agent loop, and nothing else:

    task text + world + capability registry
      -> prompt -> [one real, budgeted model call] -> raw text
      -> program extraction (raw / fenced / JSON-wrapped)
      -> AST gate (flexcell_agent.sandbox, the runtime's own gate)
      -> capability-registry gate (this module, over CATALOG / ParamSpec)
      -> ProgramSource(author='llm') + complete provenance

It is deliberately separate from flexcell_agent.author: that module's
deterministic template path is the benchmark baseline and is not touched here.
A caller that wants the template selects it explicitly
(author.author_task(mode='template')); this module never emits one, because a
template dressed up as a model output would invalidate every number measured
downstream.

WHAT THIS MODULE IS NOT
-----------------------
Generation is not permission. Nothing here executes a program, nothing here
talks to the SafetyLayer, and a program that leaves this module still has to
pass run_program()'s AST gate, the Broker's registry/parameter check, and
SafetyLayer.admit()/verify() before anything moves. The program has exactly one
channel to the robot -- ctx.call(name, **params) -- so authoring cannot create a
way around the safety layer; it can only propose calls that the broker may then
refuse. The checks here are a *cheap early reject* for the model's benefit (they
turn a bad program into a line-numbered repair prompt), not the ability
boundary: runtime.py + worker.py + broker.py + the safety layer remain the
boundary, and they are unchanged.

FAILURE POLICY (the whole point of the module)
----------------------------------------------
A model call that fails is reported as a model call that failed. There is no
silent fallback anywhere in this file:

* if the endpoint is down, the ledger refuses the reservation, the response is
  malformed or unusable, or the program is outside the language subset,
  author() raises a typed LLMAuthorError carrying the attempts so far;
* author_result() never raises for those conditions and returns
  author='llm_failed' with the same provenance an audit would ask for, and with
  program=None -- so there is no program to mistake for a generated one.

The only path to author='llm' is a settled HTTP 200 whose extracted program
passed both gates. Token counts, cost and timings are copied from the provider
response and the ledger, never estimated here; when a response reports no usage
the provenance says null, not zero.

TYPED FAILURES
--------------
    LLM_AUTHOR_CONFIG                  bad or missing configuration (endpoint, model, key, catalog, ledger)
    LLM_AUTHOR_BUDGET_EXHAUSTED        the RMB ledger refused the reservation; no request was sent
    LLM_AUTHOR_BUDGET_SETTLE_REJECTED  the provider's usage broke the reservation assumptions
    LLM_AUTHOR_TRANSPORT_ERROR         no HTTP answer, or a non-200 answer
    LLM_AUTHOR_BAD_RESPONSE            HTTP 200 whose body is not a usable completion
    LLM_AUTHOR_STATIC_REJECT           the AST gate refused the program
    LLM_AUTHOR_CAPABILITY_REJECT       an unregistered capability or illegal literal parameters
    LLM_AUTHOR_NO_CAPABILITY_CALL      the program never calls the robot
    LLM_AUTHOR_SHAPE_REJECT            the program lacks a requested shape feature (require_shape)

Coordinates with the rest of the package
----------------------------------------
* flexcell_agent.sandbox       -- the authoritative AST whitelist (used, not re-implemented)
* flexcell_agent.capabilities  -- CATALOG / ParamSpec / validate_params (used, not re-implemented)
* flexcell_agent.author        -- ProgramSource (a str subclass) and the template baseline
* flexcell_skills.inference_budget.InferenceBudget -- the authorized RMB ledger (reserve/settle)
"""

from __future__ import annotations

import re

import ast
import hashlib
import importlib.util
import json
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable as IterableABC
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from . import sandbox
from .author import ProgramSource
from .capabilities import (
    CATALOG, ParamError, CapabilitySpec, jsonable, validate_params,
)

# ---------------------------------------------------------------------------
# Identity and error codes
# ---------------------------------------------------------------------------
AUTHOR_LLM = 'llm'
AUTHOR_LLM_FAILED = 'llm_failed'

ERROR_CONFIG = 'LLM_AUTHOR_CONFIG'
ERROR_BUDGET_EXHAUSTED = 'LLM_AUTHOR_BUDGET_EXHAUSTED'
ERROR_BUDGET_SETTLE_REJECTED = 'LLM_AUTHOR_BUDGET_SETTLE_REJECTED'
ERROR_TRANSPORT = 'LLM_AUTHOR_TRANSPORT_ERROR'
ERROR_BAD_RESPONSE = 'LLM_AUTHOR_BAD_RESPONSE'
ERROR_STATIC_REJECT = 'LLM_AUTHOR_STATIC_REJECT'
ERROR_CAPABILITY_REJECT = 'LLM_AUTHOR_CAPABILITY_REJECT'
ERROR_NO_CAPABILITY_CALL = 'LLM_AUTHOR_NO_CAPABILITY_CALL'
ERROR_SHAPE_REJECT = 'LLM_AUTHOR_SHAPE_REJECT'

ENV_ENDPOINT = 'FLEXCELL_LLM_ENDPOINT'
ENV_MODEL = 'FLEXCELL_LLM_MODEL'
ENV_API_KEY_FILE = 'FLEXCELL_LLM_API_KEY_FILE'
ENV_BUDGET_FILE = 'FLEXCELL_LLM_BUDGET_FILE'
ENV_TIMEOUT_S = 'FLEXCELL_LLM_TIMEOUT_S'
ENV_MAX_TOKENS = 'FLEXCELL_LLM_MAX_TOKENS'
ENV_THINKING = 'FLEXCELL_LLM_THINKING'

# A markdown fence without a literal backtick in this file's source.
_FENCE = chr(96) * 3

MAX_PROMPT_CHARS = 60_000          # what we are willing to keep in provenance
MAX_WORLD_CHARS = 6_000            # what we are willing to show the model
MAX_PROGRAM_CHARS = 20_000         # cap on a rejected program kept as evidence
MAX_ATTEMPTS_LIMIT = 6
MAX_TOKENS_LIMIT = 65_536          # the ledger's own cap (InferenceBudget.MAX_OUTPUT_TOKENS)
RETRYABLE_HTTP = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 529})
PROFILE_HINT = 'demo_veryslow, demo_slow, demo_default'


# ---------------------------------------------------------------------------
# Typed failures
# ---------------------------------------------------------------------------
class LLMAuthorError(Exception):
    """Base class: every failure of this module is typed and carries evidence.

    'code' is one of the LLM_AUTHOR_* strings above. 'attempts' holds the
    AttemptRecord objects produced before the failure, so a caller can write an
    honest log line and a researcher can see what the model actually said.
    """

    code = 'LLM_AUTHOR_ERROR'
    retryable = False

    def __init__(self, message: str, *, detail: str = '', rule: str = '',
                 lineno: int = 0, attempts: Sequence['AttemptRecord'] = (),
                 http_status: Optional[int] = None, exhausted: bool = False,
                 missing: Sequence[str] = (), retryable: Optional[bool] = None):
        super().__init__(message)
        if retryable is not None:
            self.retryable = bool(retryable)
        self.message = str(message)
        self.detail = str(detail or '')
        self.rule = str(rule or '')
        self.lineno = int(lineno or 0)
        self.attempts = tuple(attempts)
        self.http_status = http_status
        self.exhausted = bool(exhausted)
        self.missing = tuple(missing)

    def to_dict(self) -> Dict[str, object]:
        return {
            'code': self.code,
            'message': self.message,
            'detail': self.detail,
            'rule': self.rule,
            'lineno': int(self.lineno),
            'http_status': self.http_status,
            'retryable': bool(self.retryable),
            'exhausted': bool(self.exhausted),
            'missing': list(self.missing),
            'attempts': [record.to_dict() for record in self.attempts],
        }


class AuthorConfigError(LLMAuthorError):
    code = ERROR_CONFIG


class BudgetExhausted(LLMAuthorError):
    code = ERROR_BUDGET_EXHAUSTED


class BudgetSettleRejected(LLMAuthorError):
    code = ERROR_BUDGET_SETTLE_REJECTED


class TransportError(LLMAuthorError):
    code = ERROR_TRANSPORT


class BadResponse(LLMAuthorError):
    code = ERROR_BAD_RESPONSE


class StaticReject(LLMAuthorError):
    code = ERROR_STATIC_REJECT


class CapabilityReject(LLMAuthorError):
    code = ERROR_CAPABILITY_REJECT


class NoCapabilityCall(LLMAuthorError):
    code = ERROR_NO_CAPABILITY_CALL


class ShapeReject(LLMAuthorError):
    code = ERROR_SHAPE_REJECT


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def sha256_text(text: str) -> str:
    """Stable hash of exactly the bytes we hashed (UTF-8, no normalisation)."""
    return hashlib.sha256(str(text).encode('utf-8')).hexdigest()


def _cap(text: str, limit: int) -> str:
    text = '' if text is None else str(text)
    return text if len(text) <= limit else text[:limit] + (
        '\n... [truncated %d chars]' % (len(text) - limit))


def _finite_float(value: Any, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number or number in (float('inf'), float('-inf')):
        return default
    return number


def _int_or_none(value: Any) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


# ---------------------------------------------------------------------------
# Transport: one narrow HTTP seam, injectable so tests never touch the network
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class HTTPResponse:
    """A raw HTTP answer: status plus body text. Parsing happens above this."""

    status: int
    body: str
    latency_ms: float = 0.0


class UrllibTransport:
    """POST JSON with urllib. The only networking code in this module."""

    name = 'urllib'

    def post_json(self, url: str, headers: Mapping[str, str],
                  payload: Mapping[str, object], timeout_s: float) -> HTTPResponse:
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        request = urllib.request.Request(url, data=body, headers=dict(headers),
                                         method='POST')
        started = time.perf_counter()
        opener = urllib.request.urlopen
        host = urllib.parse.urlparse(url).hostname
        if host in ('localhost', '127.0.0.1', '::1', '0.0.0.0'):
            # A local model server must not be routed through an HTTP proxy.
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({})).open
        try:
            with opener(request, timeout=timeout_s) as response:
                status = int(getattr(response, 'status', 200) or 200)
                text = response.read().decode('utf-8', errors='replace')
        except urllib.error.HTTPError as exc:          # a real answer: 4xx/5xx
            try:
                text = exc.read().decode('utf-8', errors='replace')
            except Exception:                          # pragma: no cover - defensive
                text = ''
            return HTTPResponse(status=int(exc.code), body=text,
                                latency_ms=(time.perf_counter() - started) * 1000.0)
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
            raise TransportError(
                'no HTTP answer from %s: %s: %s' % (url, type(exc).__name__, exc),
                retryable=True,
                detail='the call outcome is unknown; the ledger keeps its full reservation',
            ) from None
        return HTTPResponse(status=status, body=text,
                            latency_ms=(time.perf_counter() - started) * 1000.0)


# ---------------------------------------------------------------------------
# Completion parsing
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Completion:
    """The usable part of an OpenAI-compatible chat completion."""

    document: Mapping[str, object]
    content: str
    finish_reason: str = ''
    response_model: str = ''
    provider_request_id: str = ''
    usage: Mapping[str, object] = field(default_factory=dict)

    @property
    def prompt_tokens(self) -> Optional[int]:
        return _int_or_none(self.usage.get('prompt_tokens'))

    @property
    def completion_tokens(self) -> Optional[int]:
        return _int_or_none(self.usage.get('completion_tokens'))

    @property
    def total_tokens(self) -> Optional[int]:
        total = _int_or_none(self.usage.get('total_tokens'))
        if total is not None:
            return total
        prompt, completion = self.prompt_tokens, self.completion_tokens
        if prompt is None or completion is None:
            return None
        return prompt + completion


def _snippet(text: str, limit: int = 400) -> str:
    text = ' '.join((text or '').split())
    return text if len(text) <= limit else text[:limit] + '...'


def parse_completion(response: HTTPResponse) -> Completion:
    """Turn an HTTPResponse into a Completion, or raise a typed error.

    Nothing here invents data: an answer without a message is a failure, an
    answer cut off at max_tokens is a failure, and a provider error envelope is
    a failure with the provider's own message attached.
    """
    status = int(response.status or 0)
    if status != 200:
        raise TransportError(
            'HTTP %d from the model endpoint: %s' % (status, _snippet(response.body)),
            http_status=status,
            retryable=(status in RETRYABLE_HTTP or status >= 500),
            detail='no program was accepted from this attempt',
        )
    try:
        document = json.loads(response.body)
    except (TypeError, ValueError) as exc:
        raise BadResponse('HTTP 200 but the body is not JSON (%s): %s'
                          % (type(exc).__name__, _snippet(response.body)),
                          retryable=True) from None
    if not isinstance(document, Mapping):
        raise BadResponse('HTTP 200 but the body is not a JSON object (got %s)'
                          % type(document).__name__, retryable=False)
    error = document.get('error')
    if error:
        detail = (error.get('message') if isinstance(error, Mapping) else str(error)) or ''
        code = ''
        if isinstance(error, Mapping):
            code = str(error.get('code') or error.get('type') or '')
        raise TransportError(
            'the provider returned an error: %s%s'
            % (_snippet(detail), (' [%s]' % code) if code else ''),
            retryable=code.lower() not in ('invalid_api_key', 'authentication_error'),
            detail=_snippet(response.body, 800))
    choices = document.get('choices')
    if not isinstance(choices, list) or not choices:
        raise BadResponse('the response has no choices: %s' % _snippet(response.body),
                          retryable=True)
    choice = choices[0] if isinstance(choices[0], Mapping) else {}
    message = choice.get('message') if isinstance(choice.get('message'), Mapping) else {}
    content = message.get('content')
    if content is None:
        content = choice.get('text')
    if not isinstance(content, str):
        raise BadResponse('the response carries no text content (content=%r)'
                          % (content,), retryable=True)
    finish_reason = str(choice.get('finish_reason') or '')
    if finish_reason == 'length':
        raise BadResponse(
            'the model was cut off at max_tokens before finishing the program '
            '(finish_reason=length); raise max_tokens or demand a shorter program',
            retryable=True)
    usage = document.get('usage') if isinstance(document.get('usage'), Mapping) else {}
    return Completion(
        document=document,
        content=content,
        finish_reason=finish_reason,
        response_model=str(document.get('model') or ''),
        provider_request_id=str(document.get('id') or ''),
        usage=dict(usage),
    )


# ---------------------------------------------------------------------------
# Program extraction: the model may answer raw, fenced, or JSON-wrapped
# ---------------------------------------------------------------------------
_JSON_PROGRAM_KEYS = ('program', 'source', 'code', 'python', 'program_source',
                      'program_text', 'content')
_FENCE_HEADERS = frozenset({'', 'python', 'py', 'python3', 'json', 'text', 'plaintext'})


def _extract_from_json_text(text: str, depth: int) -> Tuple[str, str]:
    try:
        document = json.loads(text)
    except (TypeError, ValueError):
        return '', ''
    if not isinstance(document, Mapping):
        return '', ''
    for key in _JSON_PROGRAM_KEYS:
        value = document.get(key)
        if isinstance(value, str) and value.strip():
            inner, inner_kind = extract_program(value, depth=depth + 1)
            if inner:
                return inner, ('json.' + inner_kind if inner_kind else 'json')
    return '', ''


_TAG_ONLY = re.compile(r"^\s*</?[A-Za-z][A-Za-z0-9_-]*\s*>\s*$")


def _strip_tag_wrappers(text: str) -> str:
    """Drop chat-template wrapper lines such as </final> around the program.

    Measured 2026-12-01: deepseek-flash returns a correct program followed by a
    literal </final> line. That is markup, not source; leaving it in makes the
    AST gate report a syntax error at the last line and throws away a valid
    program. Only whole tag-only lines are removed, never code.
    """
    lines = (text or "").splitlines()
    while lines and _TAG_ONLY.match(lines[-1]):
        lines.pop()
    while lines and _TAG_ONLY.match(lines[0]):
        lines.pop(0)
    return chr(10).join(lines).strip()


def extract_program(content: str, *, depth: int = 0) -> Tuple[str, str]:
    """Return (program_text, extraction_kind) without judging the program.

    Handles the three shapes a chat model actually produces: bare source, a
    fenced block, and a JSON object that carries the source in one of its
    fields. Extraction never repairs the program: whatever comes out goes to the
    AST gate, which is where authority lives.
    """
    text = _strip_tag_wrappers((content or '').strip())
    if not text:
        return '', 'empty'
    if depth > 3:
        return text, 'raw'
    if text[0] in '{[':
        program, kind = _extract_from_json_text(text, depth)
        if program:
            return program, kind
    if _FENCE in text:
        bodies: List[str] = []
        for chunk in text.split(_FENCE)[1:]:
            newline = chunk.find('\n')
            header = chunk[:newline].strip().lower() if newline >= 0 else ''
            body = chunk[newline + 1:] if newline >= 0 and header in _FENCE_HEADERS else chunk
            bodies.append(body.strip())
        for body in bodies:
            if 'ctx.' in body:
                program, kind = extract_program(body, depth=depth + 1)
                return program, ('fenced.' + kind if kind and kind != 'raw' else 'fenced')
        for body in bodies:
            if body:
                program, kind = extract_program(body, depth=depth + 1)
                return program, ('fenced.' + kind if kind and kind != 'raw' else 'fenced')
    return _slice_after_prose(text), 'raw'


def _slice_after_prose(text: str) -> str:
    """Drop a chatty preamble before a code block the fence marker missed.

    Measured 2026-12-03: group/group sometimes answers "Here is the program:"
    followed by bare source (no fence). The AST gate must still judge the code;
    this only removes the prose, it never repairs a statement.
    """
    lines = text.splitlines()
    for index in range(1, min(len(lines), 40)):
        raw_line = lines[index]
        line = raw_line.strip()
        previous = lines[index - 1].strip()
        if not line or raw_line[:1].isspace() or not _CODE_START.match(line):
            continue
        if previous and not previous.endswith(":"):
            continue
        prefix = lines[:index]
        if any(("ctx." in item) or _CODE_START.match(item.strip())
               for item in prefix):
            continue
        candidate = chr(10).join(lines[index:]).strip()
        if "ctx." in candidate:
            return candidate
    return text


_CODE_START = __import__("re").compile(
    r"^(import\s|from\s+\S+\s+import\s|def\s|class\s|[A-Z][A-Z0-9_]*\s*=|ctx\.)")


# ---------------------------------------------------------------------------
# The capability registry, as the model sees it
# ---------------------------------------------------------------------------
def build_capability_schema(catalog: Optional[Mapping[str, CapabilitySpec]] = None
                            ) -> Dict[str, object]:
    """The registry as JSON-schema-like data: the model's only legal vocabulary."""
    spec_map = dict(catalog or CATALOG)
    schema: Dict[str, object] = {}
    for name in sorted(spec_map):
        spec = spec_map[name]
        params: Dict[str, object] = {}
        for param_name, param in spec.params.items():
            item: Dict[str, object] = {'kind': param.kind,
                                       'required': bool(param.required)}
            if not param.required:
                item['default'] = jsonable(param.default)
            if param.minimum is not None:
                item['minimum'] = param.minimum
            if param.maximum is not None:
                item['maximum'] = param.maximum
            if param.choices:
                item['choices'] = list(param.choices)
            if param.unit:
                item['unit'] = param.unit
            if param.description:
                item['description'] = param.description
            params[param_name] = item
        schema[name] = {
            'action': spec.action,
            'safety_class': spec.safety_class,
            'timeout_s': spec.timeout_s,
            'preconditions': list(spec.preconditions),
            'postconditions': list(spec.postconditions),
            'params': params,
        }
    return schema


def build_language_contract() -> Dict[str, object]:
    """The sandbox rules, read *from* the sandbox module so they cannot drift."""
    return {
        'gate': 'flexcell_agent.sandbox (AST whitelist, runs before anything executes)',
        'allowed_statements': [
            'assignment / augmented assignment / annotated assignment',
            'if / elif / else',
            'for over range(n) or ctx.iters(n)',
            'while with an explicit counter or a break',
            'break / continue / pass',
            'try / except / else / finally',
            'def (at most 1 nesting level, no decorators, no *args/**kwargs)',
            'return / raise (only RuntimeError, ValueError, TimeoutError)',
            'f-strings, list/dict/tuple/set literals, comprehensions, lambda (max 2 args)',
            'import math / from math import <name>',
        ],
        'forbidden': [
            'class, async/await, with, yield, del, assert, match, walrus (:=), star args, **kwargs',
            'any import other than math',
            'any attribute or name starting with underscore (dunder introspection)',
            'eval, exec, compile, open, input, breakpoint, getattr/setattr/hasattr, globals/locals/vars/dir',
            'str.format (use f-strings instead)',
            'a while loop whose test is the constant True without a break',
        ],
        'forbidden_names': sorted(sandbox.FORBIDDEN_NAMES),
        'allowed_builtin_calls': sorted(sandbox.ALLOWED_BUILTIN_CALLS),
        'allowed_attributes': sorted(sandbox.ALLOWED_ATTRIBUTES),
        'allowed_raise': sorted(sandbox.ALLOWED_RAISE),
        'limits': {
            'max_source_bytes': sandbox.MAX_SOURCE_BYTES,
            'max_function_nesting': sandbox.MAX_FUNCTION_NESTING,
            'max_lambda_args': sandbox.MAX_LAMBDA_ARGS,
        },
    }


def build_safety_contract() -> Dict[str, object]:
    """What the independent safety layer does with every call (contract 3.2).

    This is a summary for the model, not the authority: the numbers live in the
    safety layer (fake_safety.py mirrors them for offline tests).
    """
    return {
        'who_decides': 'the independent SafetyLayer.admit()/verify() -- NOT the program '
                       'and NOT the author',
        'per_call_checks': [
            'the world snapshot must be fresh (observe first; a stale snapshot is a REJECT)',
            'the object must exist in the world view and be available',
            'the target pose must be inside the workspace box',
            'deadline_ms must be 0 (server default) or within [500, 60000] ms',
            'the backend must be sim',
            'a motion rate limit applies (about 10 motion calls per 10 s)',
        ],
        'postconditions_verified_by_the_layer': [
            'world_fresh', 'object_carried', 'object_released', 'object_at_zone',
            'pose_reached',
        ],
        'rules_for_the_program': [
            'a REJECTED call moved nothing: treat it as failure, never as success',
            'do not blind-retry a motion failure; re-observe, then decide',
            'never claim success you did not verify (check .verified or verify_at)',
            'no program text can bypass admit(); there is no other robot API',
        ],
    }


def build_runtime_api() -> Dict[str, object]:
    """Exactly the API worker.py exposes inside the child process."""
    return {
        'ctx.call(name, **params)': 'asks one capability; returns a Result',
        'Result fields': ['ok', 'status', 'error_code', 'error_name', 'data',
                          'evidence_id', 'elapsed_s', 'verified'],
        'ctx.observe()': 'same as ctx.call("observe").data; the world view: '
                         '{revision, age_s, source, objects: {name: {name, pose, position, '
                         'size, available, klass, pose_age_s}}, robot, carry_object}',
        'ctx.log(msg)': 'writes one trace line (strings only)',
        'ctx.now()': 'float seconds since the program started',
        'ctx.iters(n)': 'same as range(n); bounded counter for loops',
        'ctx.state': 'dict that survives the whole run and is reported in the result',
        'math': 'the only importable module',
        'counting': 'every ctx.call (including observe) counts against max_calls; every '
                    'loop iteration counts against max_loop_iters (default 200)',
    }


# ---------------------------------------------------------------------------
# Prompt construction
# ---------------------------------------------------------------------------
def _json_block(value: object) -> str:
    return json.dumps(value, indent=1, sort_keys=True, ensure_ascii=False)


def build_system_prompt(catalog: Optional[Mapping[str, CapabilitySpec]] = None, *,
                        extra_instructions: str = '') -> str:
    """The system prompt: the contract, the registry, the API, the deliverable."""
    schema = build_capability_schema(catalog)
    language = build_language_contract()
    safety = build_safety_contract()
    api = build_runtime_api()
    fence_open = _FENCE + 'json'
    parts = [
        'You are the program author of a robot workcell. You write ONE small '
        'Python program that a robot executes against real hardware.',
        '',
        'The program is not a chat answer and not pseudo-code: its text is parsed by '
        'an AST whitelist, then executed in an isolated interpreter, and every robot '
        'action it requests is adjudicated by an independent safety layer. Your '
        'program can only ASK for a capability; it can never decide that an action '
        'happened, and it cannot bypass the safety layer because ctx.call() is the '
        'only channel it has to the robot.',
        '',
        '## What you must return',
        'Exactly one program: raw Python source. No prose, no explanation, no markdown '
        'fence, no test code, no __main__ guard, no notes about what you would do next.',
        '',
        'The program must be a real controller, not a linear list of skill calls:',
        '1. query state and branch on it -- ctx.observe() and the Result fields '
        '(.ok, .error_name, .verified, .data);',
        '2. loop while the task is not done, with an explicit attempt bound '
        '(a counter or for attempt in range(N); never an unbounded while);',
        '3. retry a recoverable failure only after re-observing the world, and keep '
        'the diagnosis in ctx.state;',
        '4. when the bound is exhausted, raise RuntimeError(...) with the last error '
        'name, so the run is reported as FAILED instead of silently succeeding;',
        '5. combine the capabilities the task actually needs (for a pick-and-place '
        'that is usually observe -> pick -> place -> verify_at, with observe again '
        'between attempts).',
        '',
        '## Runtime API (everything that exists inside the program)',
        fence_open,
        _json_block(api),
        _FENCE,
        '',
        '## Capability registry (the only legal values of ctx.call(name, ...))',
        fence_open,
        _json_block(schema),
        _FENCE,
        '',
        '## Safety constraints (checked per call, outside your program)',
        fence_open,
        _json_block(safety),
        _FENCE,
        '',
        '## Language subset (enforced before the program runs)',
        fence_open,
        _json_block(language),
        _FENCE,
        '',
        '## Refusal rules',
        '* never invent a capability, a parameter, a module, an object id or a zone '
        'that is not in the registry or in the task context;',
        '* if the task cannot be done with these capabilities, return a program that '
        'raises RuntimeError with a clear message -- do not pretend it succeeded;',
        '* keep parameter values literal where the registry constrains them '
        '(choices, min/max): a literal is checked statically, an expression is not.',
    ]
    if extra_instructions:
        parts += ['', '## Extra instructions from the caller',
                  str(extra_instructions).strip()]
    return '\n'.join(parts)


def _world_to_dict(world: Any) -> Dict[str, object]:
    """Accept a mapping, a world snapshot/object, or None. Never crash on shape."""
    if world is None:
        return {}
    if isinstance(world, Mapping):
        return dict(world)
    for attribute in ('to_dict', 'as_dict'):
        method = getattr(world, attribute, None)
        if callable(method):
            try:
                value = method()
            except Exception:
                value = None
            if isinstance(value, Mapping):
                return dict(value)
    objects = getattr(world, 'objects', None)
    if isinstance(objects, Mapping):
        rendered: Dict[str, object] = {}
        for name, obj in objects.items():
            pose = getattr(obj, 'pose', None)
            rendered[str(name)] = {
                'pose': list(pose) if pose is not None else None,
                'available': bool(getattr(obj, 'available', True)),
            }
        return {'objects': rendered,
                'carry_object': getattr(world, 'carry_object', None),
                'revision': getattr(world, 'revision', None)}
    return {'value': jsonable(world)}


def _as_name_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, IterableABC):
        return [str(item) for item in value]
    return [str(value)]


def _object_names(world: Mapping[str, object], spec: Mapping[str, object]) -> Tuple[str, ...]:
    names = _as_name_list(spec.get('object_names')) + _as_name_list(spec.get('objects'))
    objects = world.get('objects')
    if isinstance(objects, Mapping):
        names.extend(str(name) for name in objects)
    if not names:
        try:
            from .author import DEFAULT_OBJECTS
            names.extend(DEFAULT_OBJECTS)
        except Exception:                                   # pragma: no cover - import guard
            pass
    ordered: List[str] = []
    for name in names:
        if name and name not in ordered:
            ordered.append(name)
    return tuple(ordered)


def _zone_names(world: Mapping[str, object], spec: Mapping[str, object]) -> Tuple[str, ...]:
    names = (_as_name_list(spec.get('zones')) + _as_name_list(spec.get('zone_names'))
             + _as_name_list(world.get('zones')))
    if not names:
        try:
            from .author import DEFAULT_ZONES
            names.extend(DEFAULT_ZONES)
        except Exception:                                   # pragma: no cover - import guard
            pass
    ordered: List[str] = []
    for name in names:
        if name and name not in ordered:
            ordered.append(name)
    return tuple(ordered)


def build_user_prompt(task_text: str, *, world: Mapping[str, object],
                      objects: Sequence[str], zones: Sequence[str],
                      attempts_hint: int, extra: str = '',
                      forbidden: Sequence[str] = ()) -> str:
    """The user prompt: task, world, context, and the deliverable checklist."""
    world_text = _json_block(world) if world else '{}'
    lines = [
        'Return only the program source.',
        '',
        '## TASK (the operator words)',
        '"""',
        str(task_text).strip(),
        '"""',
        '',
        '## WORLD (optional snapshot; it may be empty, stale or partial -- call '
        'ctx.observe() before depending on it)',
        _cap(world_text, MAX_WORLD_CHARS),
        '',
        '## CONTEXT GIVEN BY THE CALLER',
        '* object ids you may use: %s' % (', '.join(objects) or '(none declared)'),
        '* zone names you may use: %s' % (', '.join(zones) or '(none declared)'),
        '* attempt bound for the retry loop: %d' % int(attempts_hint),
        '* motion profile values: %s' % PROFILE_HINT,
        '* deadline_ms: 0 (server default) or an integer in [500, 60000]',
    ]
    if forbidden:
        lines.append('* capabilities you must NOT call: %s' % ', '.join(sorted(forbidden)))
    if extra:
        lines += ['* extra instruction: %s' % str(extra).strip()]
    lines += [
        '',
        '## DELIVERABLE CHECKLIST (a program that fails this is sent back to you)',
        '1. one program, raw Python source, no fences and no prose;',
        '2. an explicit attempt bound and a raise when it is exhausted;',
        '3. at least one branch on a Result (.ok / .error_name / .verified);',
        '4. a re-observe before any retry (ctx.observe() or ctx.call("observe"));',
        '5. ctx.state used to keep at least one piece of run state;',
        '6. at least two different capabilities when the task needs two steps;',
        '7. no capability, parameter, module, object id or zone outside the lists above.',
    ]
    return '\n'.join(lines)


# ---------------------------------------------------------------------------
# The capability gate: static, over the registry
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _CallInfo:
    name: str
    lineno: int
    keywords: Tuple[str, ...]
    literal: bool
    values: Mapping[str, object]


def _literal(node: ast.AST) -> Tuple[bool, object]:
    try:
        return True, ast.literal_eval(node)
    except (ValueError, SyntaxError, TypeError):
        return False, None


def _scan_capability_calls(tree: ast.Module) -> List[_CallInfo]:
    """Find every ctx.call / ctx.observe and prove the boundary is statically visible."""
    calls: List[_CallInfo] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        attribute = node.func.attr
        if attribute not in ('call', 'observe'):
            continue
        lineno = int(getattr(node, 'lineno', 0) or 0)
        receiver = node.func.value
        if not (isinstance(receiver, ast.Name) and receiver.id == 'ctx'):
            raise CapabilityReject(
                'a capability call must be written ctx.call(...) or ctx.observe() so '
                'the boundary stays statically checkable; found .%s() on %s at line %d'
                % (attribute, type(receiver).__name__, lineno),
                rule='capability-receiver', lineno=lineno)
        if attribute == 'observe':
            if node.args or node.keywords:
                raise CapabilityReject(
                    'ctx.observe() takes no arguments (line %d)' % lineno,
                    rule='capability-params', lineno=lineno)
            calls.append(_CallInfo(name='observe', lineno=lineno, keywords=(),
                                   literal=True, values={}))
            continue
        if len(node.args) != 1:
            raise CapabilityReject(
                'ctx.call() takes exactly one positional argument (the capability '
                'name); found %d at line %d' % (len(node.args), lineno),
                rule='capability-name', lineno=lineno)
        ok, name = _literal(node.args[0])
        if not ok or not isinstance(name, str) or not name:
            raise CapabilityReject(
                'the capability name at line %d must be a string literal, so the '
                'registry check can decide statically' % lineno,
                rule='capability-name', lineno=lineno)
        keyword_names: List[str] = []
        values: Dict[str, object] = {}
        literal = True
        for keyword in node.keywords:
            if keyword.arg is None:
                raise CapabilityReject(
                    'ctx.call(**kwargs) is not allowed (line %d): the registry check '
                    'needs named parameters' % lineno,
                    rule='capability-params', lineno=lineno)
            keyword_names.append(keyword.arg)
            ok, value = _literal(keyword.value)
            if ok:
                values[keyword.arg] = value
            else:
                literal = False
        calls.append(_CallInfo(name=name, lineno=lineno,
                               keywords=tuple(keyword_names),
                               literal=literal, values=values))
    calls.sort(key=lambda item: item.lineno)
    return calls


def _check_against_registry(info: _CallInfo,
                            catalog: Mapping[str, CapabilitySpec]) -> None:
    spec = catalog.get(info.name)
    if spec is None:
        raise CapabilityReject(
            'capability %r at line %d is not registered; the registry has: %s'
            % (info.name, info.lineno, ', '.join(sorted(catalog))),
            rule='unknown-capability', lineno=info.lineno)
    unknown = [name for name in info.keywords if name not in spec.params]
    if unknown:
        if spec.params:
            message = ('capability %r at line %d does not accept parameter(s) %s; '
                       'accepted: %s'
                       % (info.name, info.lineno, ', '.join(sorted(unknown)),
                          ', '.join(sorted(spec.params))))
        else:
            message = ('capability %r at line %d takes no parameters, got %s'
                       % (info.name, info.lineno, ', '.join(sorted(unknown))))
        raise CapabilityReject(message, rule='unknown-parameter', lineno=info.lineno)
    missing = [name for name in spec.required_params if name not in info.keywords]
    if missing:
        raise CapabilityReject(
            'capability %r at line %d is missing required parameter(s) %s'
            % (info.name, info.lineno, ', '.join(missing)),
            rule='missing-parameter', lineno=info.lineno)
    if info.literal and len(info.values) == len(info.keywords):
        try:
            validate_params(spec, dict(info.values))
        except ParamError as exc:
            raise CapabilityReject(
                'capability %r at line %d: %s' % (info.name, info.lineno, exc),
                rule='invalid-parameter', lineno=info.lineno,
                detail='parameter %r' % exc.param) from None


@dataclass(frozen=True)
class ProgramShape:
    """Static facts about the program's control flow, for the shape gate."""

    lines: int
    nodes: int
    loops: int
    whiles: int
    fors: int
    ifs: int
    trys: int
    functions: int
    capability_calls: int
    observations: int
    state_reads: int
    state_writes: int
    raises: int
    capabilities_used: Tuple[str, ...]

    @property
    def features(self) -> Dict[str, bool]:
        return {
            'branch': self.ifs > 0,
            'loop': self.loops > 0,
            'retry': (self.loops > 0 and self.capability_calls >= 2
                      and self.observations >= 1),
            'state': self.state_writes > 0 and self.state_reads > 0,
            'multi_capability': len(self.capabilities_used) >= 2,
            'raise_on_exhaustion': self.raises > 0,
        }

    def to_dict(self) -> Dict[str, object]:
        return {
            'lines': self.lines, 'nodes': self.nodes, 'loops': self.loops,
            'whiles': self.whiles, 'fors': self.fors, 'ifs': self.ifs,
            'trys': self.trys, 'functions': self.functions,
            'capability_calls': self.capability_calls,
            'observations': self.observations,
            'state_reads': self.state_reads, 'state_writes': self.state_writes,
            'raises': self.raises,
            'capabilities_used': list(self.capabilities_used),
            'features': self.features,
        }


class _ShapeVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.whiles = self.fors = self.ifs = self.trys = 0
        self.functions = 0
        self.state_reads = self.state_writes = 0
        self.raises = 0
        self._write_targets = set()

    def visit_While(self, node: ast.While) -> None:
        self.whiles += 1
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        self.fors += 1
        self.generic_visit(node)

    def visit_If(self, node: ast.If) -> None:
        self.ifs += 1
        self.generic_visit(node)

    def visit_Try(self, node: ast.Try) -> None:
        self.trys += 1
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.functions += 1
        self.generic_visit(node)

    def visit_Raise(self, node: ast.Raise) -> None:
        self.raises += 1
        self.generic_visit(node)

    @staticmethod
    def _is_state(node: ast.AST) -> bool:
        return (isinstance(node, ast.Subscript)
                and isinstance(node.value, ast.Attribute)
                and node.value.attr == 'state')

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            if self._is_state(target):
                self.state_writes += 1
                self._write_targets.add(id(target))
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        if self._is_state(node.target):
            self.state_writes += 1
            self._write_targets.add(id(node.target))
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        if self._is_state(node) and id(node) not in self._write_targets:
            self.state_reads += 1
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if (node.attr in ('get', 'items', 'keys', 'values')
                and isinstance(node.value, ast.Attribute)
                and node.value.attr == 'state'):
            self.state_reads += 1
        self.generic_visit(node)


def analyse_shape(tree: ast.Module, calls: Sequence[_CallInfo],
                  stats: 'sandbox.LanguageStats') -> ProgramShape:
    visitor = _ShapeVisitor()
    visitor.visit(tree)
    used = tuple(sorted({info.name for info in calls}))
    return ProgramShape(
        lines=int(stats.lines), nodes=int(stats.node_count), loops=int(stats.loops),
        whiles=visitor.whiles, fors=visitor.fors, ifs=visitor.ifs,
        trys=visitor.trys, functions=visitor.functions,
        capability_calls=len(calls),
        observations=sum(1 for info in calls if info.name == 'observe'),
        state_reads=visitor.state_reads, state_writes=visitor.state_writes,
        raises=visitor.raises, capabilities_used=used)


@dataclass(frozen=True)
class ProgramValidation:
    """What the static gates proved about a program (and what they measured)."""

    stats: Mapping[str, object]
    shape: ProgramShape
    capabilities_used: Tuple[str, ...]

    def to_dict(self) -> Dict[str, object]:
        return {'stats': dict(self.stats), 'shape': self.shape.to_dict(),
                'capabilities_used': list(self.capabilities_used),
                'features': self.shape.features}


def validate_program(source: str,
                     catalog: Optional[Mapping[str, CapabilitySpec]] = None,
                     *, require_shape: bool = False) -> ProgramValidation:
    """Run the runtime's AST gate, then the registry gate, then the shape gate.

    Raises StaticReject / CapabilityReject / NoCapabilityCall / ShapeReject, each
    carrying the rule, the line number and the reason -- exactly what the repair
    prompt needs.
    """
    spec_map = dict(catalog or CATALOG)
    try:
        tree, stats = sandbox.validate(source)
    except sandbox.ProgramRejected as exc:
        raise StaticReject(
            'the program is outside the language subset: %s' % exc.reason,
            rule=exc.rule, lineno=exc.lineno, detail=exc.snippet) from None
    calls = _scan_capability_calls(tree)                 # may raise CapabilityReject
    for info in calls:
        _check_against_registry(info, spec_map)
    if not calls:
        raise NoCapabilityCall(
            'the program never calls a capability, so it is not a robot program; '
            'it must at least ctx.observe() or ctx.call(...) something',
            rule='no-capability-call')
    shape = analyse_shape(tree, calls, stats)
    if require_shape:
        missing = [name for name, present in shape.features.items() if not present]
        if missing:
            raise ShapeReject(
                'the program is missing required shape feature(s): %s'
                % ', '.join(missing),
                rule='shape', missing=missing,
                detail=json.dumps(shape.to_dict(), sort_keys=True))
    return ProgramValidation(
        stats={'lines': stats.lines, 'nodes': stats.node_count,
               'loops': stats.loops, 'functions': stats.functions,
               'calls': stats.calls},
        shape=shape,
        capabilities_used=shape.capabilities_used)


# ---------------------------------------------------------------------------
# Provenance: everything an audit needs, nothing estimated
# ---------------------------------------------------------------------------
@dataclass
class AttemptRecord:
    """One real call attempt: request hash, answer, usage, verdict.

    Mutable on purpose: the settle step fills in the cost after the record was
    created from the response.
    """

    attempt: int
    outcome: str
    model: str = ''
    endpoint: str = ''
    prompt_sha256: str = ''
    request_bytes: int = 0
    http_status: Optional[int] = None
    response_sha256: str = ''
    response_model: str = ''
    provider_request_id: str = ''
    finish_reason: str = ''
    extraction: str = ''
    program_sha256: str = ''
    program_text: str = ''
    raw_content: str = ''
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    cost_microyuan: Optional[int] = None
    cost_cny: Optional[float] = None
    budget_call_id: str = ''
    budget_status: str = ''
    latency_ms: float = 0.0
    failure_code: str = ''
    failure_message: str = ''
    failure_rule: str = ''
    failure_lineno: int = 0
    capabilities_used: Tuple[str, ...] = ()
    shape: Mapping[str, object] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, object]:
        return {
            'attempt': int(self.attempt), 'outcome': self.outcome,
            'model': self.model, 'endpoint': self.endpoint,
            'prompt_sha256': self.prompt_sha256,
            'request_bytes': int(self.request_bytes),
            'http_status': self.http_status,
            'response_sha256': self.response_sha256,
            'response_model': self.response_model,
            'provider_request_id': self.provider_request_id,
            'finish_reason': self.finish_reason, 'extraction': self.extraction,
            'program_sha256': self.program_sha256,
            'program_bytes': len(self.program_text.encode('utf-8')),
            'program_text': self.program_text,
            'raw_content': self.raw_content,
            'prompt_tokens': self.prompt_tokens,
            'completion_tokens': self.completion_tokens,
            'total_tokens': self.total_tokens,
            'cost_microyuan': self.cost_microyuan, 'cost_cny': self.cost_cny,
            'budget_call_id': self.budget_call_id,
            'budget_status': self.budget_status,
            'latency_ms': round(float(self.latency_ms), 3),
            'failure_code': self.failure_code,
            'failure_message': self.failure_message,
            'failure_rule': self.failure_rule,
            'failure_lineno': int(self.failure_lineno),
            'capabilities_used': list(self.capabilities_used),
            'shape': dict(self.shape),
        }


@dataclass(frozen=True)
class Provenance:
    """The complete, honest record of one authoring request."""

    author: str
    ok: bool
    model: str
    endpoint: str
    api_key_file: str
    budget_file: str
    task_text: str
    task_sha256: str
    world_sha256: str
    world_chars: int
    catalog_sha256: str
    catalog_names: Tuple[str, ...]
    prompt_sha256: str
    prompt_system: str
    prompt_user: str
    source: str
    source_sha256: str
    source_bytes: int
    attempts: Tuple[AttemptRecord, ...]
    calls: int
    prompt_tokens: Optional[int]
    completion_tokens: Optional[int]
    total_tokens: Optional[int]
    tokens_complete: bool
    cost_microyuan: Optional[int]
    cost_cny: Optional[float]
    cost_complete: bool
    capabilities_used: Tuple[str, ...]
    validation: Mapping[str, object]
    response_extraction: str
    started_unix: float
    elapsed_s: float
    error: Optional[Mapping[str, object]] = None
    budget_limit_microyuan: Optional[int] = None
    budget_committed_microyuan: Optional[int] = None

    def to_dict(self, *, include_prompt: bool = True,
                include_source: bool = True) -> Dict[str, object]:
        data: Dict[str, object] = {
            'author': self.author, 'ok': bool(self.ok),
            'model': self.model, 'endpoint': self.endpoint,
            'api_key_file': self.api_key_file, 'budget_file': self.budget_file,
            'budget_limit_microyuan': self.budget_limit_microyuan,
            'budget_committed_microyuan_before': self.budget_committed_microyuan,
            'task_text': self.task_text, 'task_sha256': self.task_sha256,
            'world_sha256': self.world_sha256, 'world_chars': int(self.world_chars),
            'catalog_sha256': self.catalog_sha256,
            'catalog_names': list(self.catalog_names),
            'prompt_sha256': self.prompt_sha256,
            'source_sha256': self.source_sha256,
            'source_bytes': int(self.source_bytes),
            'attempts': [record.to_dict() for record in self.attempts],
            'calls': int(self.calls),
            'prompt_tokens': self.prompt_tokens,
            'completion_tokens': self.completion_tokens,
            'total_tokens': self.total_tokens,
            'tokens_complete': bool(self.tokens_complete),
            'cost_microyuan': self.cost_microyuan,
            'cost_cny': self.cost_cny,
            'cost_complete': bool(self.cost_complete),
            'capabilities_used': list(self.capabilities_used),
            'validation': dict(self.validation),
            'response_extraction': self.response_extraction,
            'started_unix': self.started_unix,
            'elapsed_s': round(float(self.elapsed_s), 3),
            'error': dict(self.error) if self.error else None,
        }
        if include_source:
            data['source'] = self.source
        if include_prompt:
            data['prompt'] = {'system': self.prompt_system,
                              'user': self.prompt_user}
        return data


@dataclass(frozen=True)
class AuthoredProgram:
    """A checked program plus its provenance. The program IS a str."""

    program: ProgramSource
    provenance: Provenance

    @property
    def source(self) -> str:
        return str(self.program)

    def to_dict(self, *, include_prompt: bool = True) -> Dict[str, object]:
        data = self.provenance.to_dict(include_prompt=include_prompt)
        data['author'] = AUTHOR_LLM
        data['ok'] = True
        return data


@dataclass(frozen=True)
class AuthorResult:
    """What author_result() returns: success, or an honest llm_failed record."""

    author: str
    ok: bool
    provenance: Provenance
    program: Optional[ProgramSource] = None
    error: Optional[Mapping[str, object]] = None

    @property
    def source(self) -> str:
        return str(self.program) if self.program is not None else ''

    def to_program_source(self) -> ProgramSource:
        """Hand the program to run_program(); refuse when authoring failed."""
        if self.program is None:
            raise LLMAuthorError(
                'no program was authored: author=%s (%s)'
                % (self.author, (self.error or {}).get('code', 'unknown')),
                attempts=self.provenance.attempts)
        return self.program

    def to_dict(self, *, include_prompt: bool = True) -> Dict[str, object]:
        data = self.provenance.to_dict(include_prompt=include_prompt)
        data['author'] = self.author
        data['ok'] = bool(self.ok)
        data['error'] = dict(self.error) if self.error else None
        data['source'] = self.source
        return data


# ---------------------------------------------------------------------------
# The budget ledger (the repo's authorized RMB file, reused not reimplemented)
# ---------------------------------------------------------------------------
def _budget_module_path() -> Path:
    here = Path(__file__).resolve()
    candidate = (here.parents[1] / 'flexcell_skills' / 'flexcell_skills'
                 / 'inference_budget.py')
    if candidate.is_file():
        return candidate
    raise AuthorConfigError(
        'cannot find flexcell_skills/inference_budget.py next to this package '
        '(looked at %s); put the repo package on PYTHONPATH or pass budget= '
        'explicitly' % candidate)


def _load_budget_class():
    try:                                                    # normal repo layout
        from flexcell_skills.inference_budget import InferenceBudget  # type: ignore
        return InferenceBudget
    except ImportError:
        pass
    path = _budget_module_path()
    spec = importlib.util.spec_from_file_location('flexcell_inference_budget', str(path))
    if spec is None or spec.loader is None:                 # pragma: no cover - defensive
        raise AuthorConfigError('cannot load the budget module from %s' % path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.InferenceBudget


def ledger_snapshot(path: str) -> Dict[str, Optional[int]]:
    """Read the ledger's limit and committed amount (read-only, best effort)."""
    snapshot: Dict[str, Optional[int]] = {'limit_microyuan': None,
                                          'committed_microyuan': None}
    try:
        state = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return snapshot
    if not isinstance(state, Mapping):
        return snapshot
    limit = state.get('limit_microyuan')
    if isinstance(limit, int) and not isinstance(limit, bool):
        snapshot['limit_microyuan'] = int(limit)
    calls = state.get('calls')
    if isinstance(calls, list):
        committed = 0
        for call in calls:
            if not isinstance(call, Mapping):
                continue
            settled = call.get('settled_microyuan')
            reserved = call.get('reserved_microyuan')
            if isinstance(settled, int) and not isinstance(settled, bool):
                committed += int(settled)
            elif isinstance(reserved, int) and not isinstance(reserved, bool):
                committed += int(reserved)
        snapshot['committed_microyuan'] = committed
    return snapshot


def load_inference_budget(path: Optional[str] = None):
    """Build the authorized ledger. Returns None when no ledger is configured.

    A configured-but-missing ledger is a configuration error, not a fresh start:
    silently creating a new file would let a typo spend money outside the
    authorized accounting.
    """
    path = path or os.environ.get(ENV_BUDGET_FILE, '')
    if not path:
        return None
    if not Path(path).is_file():
        raise AuthorConfigError(
            'the configured LLM budget ledger %r does not exist; refusing to start '
            'a new ledger (point %s at the authorized file)' % (path, ENV_BUDGET_FILE))
    budget_class = _load_budget_class()
    try:
        return budget_class(path)
    except Exception as exc:                                # pragma: no cover - config
        raise AuthorConfigError('cannot open the LLM budget ledger %r: %s: %s'
                                % (path, type(exc).__name__, exc)) from None


def _budget_error(exc: Exception, *, phase: str) -> LLMAuthorError:
    """Translate the ledger's own exceptions into this module's typed errors."""
    name = type(exc).__name__
    message = '%s: %s: %s' % (phase, name, exc)
    if name == 'BudgetExceeded' or 'budget exhausted' in str(exc).lower():
        return BudgetExhausted('the RMB ledger refused the reservation; no request '
                               'was sent. ' + message)
    return AuthorConfigError('the budget ledger rejected the request parameters: '
                             + message)


# ---------------------------------------------------------------------------
# Per-call limits
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _Limits:
    max_attempts: int
    temperature: float
    max_tokens: int
    timeout_s: float
    retry_sleep_s: float


# ---------------------------------------------------------------------------
# The author
# ---------------------------------------------------------------------------
class LLMProgramAuthor:
    """Ask a real model for a program, then prove the program is admissible.

    Construction is explicit and fails loudly: no endpoint, no model name or an
    unreadable credential is a configuration error, not a reason to guess. The
    HTTP transport and the budget ledger are injectable, which is how the unit
    tests exercise every failure path without touching the network.
    """

    name = 'llm_program_author'
    version = '1.0'

    def __init__(self, *, endpoint: Optional[str] = None,
                 model: Optional[str] = None,
                 api_key_file: Optional[str] = None,
                 budget_file: Optional[str] = None,
                 budget: Any = None,
                 transport: Any = None,
                 timeout_s: Optional[float] = None,
                 max_tokens: Optional[int] = None,
                 temperature: float = 0.1,
                 max_attempts: int = 3,
                 retry_sleep_s: float = 0.0,
                 thinking: Optional[str] = None,
                 include_thinking: Optional[bool] = None,
                 reasoning_effort: Optional[str] = None,
                 catalog: Optional[Mapping[str, CapabilitySpec]] = None,
                 include_prompt: bool = True,
                 require_shape: bool = False,
                 env: Optional[Mapping[str, str]] = None):
        environ = dict(os.environ if env is None else env)
        raw_endpoint = str(endpoint or environ.get(ENV_ENDPOINT, '')).strip()
        if not raw_endpoint:
            raise AuthorConfigError(
                'no LLM endpoint configured: pass endpoint= or set %s' % ENV_ENDPOINT)
        self.endpoint = _normalise_endpoint(raw_endpoint)
        self.model = str(model or environ.get(ENV_MODEL, '')).strip()
        if not self.model:
            raise AuthorConfigError(
                'no model name configured: pass model= or set %s' % ENV_MODEL)
        self.api_key_file = str(api_key_file or environ.get(ENV_API_KEY_FILE, '')).strip()
        self._api_key = _read_secret(self.api_key_file) if self.api_key_file else ''
        self.transport = transport if transport is not None else UrllibTransport()
        if budget is not None:
            self._budget = budget
        else:
            self._budget = load_inference_budget(
                budget_file or environ.get(ENV_BUDGET_FILE, '') or None)
        self.budget_file = str(getattr(self._budget, 'path', '') or
                               budget_file or environ.get(ENV_BUDGET_FILE, '') or '')
        self.budget_limit_microyuan: Optional[int] = None
        self.budget_committed_microyuan: Optional[int] = None
        if self.budget_file:
            snapshot = ledger_snapshot(self.budget_file)
            self.budget_limit_microyuan = snapshot['limit_microyuan']
            self.budget_committed_microyuan = snapshot['committed_microyuan']
        if timeout_s is None:
            timeout_s = _finite_float(environ.get(ENV_TIMEOUT_S), 60.0)
        if max_tokens is None:
            raw = str(environ.get(ENV_MAX_TOKENS) or '').strip()
            max_tokens = int(raw) if raw.isdigit() else 1600
        self.timeout_s = float(timeout_s)
        self.max_tokens = int(max_tokens)
        self.temperature = float(temperature)
        self.max_attempts = int(max_attempts)
        self.retry_sleep_s = max(0.0, float(retry_sleep_s))
        self.thinking = str(thinking if thinking is not None
                            else environ.get(ENV_THINKING, 'disabled') or 'disabled')
        if self.thinking not in ('disabled', 'enabled'):
            raise AuthorConfigError('thinking must be "disabled" or "enabled", got %r'
                                    % (self.thinking,))
        self.include_thinking = (bool(self._budget is not None)
                                 if include_thinking is None else bool(include_thinking))
        self.reasoning_effort = reasoning_effort
        self.catalog = dict(catalog or CATALOG)
        self.include_prompt = bool(include_prompt)
        self.require_shape = bool(require_shape)
        self.last_provenance: Optional[Provenance] = None
        self.last_result: Optional[AuthorResult] = None
        self._check_limits()

    # -- public API ------------------------------------------------------
    def author(self, task_text: str, world: Any = None, *,
               spec: Optional[Mapping[str, object]] = None,
               catalog: Optional[Mapping[str, CapabilitySpec]] = None) -> AuthoredProgram:
        """Author one program from natural language; raise a typed error on failure.

        Successful return means: a real HTTP 200 was settled by the ledger, the
        extracted program passed the AST gate and the registry gate, and (when
        require_shape) it has the requested control-flow features. Nothing less
        is ever reported as author='llm'.
        """
        started_unix = time.time()
        started = time.monotonic()
        spec_map = dict(spec or {})
        if not isinstance(task_text, str) or not task_text.strip():
            raise AuthorConfigError('task_text is empty: there is nothing to author')
        task_text = task_text.strip()
        active_catalog, forbidden = self._resolve_catalog(catalog, spec_map)
        limits = self._limits(spec_map)
        require_shape = self.require_shape or bool(spec_map.get('require_shape', False))
        system_prompt = build_system_prompt(
            active_catalog,
            extra_instructions=str(spec_map.get('extra_instructions', '') or ''))
        world_map = _world_to_dict(world)
        objects = _object_names(world_map, spec_map)
        zones = _zone_names(world_map, spec_map)
        base_user_prompt = build_user_prompt(
            task_text, world=world_map, objects=objects, zones=zones,
            attempts_hint=limits.max_attempts, forbidden=forbidden)
        catalog_sha = sha256_text(_json_block(build_capability_schema(active_catalog)))
        world_sha = sha256_text(_json_block(world_map))
        attempts: List[AttemptRecord] = []
        feedback = ''
        last_error: Optional[LLMAuthorError] = None
        prompt_user = base_user_prompt
        prompt_sha = sha256_text(system_prompt + '\x00' + base_user_prompt)

        try:
            for index in range(1, limits.max_attempts + 1):
                user_prompt = base_user_prompt + (('\n\n' + feedback) if feedback else '')
                prompt_user = user_prompt
                prompt_sha = sha256_text(system_prompt + '\x00' + user_prompt)
                payload = self._payload(system_prompt, user_prompt, limits)
                request_bytes = len(json.dumps(payload, ensure_ascii=False).encode('utf-8'))

                # ---- 1. the ledger decides before any money is spent
                budget_call_id = ''
                if self._budget is not None:
                    try:
                        budget_call_id = str(self._budget.reserve(self.endpoint, payload))
                    except LLMAuthorError:
                        raise
                    except Exception as exc:
                        raise _budget_error(exc, phase='reserve') from None

                # ---- 2. the one real call
                try:
                    response = self.transport.post_json(
                        self.endpoint, self._headers(), payload, limits.timeout_s)
                except LLMAuthorError as exc:
                    attempts.append(self._record(
                        index, 'transport', exc=exc, prompt_sha=prompt_sha,
                        request_bytes=request_bytes, budget_call_id=budget_call_id,
                        budget_status='RESERVED_OR_UNKNOWN'))
                    if not exc.retryable:
                        raise _exhaust(exc, attempts, exhausted=False) from None
                    last_error = exc
                    self._sleep(limits)
                    continue
                except Exception as exc:                       # pragma: no cover - adapter
                    error = TransportError(
                        'the transport raised %s: %s' % (type(exc).__name__, exc),
                        retryable=True)
                    attempts.append(self._record(
                        index, 'transport', exc=error, prompt_sha=prompt_sha,
                        request_bytes=request_bytes, budget_call_id=budget_call_id,
                        budget_status='RESERVED_OR_UNKNOWN'))
                    last_error = error
                    self._sleep(limits)
                    continue

                # ---- 3. parse the answer
                completion: Optional[Completion] = None
                try:
                    completion = parse_completion(response)
                except LLMAuthorError as exc:
                    record = self._record(
                        index, ('transport' if exc.code == ERROR_TRANSPORT
                                else 'response'),
                        exc=exc, prompt_sha=prompt_sha,
                        request_bytes=request_bytes, http_status=response.status,
                        response_text=response.body, latency_ms=response.latency_ms,
                        budget_call_id=budget_call_id,
                        budget_status='RESERVED_OR_UNKNOWN')
                    attempts.append(record)
                    if self._budget is not None and _usage_present(response):
                        self._settle(budget_call_id, _safe_completion(response), record)
                    if not exc.retryable:
                        raise _exhaust(exc, attempts, exhausted=False) from None
                    last_error = exc
                    self._sleep(limits)
                    continue

                # ---- 4. settle the ledger with the provider's own usage numbers
                cost = self._settle(budget_call_id, completion, None)

                # ---- 5. extract the program and decide
                program_text, extraction = extract_program(completion.content)
                try:
                    validation = validate_program(program_text, active_catalog,
                                                  require_shape=require_shape)
                except LLMAuthorError as exc:
                    attempts.append(self._record(
                        index, 'rejected', exc=exc, prompt_sha=prompt_sha,
                        request_bytes=request_bytes, http_status=response.status,
                        response_text=response.body, completion=completion,
                        latency_ms=response.latency_ms, extraction=extraction,
                        program_text=program_text, budget_call_id=budget_call_id,
                        budget_status='SETTLED', cost=cost))
                    last_error = exc
                    feedback = _feedback_block(exc, program_text)
                    self._sleep(limits)
                    continue

                attempts.append(self._record(
                    index, 'ok', prompt_sha=prompt_sha, request_bytes=request_bytes,
                    http_status=response.status, response_text=response.body,
                    completion=completion, latency_ms=response.latency_ms,
                    extraction=extraction, program_text=program_text,
                    budget_call_id=budget_call_id, budget_status='SETTLED',
                    cost=cost, validation=validation))
                program = ProgramSource(
                    program_text, author=AUTHOR_LLM, task_kind='llm_generated',
                    notes=['model=%s' % self.model,
                           'endpoint=%s' % self.endpoint,
                           'attempts=%d' % len(attempts),
                           'prompt_sha256=%s' % prompt_sha,
                           'source_sha256=%s' % sha256_text(program_text),
                           'capabilities=%s' % ','.join(validation.capabilities_used),
                           'extraction=%s' % extraction],
                    task_text=task_text, objects=objects, zones=zones)
                provenance = self._provenance(
                    ok=True, author=AUTHOR_LLM, task_text=task_text,
                    world_sha=world_sha, world_map=world_map, catalog_sha=catalog_sha,
                    active_catalog=active_catalog, prompt_system=system_prompt,
                    prompt_user=prompt_user, prompt_sha=prompt_sha,
                    source=program_text, attempts=attempts, validation=validation,
                    extraction=extraction, error=None, started_unix=started_unix,
                    elapsed=time.monotonic() - started)
                self.last_provenance = provenance
                return AuthoredProgram(program=program, provenance=provenance)

            error = last_error or BadResponse('no attempt produced a program')
            raise _exhaust(error, attempts, exhausted=True)
        except LLMAuthorError as exc:
            self.last_provenance = self._provenance(
                ok=False, author=AUTHOR_LLM_FAILED, task_text=task_text,
                world_sha=world_sha, world_map=world_map, catalog_sha=catalog_sha,
                active_catalog=active_catalog, prompt_system=system_prompt,
                prompt_user=prompt_user, prompt_sha=prompt_sha, source='',
                attempts=attempts, validation=None, extraction='',
                error=exc.to_dict(), started_unix=started_unix,
                elapsed=time.monotonic() - started)
            raise

    def author_result(self, task_text: str, world: Any = None, *,
                      spec: Optional[Mapping[str, object]] = None,
                      catalog: Optional[Mapping[str, CapabilitySpec]] = None
                      ) -> AuthorResult:
        """Author, but never raise for an authoring failure: report it honestly.

        Returns author='llm' with a program on success, or author='llm_failed'
        with program=None, the typed error and the same provenance. There is no
        third outcome, and no template hiding behind the second one.
        """
        try:
            authored = self.author(task_text, world, spec=spec, catalog=catalog)
            result = AuthorResult(author=AUTHOR_LLM, ok=True,
                                  provenance=authored.provenance,
                                  program=authored.program, error=None)
        except LLMAuthorError as exc:
            provenance = self.last_provenance
            if provenance is None:                              # pragma: no cover - defensive
                raise
            result = AuthorResult(author=AUTHOR_LLM_FAILED, ok=False,
                                  provenance=provenance, program=None,
                                  error=exc.to_dict())
        self.last_result = result
        return result

    # -- configuration helpers -------------------------------------------
    def _check_limits(self) -> None:
        if not 1 <= self.max_attempts <= MAX_ATTEMPTS_LIMIT:
            raise AuthorConfigError('max_attempts must be in [1, %d], got %d'
                                    % (MAX_ATTEMPTS_LIMIT, self.max_attempts))
        if not 1 <= self.max_tokens <= MAX_TOKENS_LIMIT:
            raise AuthorConfigError('max_tokens must be in [1, %d], got %d'
                                    % (MAX_TOKENS_LIMIT, self.max_tokens))
        if not self.timeout_s > 0:
            raise AuthorConfigError('timeout_s must be > 0')
        if not 0.0 <= self.temperature <= 2.0:
            raise AuthorConfigError('temperature must be in [0, 2], got %r'
                                    % self.temperature)

    def _resolve_catalog(self, catalog: Optional[Mapping[str, CapabilitySpec]],
                         spec: Mapping[str, object]
                         ) -> Tuple[Dict[str, CapabilitySpec], Tuple[str, ...]]:
        base = dict(catalog or self.catalog)
        wanted = spec.get('capabilities')
        if wanted is not None:
            if isinstance(wanted, str) or not isinstance(wanted, IterableABC):
                raise AuthorConfigError("spec['capabilities'] must be a list of names")
            subset: Dict[str, CapabilitySpec] = {}
            for name in wanted:
                name = str(name)
                if name not in base:
                    raise AuthorConfigError(
                        "spec['capabilities'] names %r, which is not in the registry (%s)"
                        % (name, ', '.join(sorted(base))))
                subset[name] = base[name]
            base = subset
        forbidden_raw = (spec.get('forbid_capabilities')
                         or spec.get('forbidden_capabilities') or ())
        forbidden: List[str] = []
        for name in _as_name_list(forbidden_raw):
            if name not in base:
                raise AuthorConfigError(
                    "spec['forbid_capabilities'] names %r, which is not in the "
                    'registry' % (name,))
            forbidden.append(name)
        for name in forbidden:
            base.pop(name, None)
        if not base:
            raise AuthorConfigError('the capability set for this request is empty')
        return base, tuple(sorted(forbidden))

    def _limits(self, spec: Mapping[str, object]) -> _Limits:
        try:
            attempts = int(spec.get('max_attempts', self.max_attempts))
        except (TypeError, ValueError):
            attempts = self.max_attempts
        try:
            max_tokens = int(spec.get('max_tokens', self.max_tokens))
        except (TypeError, ValueError):
            max_tokens = self.max_tokens
        timeout = _finite_float(spec.get('timeout_s'), self.timeout_s)
        temperature = _finite_float(spec.get('temperature'), self.temperature)
        sleep_s = _finite_float(spec.get('retry_sleep_s'), self.retry_sleep_s)
        return _Limits(
            max_attempts=max(1, min(MAX_ATTEMPTS_LIMIT, attempts)),
            temperature=temperature,
            max_tokens=max(1, min(MAX_TOKENS_LIMIT, max_tokens)),
            timeout_s=timeout if timeout > 0 else self.timeout_s,
            retry_sleep_s=max(0.0, sleep_s))

    def _headers(self) -> Dict[str, str]:
        headers = {'Content-Type': 'application/json',
                   'Accept': 'application/json',
                   'User-Agent': 'flexcell-llm-author/1.0'}
        if self._api_key:
            headers['Authorization'] = 'Bearer ' + self._api_key
        return headers

    def _payload(self, system_prompt: str, user_prompt: str,
                 limits: _Limits) -> Dict[str, object]:
        payload: Dict[str, object] = {
            'model': self.model,
            'messages': [{'role': 'system', 'content': system_prompt},
                         {'role': 'user', 'content': user_prompt}],
            'temperature': float(limits.temperature),
            'max_tokens': int(limits.max_tokens),
        }
        if self.include_thinking:
            payload['thinking'] = {'type': self.thinking}
        if self.reasoning_effort:
            payload['reasoning_effort'] = self.reasoning_effort
        return payload

    def _sleep(self, limits: _Limits) -> None:
        if limits.retry_sleep_s > 0:
            time.sleep(limits.retry_sleep_s)

    # -- ledger settle ----------------------------------------------------
    def _settle(self, budget_call_id: str, completion: Optional[Completion],
                record: Optional[AttemptRecord]) -> Optional[Dict[str, object]]:
        """Settle the reservation with the provider's usage; never invent cost."""
        if completion is None:
            return None
        if self._budget is None or not budget_call_id:
            if record is not None:
                record.budget_status = 'NO_BUDGET'
            return None
        try:
            settlement = self._budget.settle(budget_call_id, dict(completion.document))
        except Exception as exc:
            raise BudgetSettleRejected(
                'the provider usage could not be settled against the reservation',
                detail='%s: %s' % (type(exc).__name__, exc)) from None
        cost = dict(settlement) if isinstance(settlement, Mapping) else {}
        if record is not None:
            record.budget_status = str(cost.get('status', 'SETTLED'))
            record.cost_cny = _cost_cny(cost)
            record.cost_microyuan = _cost_microyuan(cost)
        return cost or None

    # -- record builders --------------------------------------------------
    def _record(self, index: int, outcome: str, *, exc: Optional[LLMAuthorError] = None,
                prompt_sha: str = '', request_bytes: int = 0,
                http_status: Optional[int] = None, response_text: str = '',
                completion: Optional[Completion] = None, latency_ms: float = 0.0,
                extraction: str = '', program_text: str = '',
                budget_call_id: str = '', budget_status: str = '',
                cost: Optional[Mapping[str, object]] = None,
                validation: Optional[ProgramValidation] = None) -> AttemptRecord:
        record = AttemptRecord(
            attempt=index, outcome=outcome, model=self.model, endpoint=self.endpoint,
            prompt_sha256=prompt_sha, request_bytes=int(request_bytes),
            http_status=http_status,
            response_sha256=sha256_text(response_text) if response_text else '',
            response_model=completion.response_model if completion else '',
            provider_request_id=completion.provider_request_id if completion else '',
            finish_reason=completion.finish_reason if completion else '',
            extraction=extraction,
            program_sha256=sha256_text(program_text) if program_text else '',
            program_text=_cap(program_text, MAX_PROGRAM_CHARS),
            raw_content=_cap(completion.content, MAX_PROGRAM_CHARS) if completion else '',
            prompt_tokens=completion.prompt_tokens if completion else None,
            completion_tokens=completion.completion_tokens if completion else None,
            total_tokens=completion.total_tokens if completion else None,
            budget_call_id=budget_call_id, budget_status=budget_status,
            latency_ms=float(latency_ms),
            capabilities_used=(validation.capabilities_used if validation else ()),
            shape=(validation.shape.to_dict() if validation else {}),
        )
        if cost:
            record.cost_cny = _cost_cny(cost)
            record.cost_microyuan = _cost_microyuan(cost)
            record.budget_status = str(cost.get('status', record.budget_status))
        if exc is not None:
            record.failure_code = exc.code
            record.failure_message = exc.message
            record.failure_rule = exc.rule
            record.failure_lineno = exc.lineno
        return record

    def _provenance(self, *, ok: bool, author: str, task_text: str, world_sha: str,
                    world_map: Mapping[str, object], catalog_sha: str,
                    active_catalog: Mapping[str, CapabilitySpec],
                    prompt_system: str, prompt_user: str, prompt_sha: str,
                    source: str, attempts: Sequence[AttemptRecord],
                    validation: Optional[ProgramValidation], extraction: str,
                    error: Optional[Mapping[str, object]], started_unix: float,
                    elapsed: float) -> Provenance:
        prompt_tokens = [r.prompt_tokens for r in attempts
                         if r.prompt_tokens is not None]
        completion_tokens = [r.completion_tokens for r in attempts
                             if r.completion_tokens is not None]
        total_tokens = [r.total_tokens for r in attempts if r.total_tokens is not None]
        costs = [r.cost_microyuan for r in attempts if r.cost_microyuan is not None]
        tried = len(attempts)
        return Provenance(
            author=author, ok=bool(ok), model=self.model, endpoint=self.endpoint,
            api_key_file=self.api_key_file, budget_file=self.budget_file,
            task_text=task_text, task_sha256=sha256_text(task_text),
            world_sha256=world_sha,
            world_chars=len(json.dumps(world_map, ensure_ascii=False)),
            catalog_sha256=catalog_sha,
            catalog_names=tuple(sorted(active_catalog)),
            prompt_sha256=prompt_sha,
            prompt_system=_cap(prompt_system, MAX_PROMPT_CHARS),
            prompt_user=_cap(prompt_user, MAX_PROMPT_CHARS),
            source=source, source_sha256=sha256_text(source) if source else '',
            source_bytes=len(source.encode('utf-8')),
            attempts=tuple(attempts), calls=tried,
            prompt_tokens=sum(prompt_tokens) if prompt_tokens else None,
            completion_tokens=sum(completion_tokens) if completion_tokens else None,
            total_tokens=sum(total_tokens) if total_tokens else None,
            tokens_complete=bool(attempts) and len(prompt_tokens) == tried
                            and len(completion_tokens) == tried,
            cost_microyuan=sum(costs) if costs else None,
            cost_cny=(round(sum(costs) / 1_000_000.0, 8) if costs else None),
            cost_complete=bool(self._budget is not None) and len(costs) == tried,
            capabilities_used=(validation.capabilities_used if validation else ()),
            validation=(validation.to_dict() if validation else {}),
            response_extraction=extraction,
            started_unix=float(started_unix), elapsed_s=float(elapsed), error=error,
            budget_limit_microyuan=self.budget_limit_microyuan,
            budget_committed_microyuan=self.budget_committed_microyuan)


# ---------------------------------------------------------------------------
# Free functions used by the class and by callers
# ---------------------------------------------------------------------------
def _normalise_endpoint(raw: str) -> str:
    endpoint = raw.strip()
    if endpoint.endswith('/chat/completions'):
        return endpoint
    endpoint = endpoint.rstrip('/')
    if endpoint.endswith('/v1'):
        return endpoint + '/chat/completions'
    return endpoint + '/v1/chat/completions'


def _read_secret(path: str) -> str:
    try:
        text = Path(path).read_text(encoding='utf-8').strip()
    except OSError as exc:
        raise AuthorConfigError('cannot read the LLM credential file %r: %s'
                                % (path, exc)) from None
    if not text:
        raise AuthorConfigError('the LLM credential file %r is empty' % path)
    return text


def _usage_present(response: HTTPResponse) -> bool:
    try:
        document = json.loads(response.body)
    except (TypeError, ValueError):
        return False
    return isinstance(document, Mapping) and isinstance(document.get('usage'), Mapping)


def _safe_completion(response: HTTPResponse) -> Optional[Completion]:
    """Best-effort completion for settling an answer we otherwise rejected."""
    try:
        document = json.loads(response.body)
    except (TypeError, ValueError):
        return None
    if not isinstance(document, Mapping):
        return None
    usage = document.get('usage') if isinstance(document.get('usage'), Mapping) else {}
    return Completion(document=document, content='', usage=dict(usage),
                      response_model=str(document.get('model') or ''),
                      provider_request_id=str(document.get('id') or ''))


def _cost_cny(cost: Mapping[str, object]) -> Optional[float]:
    value = cost.get('upper_bound_cny') if isinstance(cost, Mapping) else None
    return float(value) if isinstance(value, (int, float)) else None


def _cost_microyuan(cost: Mapping[str, object]) -> Optional[int]:
    value = _cost_cny(cost)
    return int(round(value * 1_000_000)) if value is not None else None


def _feedback_block(error: LLMAuthorError, program_text: str) -> str:
    """The repair prompt: exactly what the gate said, plus the rejected program."""
    lines = ['## YOUR PREVIOUS ATTEMPT WAS REJECTED BY THE STATIC GATE',
             'Nothing from it was executed. Fix it and return the whole corrected program.',
             '',
             '* rejection code: %s' % error.code,
             '* rule: %s' % (error.rule or '(not applicable)'),
             '* line: %d' % int(error.lineno or 0),
             '* reason: %s' % error.message]
    if error.missing:
        lines.append('* missing program features: %s' % ', '.join(error.missing))
    if error.detail:
        lines.append('* detail: %s' % _cap(error.detail, 600))
    if program_text:
        lines += ['', 'Your rejected program was:', _FENCE + 'python',
                  _cap(program_text.strip(), 4000), _FENCE]
    lines += ['', 'Return the corrected program source only.']
    return '\n'.join(lines)


def _exhaust(error: LLMAuthorError, attempts: Sequence[AttemptRecord],
             *, exhausted: bool) -> LLMAuthorError:
    """Re-raise the last typed failure with the whole attempt history attached."""
    prefix = ('after %d attempt(s): ' % len(attempts)) if exhausted else (
        'stopped after %d attempt(s): ' % len(attempts))
    return type(error)(
        prefix + error.message,
        detail=error.detail, rule=error.rule, lineno=error.lineno,
        attempts=tuple(attempts), http_status=error.http_status,
        exhausted=exhausted, missing=error.missing,
        retryable=error.retryable)


def author_program(task_text: str, world: Any = None, *,
                   spec: Optional[Mapping[str, object]] = None,
                   author: Optional[LLMProgramAuthor] = None,
                   catalog: Optional[Mapping[str, CapabilitySpec]] = None
                   ) -> AuthorResult:
    """One-shot helper: build the author from the environment and author once.

    Returns AuthorResult -- never raises for an authoring failure, so a driver
    can record author='llm_failed' without a try/except of its own.
    """
    instance = author if author is not None else LLMProgramAuthor()
    return instance.author_result(task_text, world, spec=spec, catalog=catalog)
