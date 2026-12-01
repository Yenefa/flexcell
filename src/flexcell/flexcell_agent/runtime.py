"""Program Runtime (L4): validate, isolate, execute, budget, collect evidence.

Contract section 3.3. run_program() starts a child process as
"python3 -I -S worker.py" with a minimal environment: no PYTHONPATH, no ROS
setup, no user site, no cwd on sys.path. The child's program has no file or
socket handle and cannot import anything but math (its __import__ is replaced);
capability calls travel back over a JSON-lines pipe. The parent validates the
AST first, owns the capability registry check through the Broker, enforces
wall-time/call/output budgets, and kills the child on a limit.

This is an ability boundary, NOT an adversarial security boundary: it keeps a
mistaken or maliciously written LLM program away from ROS, files and the
network, but it is not a hardened sandbox against a determined attacker.
Real adversarial isolation requires gVisor/wasm/a container (or a VM).

Limits are enforced twice on purpose: statically in sandbox.py (before any
process starts) and dynamically in worker.py plus this parent loop. A timeout
or over-budget run always keeps the trace collected so far.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Tuple

from .capabilities import CapabilityCall, CapabilityResult, is_motion, jsonable
from .records import (
    ABORTED, COMPLETED, FAILED, REJECTED, TIMEOUT, CallRecord, Failure,
    ProgramResult, TraceEvent,
)
from .sandbox import ProgramRejected, prepare

WORKER_FILENAME = 'worker.py'

# High-frequency events (loops/logs) are capped; terminal events must always
# be recorded so an over-budget run still says WHY it stopped.
TERMINAL_TRACE = frozenset({
    'start', 'reject', 'timeout', 'abort', 'limit', 'exception', 'done',
})


@dataclass(frozen=True)
class RunLimits:
    """Resource budgets from contract section 3.3."""

    wall_s: float = 120.0
    max_calls: int = 40
    max_motion_calls: int = 12
    max_loop_iters: int = 200
    max_output_bytes: int = 64 * 1024
    max_trace_events: int = 2000

    def __post_init__(self) -> None:
        if self.wall_s <= 0:
            raise ValueError('wall_s must be > 0')
        for name in ('max_calls', 'max_motion_calls', 'max_loop_iters',
                     'max_output_bytes', 'max_trace_events'):
            if int(getattr(self, name)) <= 0:
                raise ValueError('%s must be > 0' % name)

    def to_dict(self) -> Dict[str, object]:
        return {
            'wall_s': float(self.wall_s), 'max_calls': int(self.max_calls),
            'max_motion_calls': int(self.max_motion_calls),
            'max_loop_iters': int(self.max_loop_iters),
            'max_output_bytes': int(self.max_output_bytes),
            'max_trace_events': int(self.max_trace_events),
        }


def _as_limits(limits: Any) -> RunLimits:
    if limits is None:
        return RunLimits()
    if isinstance(limits, RunLimits):
        return limits
    if isinstance(limits, Mapping):
        return RunLimits(**{k: v for k, v in limits.items()
                            if k in RunLimits.__dataclass_fields__})
    raise TypeError('limits must be a RunLimits or a mapping, got %s' % type(limits).__name__)


def _stage_for(code: str) -> str:
    """Map a typed error code to the Failure stage vocabulary in contract 3.3."""
    if code in ('ERR_AST_REJECTED', 'ERR_SYNTAX', 'ERR_PROGRAM_EXCEPTION'):
        return 'planning'
    if code in ('ERR_CALL_LIMIT', 'ERR_MOTION_LIMIT', 'ERR_LOOP_LIMIT',
                'ERR_OUTPUT_LIMIT', 'ERR_SAFETY_REJECTED'):
        return 'safety'
    if code == 'ERR_POSTCONDITION_FAILED':
        return 'verification'
    if code == 'ERR_WALL_TIMEOUT':
        return 'execution'
    if code.startswith('ERR_COMM'):
        return 'communication'
    return 'execution'


def _minimal_env() -> Dict[str, str]:
    """No ROS setup, no PYTHONPATH, no inherited credentials: only the basics."""
    return {
        'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
        'HOME': tempfile.gettempdir(), 'TMPDIR': tempfile.gettempdir(),
    }


def run_program(source: str, broker: Any, limits: Any = None, *,
                program_id: Optional[str] = None,
                python_executable: Optional[str] = None) -> ProgramResult:
    """Run one authored program against a broker and return its evidence.

    limits may be a RunLimits or a mapping; it can be given positionally
    (driver convention) or by keyword (contract 3.3).
    """
    budget = _as_limits(limits)
    started = time.monotonic()
    program_id = program_id or ('prog-%s' % uuid.uuid4().hex[:12])
    trace: List[TraceEvent] = []
    seq = 0

    def add_trace(kind: str, detail: Mapping[str, object] = None) -> None:
        nonlocal seq
        if len(trace) >= budget.max_trace_events and kind not in TERMINAL_TRACE:
            return
        seq += 1
        trace.append(TraceEvent(seq=seq, t=time.monotonic() - started,
                                kind=kind, detail=detail or {}))

    def calls_snapshot() -> Tuple[CallRecord, ...]:
        return tuple(getattr(broker, 'records', ()))

    def finish(outcome: str, *, state=None, failure: Optional[Failure] = None,
               stderr: str = '') -> ProgramResult:
        return ProgramResult(
            outcome=outcome, state=jsonable(state or {}),
            calls=calls_snapshot(), trace=tuple(trace), failure=failure,
            program_id=program_id, elapsed_s=time.monotonic() - started,
            limits=budget.to_dict(),
        )

    # ---- 1. Static gate: nothing is executed if the AST is outside the subset.
    try:
        prepared = prepare(source)
    except ProgramRejected as exc:
        add_trace('reject', {'rule': exc.rule, 'line': exc.lineno,
                             'reason': exc.reason, 'snippet': exc.snippet})
        return finish(REJECTED, failure=exc.to_failure())
    add_trace('start', {'lines': prepared.stats.lines, 'guards': prepared.guards,
                        'program_id': program_id})

    reset = getattr(broker, 'reset', None)
    if callable(reset):
        reset(program_id)
    if hasattr(broker, 'call_timeout_s'):
        broker.call_timeout_s = min(float(broker.call_timeout_s), budget.wall_s)

    # ---- 2. Child process with an isolated interpreter and empty environment.
    worker = os.path.join(os.path.dirname(os.path.abspath(__file__)), WORKER_FILENAME)
    python = python_executable or sys.executable or 'python3'
    command = [python, '-I', '-S', worker]
    try:
        process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, cwd=tempfile.gettempdir(),
            env=_minimal_env(), bufsize=0,
        )
    except OSError as exc:
        return finish(ABORTED, failure=Failure(
            stage='execution', code='ERR_WORKER_START',
            detail='could not start %s: %s' % (' '.join(command), exc)))

    inbox: 'queue.Queue[Any]' = queue.Queue()
    stderr_chunks: List[str] = []
    stdout_stream = process.stdout
    stderr_stream = process.stderr
    stdin_stream = process.stdin

    def read_stdout():
        try:
            for raw in stdout_stream:
                try:
                    inbox.put(json.loads(raw.decode('utf-8')))
                except (ValueError, UnicodeDecodeError):
                    inbox.put({'type': 'protocol_error', 'raw': repr(raw[:200])})
        finally:
            inbox.put(None)

    def read_stderr():
        try:
            for raw in stderr_stream:
                stderr_chunks.append(raw.decode('utf-8', errors='replace')[:2000])
        finally:
            pass

    threading.Thread(target=read_stdout, daemon=True).start()
    threading.Thread(target=read_stderr, daemon=True).start()

    def kill_child() -> None:
        if process.poll() is None:
            try:
                process.kill()
            except OSError:
                pass
        try:
            process.wait(timeout=1.0)
        except Exception:
            pass

    def reply(message: Mapping[str, object]) -> None:
        line = (json.dumps(message, ensure_ascii=False, allow_nan=False) + '\n').encode('utf-8')
        try:
            stdin_stream.write(line)
            stdin_stream.flush()
        except (BrokenPipeError, OSError):
            pass

    deadline = started + budget.wall_s
    n_calls = 0
    n_motion = 0
    out_bytes = 0
    state: Dict[str, object] = {}
    end_msg: Optional[Mapping[str, object]] = None
    limit_code = ''
    limit_message = ''
    error_obj: Optional[Mapping[str, object]] = None
    protocol_error = ''

    try:
        reply({'type': 'run', 'source': prepared.text,
               'program_id': program_id, 'limits': budget.to_dict()})
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                add_trace('timeout', {'wall_s': budget.wall_s})
                return finish(TIMEOUT, state=state, failure=Failure(
                    stage='execution', code='ERR_WALL_TIMEOUT',
                    detail='program exceeded wall_s=%s' % budget.wall_s))
            try:
                message = inbox.get(timeout=remaining)
            except queue.Empty:
                add_trace('timeout', {'wall_s': budget.wall_s})
                return finish(TIMEOUT, state=state, failure=Failure(
                    stage='execution', code='ERR_WALL_TIMEOUT',
                    detail='program exceeded wall_s=%s' % budget.wall_s))
            if message is None:
                break
            if not isinstance(message, dict):
                continue

            kind = message.get('type')
            if kind == 'protocol_error':
                protocol_error = str(message.get('raw', ''))
                break

            if kind == 'call':
                name = str(message.get('name', ''))
                params = message.get('params') or {}
                n_calls += 1
                add_trace('call', {'id': message.get('id'), 'name': name,
                                   'n_calls': n_calls})
                if n_calls > budget.max_calls:
                    limit_code = 'ERR_CALL_LIMIT'
                    limit_message = ('call %d exceeds max_calls=%d'
                                     % (n_calls, budget.max_calls))
                    break
                if is_motion(name):
                    n_motion += 1
                    if n_motion > budget.max_motion_calls:
                        limit_code = 'ERR_MOTION_LIMIT'
                        limit_message = ('motion call %d exceeds max_motion_calls=%d'
                                         % (n_motion, budget.max_motion_calls))
                        break
                request_id = '%s:%04d' % (program_id, n_calls)
                try:
                    result: CapabilityResult = broker.call(CapabilityCall(
                        name=name, params=params, request_id=request_id))
                    payload = result.to_dict()
                except Exception as exc:
                    payload = CapabilityResult(
                        ok=False, status='ERROR', error_code=1005,
                        error_name='ERR_BROKER_EXCEPTION',
                        data={'detail': '%s: %s' % (type(exc).__name__, exc)},
                    ).to_dict()
                reply({'type': 'result', 'id': message.get('id'), 'result': payload})
                add_trace('call_result', {'id': message.get('id'), 'name': name,
                                          'status': payload.get('status'),
                                          'error_name': payload.get('error_name')})
            elif kind == 'log':
                text = str(message.get('msg', ''))
                out_bytes += len(text.encode('utf-8')) + 64
                add_trace('log', {'msg': text[:500]})
                if out_bytes > budget.max_output_bytes:
                    limit_code = 'ERR_OUTPUT_LIMIT'
                    limit_message = ('log output exceeds max_output_bytes=%d'
                                     % budget.max_output_bytes)
                    break
            elif kind == 'trace':
                add_trace(str(message.get('kind', 'trace')), {
                    'line': message.get('line', 0),
                    'detail': str(message.get('detail', ''))[:200],
                })
            elif kind == 'limit':
                limit_code = str(message.get('code') or 'ERR_LIMIT')
                limit_message = str(message.get('message') or 'program limit hit')
                add_trace('limit', {'code': limit_code, 'message': limit_message})
                break
            elif kind == 'error':
                error_obj = dict(message.get('error') or {})
                add_trace('exception', {'type': error_obj.get('type'),
                                        'line': error_obj.get('line'),
                                        'message': str(error_obj.get('message'))[:500]})
                break
            elif kind == 'done':
                end_msg = message
                add_trace('done', {'elapsed_s': message.get('elapsed_s', 0.0),
                                   'trace_truncated': message.get('trace_truncated', False)})
                state = dict(message.get('state') or {})
                break
            else:
                add_trace('unknown_message', {'type': str(kind)})

        # ---- 3. Collect the child, then decide the program-level outcome.
        try:
            process.wait(timeout=1.0)
        except Exception:
            kill_child()
        stderr_text = ''.join(stderr_chunks)[-1000:]

        if limit_code:
            add_trace('abort', {'code': limit_code})
            return finish(ABORTED, state=state, failure=Failure(
                stage=_stage_for(limit_code), code=limit_code,
                detail=limit_message + (('; stderr: ' + stderr_text) if stderr_text else '')))
        if protocol_error:
            return finish(ABORTED, state=state, failure=Failure(
                stage='communication', code='ERR_PROTOCOL',
                detail='worker emitted a non-JSON line: %s' % protocol_error))
        if error_obj is not None:
            detail = '%s at line %s: %s' % (error_obj.get('type', 'Exception'),
                                            error_obj.get('line', '?'),
                                            error_obj.get('message', ''))
            return finish(FAILED, state=state, failure=Failure(
                stage='planning', code='ERR_PROGRAM_EXCEPTION',
                detail=detail + (('; stderr: ' + stderr_text) if stderr_text else '')))
        if end_msg is None:
            return finish(ABORTED, state=state, failure=Failure(
                stage='execution', code='ERR_WORKER_EXIT',
                detail='worker exited with code %s without a result%s'
                       % (process.returncode, (': ' + stderr_text) if stderr_text else '')))

        records = calls_snapshot()
        postcondition_calls = [c for c in records if c.postconditions]
        last_call = records[-1] if records else None
        if postcondition_calls and not postcondition_calls[-1].verified:
            if last_call is not None and last_call.status == 'REJECTED':
                return finish(REJECTED, state=state, failure=Failure(
                    stage='safety', code='ERR_SAFETY_REJECTED',
                    detail='last capability call was rejected: %s %s'
                           % (last_call.error_name, last_call.verdict_detail)))
            return finish(FAILED, state=state, failure=Failure(
                stage='verification', code='ERR_POSTCONDITION_FAILED',
                detail='last postcondition call %s did not verify (%s, evidence %s)'
                       % (postcondition_calls[-1].name,
                          postcondition_calls[-1].error_name,
                          postcondition_calls[-1].evidence_id)))
        if last_call is not None and last_call.status == 'REJECTED':
            return finish(REJECTED, state=state, failure=Failure(
                stage='safety', code='ERR_SAFETY_REJECTED',
                detail='last capability call was rejected: %s' % last_call.error_name))
        return finish(COMPLETED, state=state)
    finally:
        # The child never outlives run_program(), including on a broker exception.
        kill_child()
