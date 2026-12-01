"""Author tests: template mode is complete, LLM mode never pretends."""

import pytest

import flexcell_agent.author as author
from flexcell_agent.runtime import RunLimits, run_program

WORLD = ['target_box_a', 'target_box_b']

TASKS = [
    ('single', 'put target_box_a into zone_1', 'single_pick_place'),
    ('chain', 'put target_box_a into zone_1 then target_box_b into zone_2',
     'two_object_chain'),
    ('locate', 'position may have changed: locate target_box_a first and put it into zone_2',
     'observe_then_locate'),
    ('diagnosis', 'if the grasp of target_box_a fails, retry with diagnosis and put it into zone_1',
     'retry_with_diagnosis'),
]


@pytest.mark.parametrize('name,text,expected_kind', TASKS)
def test_template_recognises_each_task_class(name, text, expected_kind):
    source = author.author_task(text, WORLD, mode='template')
    assert isinstance(source, str)
    assert source.task_kind == expected_kind
    assert source.author == 'template'
    assert 'while' in str(source) and 'ctx.call' in str(source)


@pytest.mark.parametrize('name,text,expected_kind', TASKS)
def test_generated_programs_run_through_the_runtime(name, text, expected_kind, broker):
    source = author.author_task(text, WORLD, mode='template')
    result = run_program(source, broker, RunLimits(wall_s=20))
    assert result.outcome == 'COMPLETED', (name, result.failure)
    assert result.failure is None
    assert any(call.verified for call in result.calls)
    assert any(event.kind in ('branch', 'loop', 'call') for event in result.trace)


def test_chain_program_visits_both_objects(broker, backend):
    source = author.author_task(TASKS[1][1], WORLD)
    result = run_program(source, broker, RunLimits(wall_s=20))
    assert result.outcome == 'COMPLETED'
    names = [name for name, _ in backend.calls]
    assert names.count('place') == 2
    assert list(source.objects) == ['target_box_a', 'target_box_b']


def test_locate_program_uses_a_measured_pose(source=False):
    source = author.author_task(TASKS[2][1], WORLD)
    assert 'pose = ' in source
    assert "ctx.call('move_ee'" in source
    assert "ctx.state['last_pose']" in source


def test_retry_program_classifies_errors():
    source = author.author_task(TASKS[3][1], WORLD)
    assert 'ERR_GRASP_FAILED' in source
    assert 'ERR_MOTION_FAILED' in source
    assert 'elif' in source


def test_spec_overrides_task_parsing():
    source = author.author_task(
        'do the task', WORLD, spec={'kind': 'retry_with_diagnosis',
                                    'object': 'target_box_b',
                                    'zone': 'zone_2', 'retries': 2})
    assert source.task_kind == 'retry_with_diagnosis'
    assert 'target_box_b' in source
    assert 'zone_2' in source
    assert 'while tries < 2' in source


def test_llm_mode_without_endpoint_falls_back_cleanly(monkeypatch):
    monkeypatch.delenv('FLEXCELL_LLM_ENDPOINT', raising=False)
    source = author.author_task('put target_box_a into zone_1', WORLD, mode='llm')
    assert source.author == 'template_fallback'
    assert any('FLEXCELL_LLM_ENDPOINT' in note for note in source.notes)
    assert author.author_task.last_mode == 'template_fallback'
    assert 'while' in source


def test_llm_mode_retries_once_then_falls_back(monkeypatch):
    monkeypatch.setenv('FLEXCELL_LLM_ENDPOINT', 'http://127.0.0.1:9/v1')
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        raise OSError('no model server')

    monkeypatch.setattr(author, '_post_chat_completion', fail)
    source = author.author_task('put target_box_a into zone_1', WORLD, mode='llm')
    assert source.author == 'template_fallback'
    assert len(calls) == 2  # one call + one retry
    assert any('one retry' in note for note in source.notes)


def test_llm_mode_accepts_a_valid_generated_program(monkeypatch):
    monkeypatch.setenv('FLEXCELL_LLM_ENDPOINT', 'http://127.0.0.1:9/v1')

    def answer(*args, **kwargs):
        return "ctx.log('from the model')"

    monkeypatch.setattr(author, '_post_chat_completion', answer)
    source = author.author_task('anything at all', WORLD, mode='llm')
    assert source.author == 'llm'
    assert str(source) == "ctx.log('from the model')"
    assert author.author_task.last_mode == 'llm'


def test_llm_mode_rejects_forbidden_syntax_and_falls_back(monkeypatch):
    monkeypatch.setenv('FLEXCELL_LLM_ENDPOINT', 'http://127.0.0.1:9/v1')
    monkeypatch.setattr(author, '_post_chat_completion', lambda *a, **k: 'import os')
    source = author.author_task('put target_box_a into zone_1', WORLD, mode='llm')
    assert source.author == 'template_fallback'
    assert 'only math may be imported' in ' '.join(source.notes)


def test_invalid_mode_is_an_error():
    with pytest.raises(ValueError):
        author.author_task('anything', WORLD, mode='magic')
