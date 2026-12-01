"""Resource-limit tests: every over-budget run ends with evidence kept."""

import pytest

from flexcell_agent.runtime import RunLimits, run_program


def test_dead_loop_is_broken_by_wall_timeout(broker, backend):
    source = '''
index = 0
while index < 100000000:
    index = index + 1
'''
    result = run_program(source, broker,
                         RunLimits(wall_s=0.5, max_loop_iters=10 ** 9,
                                   max_trace_events=1))
    assert result.outcome == 'TIMEOUT'
    assert result.failure.code == 'ERR_WALL_TIMEOUT'
    assert result.failure.stage == 'execution'
    assert any(event.kind == 'timeout' for event in result.trace)
    assert any(event.kind == 'start' for event in result.trace)


def test_call_budget_aborts_and_keeps_trace(broker):
    source = '''
for index in range(5):
    observed = ctx.call('observe')
'''
    result = run_program(source, broker, RunLimits(wall_s=10, max_calls=2))
    assert result.outcome == 'ABORTED'
    assert result.failure.code == 'ERR_CALL_LIMIT'
    assert len(result.calls) == 2
    assert any(event.kind == 'abort' for event in result.trace)


def test_motion_budget_aborts(broker):
    source = '''
for index in range(3):
    picked = ctx.call('pick', object_name='target_box_a')
'''
    result = run_program(source, broker, RunLimits(wall_s=10, max_motion_calls=1))
    assert result.outcome == 'ABORTED'
    assert result.failure.code == 'ERR_MOTION_LIMIT'
    assert result.failure.stage == 'safety'
    assert len(result.calls) == 1


def test_loop_iteration_guard_aborts(broker):
    source = '''
total = 0
for index in ctx.iters(50):
    total = total + 1
'''
    result = run_program(source, broker, RunLimits(wall_s=10, max_loop_iters=5))
    assert result.outcome == 'ABORTED'
    assert result.failure.code == 'ERR_LOOP_LIMIT'
    assert result.failure.stage == 'safety'
    assert any(event.kind == 'limit' for event in result.trace)


def test_output_budget_aborts(broker):
    source = '''
for index in range(10):
    ctx.log('x' * 100)
'''
    result = run_program(source, broker, RunLimits(wall_s=10, max_output_bytes=300))
    assert result.outcome == 'ABORTED'
    assert result.failure.code == 'ERR_OUTPUT_LIMIT'
    assert any(event.kind == 'log' for event in result.trace)


def test_limits_are_serialised_with_the_result(broker):
    limits = RunLimits(wall_s=7, max_calls=3, max_motion_calls=2,
                       max_loop_iters=11, max_output_bytes=1234)
    result = run_program('value = 1', broker, limits)
    assert result.outcome == 'COMPLETED'
    assert result.limits['wall_s'] == 7
    assert result.limits['max_loop_iters'] == 11
    assert result.limits['max_output_bytes'] == 1234
