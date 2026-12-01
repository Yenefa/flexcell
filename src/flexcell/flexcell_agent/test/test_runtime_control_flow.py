"""Control-flow tests: the program really branches, loops, retries and fails."""

import pytest

from flexcell_agent.runtime import RunLimits, run_program


def run(source, broker, **kwargs):
    return run_program(source, broker, RunLimits(wall_s=10, **kwargs))


def test_if_elif_else_writes_state(broker):
    source = '''
level = 2
if level == 1:
    ctx.state['branch'] = 'one'
elif level == 2:
    ctx.state['branch'] = 'two'
else:
    ctx.state['branch'] = 'many'
'''
    result = run(source, broker)
    assert result.outcome == 'COMPLETED'
    assert result.state['branch'] == 'two'
    assert 'branch' in [event.kind for event in result.trace]


def test_for_range_accumulates(broker):
    source = '''
total = 0
for index in range(5):
    total = total + index
ctx.state['total'] = total
'''
    result = run(source, broker)
    assert result.outcome == 'COMPLETED'
    assert result.state['total'] == 10


def test_while_with_counter_terminates(broker):
    source = '''
count = 0
while count < 7:
    count = count + 1
ctx.state['count'] = count
'''
    result = run(source, broker)
    assert result.outcome == 'COMPLETED'
    assert result.state['count'] == 7


def test_try_except_finally_runs_all_three(broker):
    source = '''
try:
    raise ValueError('planned')
except ValueError:
    ctx.state['caught'] = True
finally:
    ctx.state['cleanup'] = True
'''
    result = run(source, broker)
    assert result.outcome == 'COMPLETED'
    assert result.state['caught'] is True
    assert result.state['cleanup'] is True
    assert 'except' in [event.kind for event in result.trace]


def test_retry_loop_succeeds_on_second_attempt(broker, backend):
    backend.enqueue('pick', 'grasp_fail')
    source = '''
tries = 0
done = False
while tries < 3 and not done:
    tries = tries + 1
    picked = ctx.call('pick', object_name='target_box_a')
    if picked.ok:
        done = True
    else:
        ctx.log('retry after ' + picked.error_name)
ctx.state['tries'] = tries
ctx.state['done'] = done
'''
    result = run(source, broker)
    assert result.outcome == 'COMPLETED'
    assert result.state['tries'] == 2
    assert result.state['done'] is True
    assert [c.status for c in result.calls] == ['FAILED', 'EXECUTED']


def test_dict_and_list_state_survive_to_diagnostics(broker):
    source = '''
items = [1, 2, 3]
seen = {}
for item in items:
    seen[str(item)] = item * 2
ctx.state['seen'] = seen
ctx.state['items'] = items
'''
    result = run(source, broker)
    assert result.outcome == 'COMPLETED'
    assert result.state['seen'] == {'1': 2, '2': 4, '3': 6}
    assert result.state['items'] == [1, 2, 3]


def test_def_and_fstring_are_usable(broker):
    source = '''
def describe(name, count):
    return f'{name}:{count}'
ctx.state['label'] = describe('box', 3)
'''
    result = run(source, broker)
    assert result.outcome == 'COMPLETED'
    assert result.state['label'] == 'box:3'


def test_ctx_now_is_monotonic(broker):
    source = '''
first = ctx.now()
for index in range(2):
    last = ctx.now()
ctx.state['increasing'] = last >= first
'''
    result = run(source, broker)
    assert result.outcome == 'COMPLETED'
    assert result.state['increasing'] is True


def test_program_without_capability_calls_completes(broker):
    result = run('value = 1 + 2', broker)
    assert result.outcome == 'COMPLETED'
    assert result.state['value'] == 3
    assert result.calls == ()


def test_uncaught_program_exception_is_a_planning_failure(broker):
    result = run("raise RuntimeError('the author broke it')", broker)
    assert result.outcome == 'FAILED'
    assert result.failure.stage == 'planning'
    assert result.failure.code == 'ERR_PROGRAM_EXCEPTION'
    assert 'the author broke it' in result.failure.detail
    assert any(event.kind == 'exception' for event in result.trace)


def test_ast_rejection_never_starts_a_program(broker, backend):
    result = run('import os', broker)
    assert result.outcome == 'REJECTED'
    assert result.failure.code == 'ERR_AST_REJECTED'
    assert backend.calls == []
    assert any(event.kind == 'reject' for event in result.trace)
