"""The child half of the sandbox: one program, one pipe, no ambient world.

Executed as: python3 -I -S worker.py
(-I ignores PYTHONPATH/user site/the script directory; -S skips site.py.) The
parent gives it a minimal environment and never sources ROS. The only way this
process can affect anything outside itself is by writing one JSON object per
line to stdout; a capability call is a request on that pipe, answered by the
parent. There is no file handle, no socket, no ROS node and no rclpy:
__import__ is replaced with a function that returns only math, and the
program builtins are a small explicit dict.

The AST gate lives in the parent (sandbox.py) and gives the author line-numbered
errors. This module is the second, dynamic layer: even a program that somehow
reached exec() would still be unable to open a file or import os.
"""

from __future__ import annotations

import builtins as _real_builtins
import json as _json
import math as _math
import sys as _sys
import time as _time

MAX_STATE_ENTRIES = 200
MAX_STATE_DEPTH = 4
MAX_STATE_STRING = 4096


class ProgramLimit(BaseException):
    """A budget was exhausted; deliberately not catchable as Exception."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


class _Budget:
    def __init__(self, limits):
        self.max_loop_iters = int(limits.get("max_loop_iters", 200))
        self.max_output_bytes = int(limits.get("max_output_bytes", 64 * 1024))
        self.max_trace_events = int(limits.get("max_trace_events", 2000))
        self.output_bytes = 0
        self.loop_iters = 0
        self.trace_events = 0
        self.trace_truncated = False


def _send(message):
    line = _json.dumps(message, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    _sys.stdout.write(line + "\n")
    _sys.stdout.flush()
    return len(line.encode("utf-8")) + 1


def _recv():
    line = _sys.stdin.readline()
    if not line:
        raise RuntimeError("the parent closed the capability pipe")
    return _json.loads(line)


class Result:
    """What a program receives from ctx.call(): attributes, no methods."""

    __slots__ = ("ok", "status", "error_code", "error_name", "data",
                 "evidence_id", "elapsed_s", "verified")

    def __init__(self, payload):
        payload = payload if isinstance(payload, dict) else {}
        data = payload.get("data") or {}
        if not isinstance(data, dict):
            data = {"value": data}
        self.ok = bool(payload.get("ok", False))
        self.status = str(payload.get("status", "FAILED"))
        self.error_code = int(payload.get("error_code", 0) or 0)
        self.error_name = str(payload.get("error_name", "ERR_NONE"))
        self.data = data
        self.evidence_id = str(payload.get("evidence_id", ""))
        self.elapsed_s = float(payload.get("elapsed_s", 0.0) or 0.0)
        self.verified = bool(data.get("verified", False))

    def __repr__(self):
        return "Result(ok=%r, status=%r, error_name=%r, verified=%r)" % (
            self.ok, self.status, self.error_name, self.verified)


class Context:
    """The program only view of the outside world (contract section 3.3)."""

    __slots__ = ("_budget", "_t0", "_call_id", "state", "_emit")

    def __init__(self, budget, t0, emit):
        self._budget = budget
        self._t0 = t0
        self._call_id = 0
        self.state = {}
        self._emit = emit

    def call(self, name, **params):
        if not isinstance(name, str) or not name:
            raise ValueError("ctx.call() needs a non-empty capability name")
        try:
            _json.dumps(params, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError("capability parameters must be JSON scalars, lists or dicts: %s"
                             % exc) from None
        self._call_id += 1
        ident = self._call_id
        self._emit({"type": "call", "id": ident, "name": name, "params": params})
        while True:
            reply = _recv()
            if reply.get("type") == "result" and reply.get("id") == ident:
                return Result(reply.get("result"))
            if reply.get("type") == "abort":
                raise ProgramLimit(str(reply.get("code", "ERR_ABORTED")),
                                   str(reply.get("message", "parent aborted the call")))
            if reply.get("type") == "error":
                raise RuntimeError("capability RPC failed: %s" % reply.get("message", "?"))

    def observe(self):
        """WorldView = ctx.call("observe").data (contract 3.3)."""
        return self.call("observe").data

    def log(self, msg):
        self._emit({"type": "log", "msg": str(msg)})

    def now(self):
        """Program-side monotonic seconds since the program started."""
        return _time.monotonic() - self._t0

    def iters(self, n):
        """A bounded counter range for iters-style while loops."""
        count = int(n)
        if count < 0:
            raise ValueError("ctx.iters(n) needs n >= 0")
        # No silent truncation: the injected __guard__ raises ERR_LOOP_LIMIT
        # on the iteration that exceeds the budget.
        return range(count)

    def __repr__(self):
        return "<ctx: call, observe, log, now, iters, state>"


def _guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
    """__import__ replacement: nothing but math, ever."""
    if level == 0 and name == "math":
        return _math
    raise ImportError("import %r is blocked by the program sandbox (only math)" % name)


def _safe_builtins(emit):
    names = (
        "len min max abs round sum sorted enumerate zip str int float bool "
        "list dict tuple set range any all isinstance repr pow divmod reversed "
        "TypeError ValueError RuntimeError TimeoutError KeyError IndexError "
        "StopIteration Exception"
    ).split()
    safe = {name: getattr(_real_builtins, name) for name in names}
    safe["__import__"] = _guarded_import
    safe["print"] = lambda *args, **kwargs: emit(
        {"type": "log", "msg": str(kwargs.get("sep", " ")).join(str(a) for a in args)})
    return safe


def _jsonable_state(value, depth=0, seen=None):
    if depth > MAX_STATE_DEPTH:
        return "<depth-limit>"
    if value is None or isinstance(value, (bool, int, float, str)):
        if isinstance(value, str) and len(value) > MAX_STATE_STRING:
            return value[:MAX_STATE_STRING] + "..."
        if isinstance(value, float) and not _math.isfinite(value):
            return repr(value)
        return value
    if seen is None:
        seen = set()
    if id(value) in seen:
        return "<cycle>"
    seen.add(id(value))
    try:
        if isinstance(value, dict):
            out = {}
            for key, item in list(value.items())[:MAX_STATE_ENTRIES]:
                out[str(key)[:200]] = _jsonable_state(item, depth + 1, seen)
            return out
        if isinstance(value, (list, tuple, set, frozenset)):
            return [_jsonable_state(item, depth + 1, seen)
                    for item in list(value)[:MAX_STATE_ENTRIES]]
        return repr(value)
    finally:
        seen.discard(id(value))


def _collect_state(namespace, ctx):
    state = {}
    for key, value in ctx.state.items():
        state[str(key)] = _jsonable_state(value)
    skip = {"ctx", "math", "__guard__", "__trace__", "__builtins__"}
    for key, value in namespace.items():
        if key in skip or key.startswith("__") or key in state or callable(value):
            continue
        state[str(key)] = _jsonable_state(value)
        if len(state) >= MAX_STATE_ENTRIES:
            break
    return state


def _traceback_line(exc):
    tb = getattr(exc, "__traceback__", None)
    while tb is not None and tb.tb_next is not None:
        tb = tb.tb_next
    return int(tb.tb_lineno) if tb is not None else int(getattr(exc, "lineno", 0) or 0)


def main():
    header = _recv()
    if header.get("type") != "run":
        _send({"type": "error", "error": {"type": "ProtocolError",
                                         "message": "expected a run message", "line": 0}})
        return 2
    limits = header.get("limits") or {}
    budget = _Budget(limits)
    source = str(header.get("source", ""))
    t0 = _time.monotonic()

    def emit(message):
        budget.output_bytes += _send(message)
        if budget.output_bytes > budget.max_output_bytes:
            raise ProgramLimit("ERR_OUTPUT_LIMIT",
                               "program output is %d bytes, limit is %d"
                               % (budget.output_bytes, budget.max_output_bytes))

    ctx = Context(budget, t0, emit)

    def guard(line):
        budget.loop_iters += 1
        if budget.loop_iters > budget.max_loop_iters:
            raise ProgramLimit(
                "ERR_LOOP_LIMIT",
                "loop iteration %d exceeds max_loop_iters=%d (loop at line %s)"
                % (budget.loop_iters, budget.max_loop_iters, line))
        if budget.trace_events < budget.max_trace_events:
            budget.trace_events += 1
            emit({"type": "trace", "kind": "loop", "line": int(line), "detail": ""})
        else:
            budget.trace_truncated = True

    def trace(kind, line, detail=""):
        if budget.trace_events < budget.max_trace_events:
            budget.trace_events += 1
            emit({"type": "trace", "kind": str(kind), "line": int(line),
                  "detail": str(detail)})
        else:
            budget.trace_truncated = True

    namespace = {
        "__name__": "__program__",
        "__builtins__": _safe_builtins(emit),
        "ctx": ctx,
        "math": _math,
        "__guard__": guard,
        "__trace__": trace,
    }
    try:
        _sys.setrecursionlimit(250)
        code = compile(source, "<program>", "exec")
        exec(code, namespace)
    except ProgramLimit as exc:
        _send({"type": "limit", "code": exc.code, "message": exc.message})
        return 3
    except BaseException as exc:
        _send({"type": "error", "error": {
            "type": type(exc).__name__,
            "message": str(exc),
            "line": _traceback_line(exc),
        }})
        return 4
    _send({"type": "done", "state": _collect_state(namespace, ctx),
           "elapsed_s": _time.monotonic() - t0,
           "trace_truncated": budget.trace_truncated})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
