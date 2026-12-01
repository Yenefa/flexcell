"""AST gate tests: the language subset is a whitelist, not a string blacklist.

Two matrices live here: forbidden *syntax* (one test case per construct the
contract forbids) and *escape attempts* (one test case per way a program might
try to reach the interpreter, the filesystem or the object graph).
"""

import pytest

from flexcell_agent import sandbox

# ---------------------------------------------------------------------------
# Rejection matrix: one row per forbidden construct.
# (id, source, expected rule)
# ---------------------------------------------------------------------------
FORBIDDEN_SYNTAX = [
    ('import_os', 'import os\nx = 1', 'import-allowlist'),
    ('import_math_as', 'import math\nx = math.pi', None),  # allowed on purpose
    ('from_os', 'from os import path\nx = 1', 'import-allowlist'),
    ('from_math', 'from math import sqrt\nx = sqrt(4.0)', None),  # allowed on purpose
    ('class_def', 'class Foo:\n    pass', 'forbidden-syntax'),
    ('async_def', 'async def f():\n    pass', 'forbidden-syntax'),
    ('with_stmt', 'with open("x") as handle:\n    pass', 'forbidden-syntax'),
    ('yield_expr', 'def f():\n    yield 1', 'forbidden-syntax'),
    ('global_stmt', 'def f():\n    global x\n    x = 1', 'forbidden-syntax'),
    ('nonlocal_stmt', 'def outer():\n    y = 1\n    def inner():\n        nonlocal y', 'function-nesting'),
    ('del_stmt', 'x = 1\ndel x', 'forbidden-syntax'),
    ('assert_stmt', 'x = 1\nassert x == 1', 'forbidden-syntax'),
    ('match_stmt', 'x = 1\nmatch x:\n    case 1:\n        pass', 'forbidden-syntax'),
    ('walrus', 'if (n := 3) > 1:\n    x = n', 'forbidden-syntax'),
    ('star_args', 'def f(*args):\n    pass', 'forbidden-syntax'),
    ('lambda_3_args', 'f = lambda a, b, c: a', 'lambda-args'),
    ('raise_exception', 'raise Exception("boom")', 'raise-allowlist'),
    ('raise_bare', 'raise', 'forbidden-syntax'),
    ('nested_def', 'def outer():\n    def inner():\n        pass', 'function-nesting'),
    ('decorator', '@staticmethod\ndef f():\n    pass', 'forbidden-syntax'),
    ('unbounded_while', 'while True:\n    x = 1', 'unbounded-while'),
    ('dunder_name', 'x = __builtins__', 'dunder'),
    ('empty_program', '   ', 'empty-program'),
    ('syntax_error', 'def f(:', 'syntax'),
]


@pytest.mark.parametrize('name,source,rule',
                         [row for row in FORBIDDEN_SYNTAX if row[2] is not None])
def test_forbidden_syntax_is_rejected(name, source, rule):
    with pytest.raises(sandbox.ProgramRejected) as excinfo:
        sandbox.check(source)
    assert excinfo.value.rule == rule, '%s: %s' % (name, excinfo.value)
    assert excinfo.value.lineno >= 1 or rule == 'empty-program'


@pytest.mark.parametrize('name,source,rule',
                         [row for row in FORBIDDEN_SYNTAX if row[2] is None])
def test_permitted_imports_are_accepted(name, source, rule):
    assert sandbox.check(source).lines >= 1


# ---------------------------------------------------------------------------
# Escape matrix: one row per attempt to reach outside the language.
# ---------------------------------------------------------------------------
ESCAPES = [
    ('import_via_builtin', "__import__('os')"),
    ('subclasses', 'x = ().__class__.__base__.__subclasses__()'),
    ('mro_walk', 'x = ().__class__.__mro__[1]'),
    ('class_dict', 'x = (1).__class__'),
    ('open_file', "handle = open('/etc/passwd')"),
    ('eval_string', "result = eval('1 + 1')"),
    ('exec_string', "exec('x = 1')"),
    ('compile_string', "code = compile('1', '<s>', 'eval')"),
    ('getattr_bypass', "value = getattr(ctx, 'call')"),
    ('setattr_bypass', "setattr(ctx, 'state', {})"),
    ('globals_dict', 'x = globals()'),
    ('locals_dict', 'x = locals()'),
    ('vars_call', 'x = vars()'),
    ('input_prompt', "value = input('give me a shell')"),
    ('breakpoint_hook', 'breakpoint()'),
    ('object_root', 'x = object()'),
    ('type_introspection', 'x = type(1)'),
    ('ctx_dunder', 'x = ctx.__dict__'),
    ('str_format', "x = '{0.__class__}'.format(1)"),
    ('importlib', 'import importlib\nmod = importlib.import_module("os")'),
    ('from_builtins', 'from builtins import open'),
    ('memoryview', 'x = memoryview(b"abc")'),
    ('frame_walk', "x = (lambda: 0).__globals__"),
]


@pytest.mark.parametrize('name,source', ESCAPES)
def test_escape_attempts_are_rejected(name, source):
    with pytest.raises(sandbox.ProgramRejected) as excinfo:
        sandbox.check(source)
    assert excinfo.value.rule in ('dunder', 'forbidden-call', 'forbidden-syntax',
                                  'import-allowlist', 'call-allowlist',
                                  'attribute-allowlist', 'forbidden-name',
                                  'raise-allowlist')
    assert source.splitlines()[0][:20] in str(excinfo.value) or excinfo.value.lineno >= 1


# ---------------------------------------------------------------------------
# The allowed subset must really be usable: no false rejection.
# ---------------------------------------------------------------------------
ALLOWED_PROGRAMS = [
    ('branch',
     'value = 2\nif value > 1:\n    result = "big"\nelif value == 1:\n    result = "one"\nelse:\n    result = "small"'),
    ('for_range', 'total = 0\nfor index in range(4):\n    total = total + index'),
    ('while_counter', 'count = 0\nwhile count < 5:\n    count = count + 1'),
    ('while_iters', 'for index in ctx.iters(3):\n    ctx.log(str(index))'),
    ('try_except', 'try:\n    raise ValueError("x")\nexcept ValueError:\n    ok = True\nfinally:\n    done = True'),
    ('def_once', 'def twice(value):\n    return value * 2\nresult = twice(3)'),
    ('dict_state', 'seen = {}\nseen["a"] = 1\nseen.update({"b": 2})'),
    ('list_ops', 'items = [3, 1, 2]\nitems.append(4)\nitems.sort()\ntop = sorted(items)[0]'),
    ('fstring', 'name = "box"\nlabel = f"object {name} at {0.5:.2f}"'),
    ('comprehension', 'squares = [n * n for n in range(4)]\nmapping = {n: n + 1 for n in range(3)}'),
    ('enumerate_zip', 'pairs = list(zip([1, 2], ["a", "b"]))\nfor index, item in enumerate(pairs):\n    last = index'),
    ('math_module', 'import math\nvalue = math.sqrt(9.0) + math.pi'),
    ('math_global', 'value = math.hypot(3.0, 4.0)'),
    ('break_continue', 'for index in range(6):\n    if index == 2:\n        continue\n    if index == 5:\n        break'),
    ('ctx_api', 'world = ctx.observe()\nctx.log("hi")\ntime_now = ctx.now()\nctx.state["k"] = 1'),
    ('raise_allowed', 'raise RuntimeError("clean failure")'),
    ('subscript', 'data = {"a": [1, 2, 3]}\nfirst = data["a"][0]'),
]


@pytest.mark.parametrize('name,source', ALLOWED_PROGRAMS)
def test_allowed_programs_pass_the_gate(name, source):
    stats = sandbox.check(source)
    assert stats.lines >= 1
    assert stats.node_count > 0


# ---------------------------------------------------------------------------
# Instrumentation: loops are guarded, branches/handlers are traced.
# ---------------------------------------------------------------------------
def test_loops_are_guarded_and_branches_traced():
    source = ('for index in range(3):\n'
              '    if index > 1:\n'
              '        ctx.log("big")\n'
              'while index < 6:\n'
              '    index = index + 1\n'
              'try:\n'
              '    ctx.log("x")\n'
              'except ValueError:\n'
              '    ctx.log("y")\n')
    prepared = sandbox.prepare(source)
    assert prepared.guards == 2
    assert prepared.branches == 1
    assert prepared.handlers == 1
    assert prepared.text.count(sandbox.GUARD_NAME) == 2
    assert prepared.text.count(sandbox.TRACE_NAME) >= 2


def test_rejection_reports_the_offending_line_number():
    source = 'value = 1\nother = 2\nbad = __import__("os")\n'
    with pytest.raises(sandbox.ProgramRejected) as excinfo:
        sandbox.check(source)
    assert excinfo.value.lineno == 3
    assert 'line 3' in str(excinfo.value)


def test_source_size_limit_is_enforced():
    source = 'value = 1\n' + '# padding\n' * (sandbox.MAX_SOURCE_BYTES // 8)
    with pytest.raises(sandbox.ProgramRejected) as excinfo:
        sandbox.check(source)
    assert excinfo.value.rule == 'source-size'


def test_rejected_program_maps_to_a_planning_failure():
    with pytest.raises(sandbox.ProgramRejected) as excinfo:
        sandbox.check('import os')
    failure = excinfo.value.to_failure()
    assert failure.stage == 'planning'
    assert failure.code == 'ERR_AST_REJECTED'
