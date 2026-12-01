"""Isolation tests: the child is an ability boundary, not a security claim.

We verify the structural properties that keep an authored (possibly LLM
written) program away from ROS, files, sockets and ambient credentials:
isolated interpreter flags, a scrubbed environment, and a language gate that
rejects any attempt to import or introspect its way out.
"""

import subprocess

import pytest

import flexcell_agent.runtime as runtime


def test_child_uses_isolated_interpreter_with_a_scrubbed_environment(monkeypatch, broker):
    captured = {}
    real_popen = subprocess.Popen

    def spy(*args, **kwargs):
        captured['args'] = args
        captured['kwargs'] = kwargs
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(runtime.subprocess, 'Popen', spy)
    result = runtime.run_program('value = 1', broker, runtime.RunLimits(wall_s=10))
    assert result.outcome == 'COMPLETED'
    command = captured['args'][0]
    assert command[1:3] == ['-I', '-S']
    assert command[3].endswith('worker.py')
    env = captured['kwargs']['env']
    assert 'PYTHONPATH' not in env
    assert 'ROS_DOMAIN_ID' not in env
    assert 'AMENT_PREFIX_PATH' not in env
    assert 'RMW_IMPLEMENTATION' not in env
    assert 'FLEXCELL_LLM_ENDPOINT' not in env


@pytest.mark.parametrize('source', [
    "import os",
    "result = __import__('os')",
    "handle = open('/etc/passwd')",
    "x = globals()",
    "x = getattr(ctx, 'call')",
    "x = ().__class__.__mro__",
])
def test_no_program_reaches_outside_the_language(broker, source):
    result = runtime.run_program(source, broker, runtime.RunLimits(wall_s=10))
    assert result.outcome == 'REJECTED'
    assert result.failure.stage == 'planning'
    assert result.calls == ()


def test_unknown_capability_is_a_result_not_an_escape(broker):
    source = '''
response = ctx.call('os.system', command='echo hi')
ctx.state['status'] = response.status
'''
    result = runtime.run_program(source, broker, runtime.RunLimits(wall_s=10))
    assert result.outcome == 'REJECTED'
    assert result.failure.stage == 'safety'
    assert result.calls[0].error_name == 'ERR_BROKER_INVALID_CAPABILITY'
    assert result.state['status'] == 'REJECTED'


def test_dunder_attribute_cannot_be_read_from_a_result(broker):
    source = "value = ctx.call('observe').__class__"
    result = runtime.run_program(source, broker, runtime.RunLimits(wall_s=10))
    assert result.outcome == 'REJECTED'
    assert result.failure.code == 'ERR_AST_REJECTED'


def test_program_state_never_contains_the_builtins_object(broker):
    source = '''
value = 42
ctx.state['note'] = 'ok'
'''
    result = runtime.run_program(source, broker, runtime.RunLimits(wall_s=10))
    assert '__builtins__' not in result.state
    assert 'ctx' not in result.state
    assert result.state['value'] == 42
