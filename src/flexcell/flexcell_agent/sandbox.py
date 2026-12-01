"""The program language: an AST whitelist, never a string blacklist.

Contract section 3.3 fixes the accepted language subset. This module is the
gate that decides whether a program may run at all, and it decides it on the
syntax tree:

  * every AST node type must be on an explicit allow list -- an unknown
    construct (class, with, async, yield, ...) is rejected by construction, so
    a new Python feature cannot slip through by being new;
  * names, attributes and calls have their own allow lists: no dunder, no
    private attribute, no eval/exec/compile/open/getattr/globals/... and no
    import except math;
  * the tree is then *instrumented* -- every loop body gets an iteration guard
    call and every branch/except body gets a trace call -- which is what makes
    an authored program interruptible and gives the run a real control-flow
    trace instead of a log of side effects.

Rejections carry a line number and a rule name so the author (a human or an
LLM) can fix the program instead of guessing.
"""

from __future__ import annotations

import ast
import math
from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

MAX_SOURCE_BYTES = 64 * 1024
MAX_FUNCTION_NESTING = 1
MAX_LAMBDA_ARGS = 2

GUARD_NAME = '__guard__'
TRACE_NAME = '__trace__'

# Names a program may never resolve: the introspection / execution machinery.
FORBIDDEN_NAMES = frozenset({
    '__builtins__', '__import__', '__loader__', '__spec__', '__file__',
    'eval', 'exec', 'compile', 'open', 'input', 'breakpoint',
    'getattr', 'setattr', 'delattr', 'hasattr', 'globals', 'locals', 'vars', 'dir',
    'help', 'exit', 'quit', 'memoryview', 'bytearray', 'object', 'type', 'super',
    'id', 'hash', 'classmethod', 'staticmethod', 'property',
})

# Builtins a program may call by name (contract 3.3).
ALLOWED_BUILTIN_CALLS = frozenset({
    'len', 'min', 'max', 'abs', 'round', 'sum', 'sorted', 'enumerate', 'zip',
    'str', 'int', 'float', 'bool', 'list', 'dict', 'tuple', 'set', 'range',
    'any', 'all', 'isinstance', 'repr', 'print', 'pow', 'divmod', 'reversed',
    'RuntimeError', 'ValueError', 'TimeoutError', 'TypeError',
})

# Exception types a program may raise (contract 3.3).
ALLOWED_RAISE = frozenset({'RuntimeError', 'ValueError', 'TimeoutError'})

# Attribute access: the ctx API, the CapabilityResult fields and a small set of
# pure builtin-container / string methods. Anything else -- including every
# attribute starting with an underscore -- is rejected. str.format is
# deliberately absent: its field mini-language reaches attributes the AST gate
# cannot see, and f-strings are supported instead.
ALLOWED_ATTRIBUTES = frozenset({
    # ctx API (contract 3.3)
    'call', 'observe', 'log', 'now', 'iters', 'state',
    # CapabilityResult fields
    'ok', 'status', 'error_code', 'error_name', 'data', 'evidence_id',
    'elapsed_s', 'verified', 'detail',
    # pure container / string methods
    'get', 'items', 'keys', 'values', 'append', 'extend', 'pop', 'insert',
    'sort', 'copy', 'update', 'setdefault', 'join', 'split', 'strip',
    'lstrip', 'rstrip', 'lower', 'upper', 'startswith', 'endswith', 'replace',
    'count', 'index', 'reverse', 'clear', 'remove', 'discard', 'add',
})

# The math module is the only importable module; its public names are pure
# numeric functions and constants with no path to a file, socket or object graph.
MATH_ATTRIBUTES = frozenset(a for a in dir(math) if not a.startswith('_'))

# Node types that may appear at all. Everything missing here is rejected.
ALLOWED_NODE_TYPES: Tuple[type, ...] = (
    ast.Module, ast.Expr, ast.Assign, ast.AugAssign, ast.AnnAssign,
    ast.If, ast.For, ast.While, ast.Break, ast.Continue, ast.Pass,
    ast.Try, ast.ExceptHandler, ast.Return, ast.Raise,
    ast.FunctionDef, ast.arguments, ast.arg,
    ast.Import, ast.ImportFrom, ast.alias,
    ast.Name, ast.Attribute, ast.Subscript, ast.Slice,
    ast.Tuple, ast.List, ast.Set, ast.Dict,
    ast.Constant, ast.JoinedStr, ast.FormattedValue,
    ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp,
    ast.Call, ast.keyword,
    ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.comprehension,
    ast.Lambda,
    ast.Load, ast.Store, ast.Del,
    # operators
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow,
    ast.UAdd, ast.USub, ast.Not, ast.And, ast.Or,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
    ast.In, ast.NotIn, ast.Is, ast.IsNot,
)

_REJECT_REASONS: Mapping[type, str] = {
    ast.ClassDef: 'class definitions are not allowed in a program',
    ast.AsyncFunctionDef: 'async functions are not allowed in a program',
    ast.AsyncFor: 'async loops are not allowed in a program',
    ast.AsyncWith: 'async context managers are not allowed in a program',
    ast.Await: 'await is not allowed in a program',
    ast.With: 'with is not allowed: a program has no file or socket handle',
    ast.Yield: 'generators (yield) are not allowed in a program',
    ast.YieldFrom: 'generators (yield from) are not allowed in a program',
    ast.Global: 'global is not allowed in a program',
    ast.Nonlocal: 'nonlocal is not allowed in a program',
    ast.Delete: 'del is not allowed in a program',
    ast.Assert: 'assert is not allowed; raise RuntimeError instead',
    ast.Match: 'match statements are not allowed in a program',
    ast.NamedExpr: 'assignment expressions (:=) are not allowed; use a plain assignment',
    ast.Starred: 'star arguments are not allowed in a program',
    ast.Import: '',      # handled with a precise message
    ast.ImportFrom: '',  # handled with a precise message
}


class ProgramRejected(Exception):
    """The program is outside the language subset; nothing was executed."""

    def __init__(self, reason: str, *, lineno: int = 0, rule: str = 'language-subset',
                 snippet: str = ''):
        super().__init__('line %d: %s' % (lineno, reason) if lineno else reason)
        self.reason = reason
        self.lineno = lineno
        self.rule = rule
        self.snippet = snippet

    def to_failure(self):
        """A records.Failure for a rejected program (lazy import: no cycle)."""
        from .records import Failure
        return Failure(stage='planning', code='ERR_AST_REJECTED',
                       detail='rule %s at line %d: %s' % (self.rule, self.lineno, self.reason))


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
class _Validator(ast.NodeVisitor):
    def __init__(self, source: str = ''):
        self.source = source
        self._lines = source.splitlines()
        self._def_depth = 0
        # Names the program defines/imports itself. Calls to them are fine:
        # a helper function named 'diagnose' is not a builtin escape.
        self._user_functions = set()
        self._math_imports = set()
        self._math_modules = {'math'}
        self.loops = 0
        self.functions = 0
        self.calls = 0
        self.max_line = 0

    # -- helpers ---------------------------------------------------------
    def _collect_names(self, tree: ast.Module) -> None:
        """Pre-pass: user functions and math imports are legitimate callables."""
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                self._user_functions.add(node.name)
            elif isinstance(node, ast.ImportFrom) and node.module == 'math':
                for alias in node.names:
                    self._math_imports.add(alias.asname or alias.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == 'math' and alias.asname:
                        self._math_modules.add(alias.asname)

    def _fail(self, node: ast.AST, reason: str, rule: str = 'language-subset'):
        lineno = int(getattr(node, 'lineno', 0) or 0)
        snippet = ''
        if 0 < lineno <= len(self._lines):
            snippet = self._lines[lineno - 1].strip()
        raise ProgramRejected(reason, lineno=lineno, rule=rule, snippet=snippet)

    # -- structural whitelist -------------------------------------------
    def generic_visit(self, node: ast.AST) -> None:
        reason = _REJECT_REASONS.get(type(node))
        if reason:
            self._fail(node, reason, rule='forbidden-syntax')
        if reason is None and not isinstance(node, ALLOWED_NODE_TYPES):
            self._fail(node, 'syntax %s is not part of the program language subset'
                       % type(node).__name__, rule='forbidden-syntax')
        self.max_line = max(self.max_line, int(getattr(node, 'lineno', 0) or 0))
        super().generic_visit(node)

    # -- names and attributes -------------------------------------------
    def visit_Name(self, node: ast.Name) -> None:
        if node.id.startswith('__'):
            self._fail(node, 'name %r is reserved (dunder names are not readable or writable)'
                       % node.id, rule='dunder')
        if node.id in FORBIDDEN_NAMES:
            self._fail(node, 'name %r is not available to a program' % node.id,
                       rule='forbidden-name')
        self.generic_visit(node)

    def _is_math_attribute(self, node: ast.AST) -> bool:
        return (isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id in self._math_modules
                and node.attr in MATH_ATTRIBUTES)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if self._is_math_attribute(node):
            self.generic_visit(node)
            return
        if node.attr.startswith('_'):
            self._fail(node, 'attribute .%s is private/dunder; introspection is not allowed'
                       % node.attr, rule='dunder')
        if node.attr not in ALLOWED_ATTRIBUTES:
            self._fail(node, 'attribute .%s is not part of the program API (allowed: %s)'
                       % (node.attr, ', '.join(sorted(ALLOWED_ATTRIBUTES))),
                       rule='attribute-allowlist')
        self.generic_visit(node)

    # -- calls -----------------------------------------------------------
    def visit_Call(self, node: ast.Call) -> None:
        self.calls += 1
        func = node.func
        for arg in node.args:
            if isinstance(arg, ast.Starred):
                self._fail(node, 'star arguments are not allowed in a program')
        for keyword in node.keywords:
            if keyword.arg is None:
                self._fail(node, '**kwargs is not allowed in a program call')
        if isinstance(func, ast.Name):
            if func.id in FORBIDDEN_NAMES:
                self._fail(node, 'calling %r is not allowed in a program' % func.id,
                           rule='forbidden-call')
            if func.id in self._user_functions or func.id in self._math_imports:
                self.generic_visit(node)
                return
            if func.id not in ALLOWED_BUILTIN_CALLS:
                self._fail(node, 'calling %r is not allowed; allowed calls are %s and the ctx API'
                           % (func.id, ', '.join(sorted(ALLOWED_BUILTIN_CALLS))),
                           rule='call-allowlist')
        elif isinstance(func, ast.Attribute):
            if not self._is_math_attribute(func) and func.attr not in ALLOWED_ATTRIBUTES:
                self._fail(node, 'calling .%s() is not allowed' % func.attr,
                           rule='call-allowlist')
        else:
            self._fail(node, 'only direct calls and allowed method calls may be called '
                       '(no calling a computed value)', rule='call-allowlist')
        self.generic_visit(node)

    # -- imports ---------------------------------------------------------
    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if alias.name != 'math':
                self._fail(node, 'import %r is not allowed; only math may be imported'
                           % alias.name, rule='import-allowlist')
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.level or node.module != 'math':
            self._fail(node, 'from %r import ... is not allowed; only math may be imported'
                       % (node.module or '.' * (node.level or 1)), rule='import-allowlist')
        for alias in node.names:
            if alias.name == '*':
                self._fail(node, 'star imports are not allowed', rule='import-allowlist')
        self.generic_visit(node)

    # -- functions -------------------------------------------------------
    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        if node.decorator_list:
            self._fail(node, 'decorators are not allowed on program functions',
                       rule='forbidden-syntax')
        if self._def_depth >= MAX_FUNCTION_NESTING:
            self._fail(node, 'functions may be nested at most %d level(s)'
                       % MAX_FUNCTION_NESTING, rule='function-nesting')
        args = node.args
        if args.vararg is not None or args.kwarg is not None:
            self._fail(node, '*args/**kwargs are not allowed on program functions',
                       rule='forbidden-syntax')
        for a in list(args.args) + list(getattr(args, 'posonlyargs', [])) + list(args.kwonlyargs):
            if a.arg.startswith('__'):
                self._fail(node, 'parameter %r is reserved (dunder name)' % a.arg, rule='dunder')
        self.functions += 1
        self._def_depth += 1
        try:
            self.generic_visit(node)
        finally:
            self._def_depth -= 1

    def visit_Lambda(self, node: ast.Lambda) -> None:
        args = node.args
        if args.vararg is not None or args.kwarg is not None:
            self._fail(node, '*args/**kwargs are not allowed in a lambda')
        count = len(args.args) + len(getattr(args, 'posonlyargs', [])) + len(args.kwonlyargs)
        if count > MAX_LAMBDA_ARGS:
            self._fail(node, 'a lambda may take at most %d arguments, got %d'
                       % (MAX_LAMBDA_ARGS, count), rule='lambda-args')
        self.generic_visit(node)

    # -- raise -----------------------------------------------------------
    def visit_Raise(self, node: ast.Raise) -> None:
        target = node.exc
        name = ''
        if isinstance(target, ast.Call):
            name = getattr(target.func, 'id', '')
        elif isinstance(target, ast.Name):
            name = target.id
        elif target is None:
            self._fail(node, 'a bare raise is not allowed in a program',
                       rule='forbidden-syntax')
        if name not in ALLOWED_RAISE:
            self._fail(node, 'raise is limited to %s; got %r'
                       % (', '.join(sorted(ALLOWED_RAISE)), name or 'a non-exception expression'),
                       rule='raise-allowlist')
        self.generic_visit(node)

    # -- loops -----------------------------------------------------------
    def visit_While(self, node: ast.While) -> None:
        self.loops += 1
        test = node.test
        constant_true = (isinstance(test, ast.Constant) and bool(test.value))
        if constant_true and not _body_contains_break(node.body):
            self._fail(node, 'a while loop with a constant-true test needs a break; '
                       'use "for i in ctx.iters(n)" or add an explicit counter',
                       rule='unbounded-while')
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        self.loops += 1
        self.generic_visit(node)


def _body_contains_break(body: Sequence[ast.stmt]) -> bool:
    """True when a break belongs to this loop (not to a nested function)."""
    stack: List[ast.AST] = list(body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.Lambda, ast.AsyncFunctionDef)):
            continue
        if isinstance(node, ast.Break):
            return True
        stack.extend(ast.iter_child_nodes(node))
    return False


@dataclass(frozen=True)
class LanguageStats:
    lines: int = 0
    node_count: int = 0
    loops: int = 0
    functions: int = 0
    calls: int = 0


def validate(source: str) -> Tuple[ast.Module, LanguageStats]:
    """Parse and check a program; raise ProgramRejected with a line number."""
    if not isinstance(source, str):
        raise ProgramRejected('program source must be a string, got %s'
                              % type(source).__name__)
    if not source.strip():
        raise ProgramRejected('program source is empty', rule='empty-program')
    if len(source.encode('utf-8')) > MAX_SOURCE_BYTES:
        raise ProgramRejected('program source is %d bytes, the maximum is %d'
                              % (len(source.encode('utf-8')), MAX_SOURCE_BYTES),
                              rule='source-size')
    try:
        tree = ast.parse(source, filename='<program>', mode='exec')
    except SyntaxError as exc:
        raise ProgramRejected('syntax error: %s' % exc.msg,
                              lineno=int(exc.lineno or 0), rule='syntax') from None
    validator = _Validator(source)
    validator._collect_names(tree)
    validator.visit(tree)
    stats = LanguageStats(lines=len(source.splitlines()),
                          node_count=sum(1 for _ in ast.walk(tree)),
                          loops=validator.loops, functions=validator.functions,
                          calls=validator.calls)
    return tree, stats


def check(source: str) -> LanguageStats:
    """validate() without keeping the tree."""
    return validate(source)[1]


# ---------------------------------------------------------------------------
# Instrumentation: iteration guard + control-flow trace
# ---------------------------------------------------------------------------
def _call(name: str, *args: ast.AST) -> ast.Expr:
    return ast.Expr(value=ast.Call(func=ast.Name(id=name, ctx=ast.Load()),
                                   args=list(args), keywords=[]))


def _const(value: object) -> ast.Constant:
    return ast.Constant(value=value)


class _Instrumenter(ast.NodeTransformer):
    """Insert __guard__/__trace__ calls so limits and traces need no tracing hook."""

    def __init__(self) -> None:
        self.guards = 0
        self.branches = 0
        self.handlers = 0

    def _loop_guard(self, node) -> None:
        self.guards += 1
        node.body = [_call(GUARD_NAME, _const(int(node.lineno)))] + list(node.body)

    def visit_While(self, node: ast.While) -> ast.While:
        self.generic_visit(node)
        self._loop_guard(node)
        return node

    def visit_For(self, node: ast.For) -> ast.For:
        self.generic_visit(node)
        self._loop_guard(node)
        return node

    def visit_If(self, node: ast.If) -> ast.If:
        self.generic_visit(node)
        self.branches += 1
        node.body = [_call(TRACE_NAME, _const('branch'), _const(int(node.lineno)),
                           _const('if'))] + list(node.body)
        if node.orelse and not isinstance(node.orelse[0], ast.If):
            node.orelse = [_call(TRACE_NAME, _const('branch'), _const(int(node.lineno)),
                                 _const('else'))] + list(node.orelse)
        return node

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> ast.ExceptHandler:
        self.generic_visit(node)
        self.handlers += 1
        kind = getattr(node.type, 'id', None) or (ast.unparse(node.type) if node.type else 'all')
        node.body = [_call(TRACE_NAME, _const('except'), _const(int(node.lineno)),
                           _const(str(kind)))] + list(node.body)
        return node


@dataclass(frozen=True)
class PreparedProgram:
    """A validated, instrumented program ready to be shipped to the worker."""

    text: str
    stats: LanguageStats
    guards: int = 0
    branches: int = 0
    handlers: int = 0

    def to_dict(self) -> Dict[str, object]:
        return {'lines': self.stats.lines, 'nodes': self.stats.node_count,
                'loops': self.stats.loops, 'functions': self.stats.functions,
                'guards': self.guards, 'branches': self.branches,
                'handlers': self.handlers}


def instrument(tree: ast.Module) -> Tuple[ast.Module, _Instrumenter]:
    transformer = _Instrumenter()
    tree = transformer.visit(tree)
    ast.fix_missing_locations(tree)
    return tree, transformer


def prepare(source: str) -> PreparedProgram:
    """Validate, instrument and re-serialise a program (the runtime's entry)."""
    tree, stats = validate(source)
    tree, transformer = instrument(tree)
    try:
        text = ast.unparse(tree)
    except Exception as exc:  # pragma: no cover - unparse is total in 3.12
        raise ProgramRejected('program could not be re-serialised: %s' % exc,
                              rule='instrumentation') from None
    return PreparedProgram(text=text, stats=stats, guards=transformer.guards,
                           branches=transformer.branches, handlers=transformer.handlers)
