"""SafetyLayer.admit contract: all checks, fail-closed codes, no clamping."""
from flexcell_safety import SafetyLayer
from flexcell_safety.checks import CHECK_NAMES


def test_all_nine_checks_are_recorded_on_allow(cfg, layer, make_req, make_world, make_robot):
    verdict = layer.admit(make_req('move_ee', {'x': 0.2, 'y': 0.0, 'z': 0.25}),
                          make_world(), make_robot())
    assert verdict.allowed and verdict.code == 'OK'
    assert len(verdict.checks) == 9
    assert {record.name for record in verdict.checks} == set(CHECK_NAMES)


def test_every_failure_is_recorded_not_short_circuited(cfg, layer, make_req, make_world, make_robot):
    world = make_world(age_s=2.0)
    verdict = layer.admit(make_req('move_ee', {
        'x': 0.451, 'y': 0.0, 'z': 0.25, 'deadline_ms': 60001}), world, make_robot())
    assert not verdict.allowed
    failed = {record.name: record for record in verdict.rejected_checks}
    assert {'freshness', 'workspace_box', 'deadline'} <= set(failed)
    assert failed['workspace_box'].observed['target_position_m'][0] == 0.451
    assert failed['deadline'].observed['deadline_ms'] == 60001
    assert verdict.code == 'REJECT_STALE_WORLD'


def test_hardware_backend_always_rejected(cfg, layer, make_req, make_world, make_robot):
    verdict = layer.admit(make_req('move_ee', {'x': 0.2, 'y': 0.0, 'z': 0.25},
                                   backend='hardware'), make_world(), make_robot())
    assert not verdict.allowed
    assert verdict.code == 'REJECT_HARDWARE_DISABLED'
    assert 'sim_only' in {record.name for record in verdict.rejected_checks}


def test_hardware_code_wins_over_other_failures(cfg, layer, make_req, make_world, make_robot):
    verdict = layer.admit(make_req('move_ee', {'x': 1e9}, backend='hardware'),
                          make_world(age_s=99), make_robot())
    assert verdict.code == 'REJECT_HARDWARE_DISABLED'
    assert len(verdict.rejected_checks) >= 3


def test_unknown_capability_rejected_with_named_check(cfg, layer, make_req, make_world, make_robot):
    verdict = layer.admit(make_req('teleport', {'x': 0.2}), make_world(), make_robot())
    assert not verdict.allowed and verdict.code == 'REJECT_UNKNOWN_CAPABILITY'
    assert 'capability' in {record.name for record in verdict.rejected_checks}


def test_rate_history_accumulates_across_admits(cfg, make_req, make_world, make_robot):
    layer = SafetyLayer(cfg=cfg)
    results = []
    for index in range(12):
        req = make_req('pick', {'object_name': 'target_box_a'},
                       program_id='program-rate', simulated_s=index * 0.1)
        results.append(layer.admit(req, make_world(), make_robot()))
    assert all(result.allowed for result in results[:10])
    assert not results[10].allowed and results[10].code == 'REJECT_RATE_LIMIT'
    rate = next(record for record in results[10].checks if record.name == 'rate_limit')
    assert rate.observed['calls_in_window'] == 10


def test_reset_rate_history_allows_again(cfg, make_req, make_world, make_robot):
    layer = SafetyLayer(cfg=cfg)
    for index in range(10):
        layer.admit(make_req('pick', {'object_name': 'target_box_a'},
                             program_id='p', simulated_s=index * 0.1),
                    make_world(), make_robot())
    layer.reset_rate_history('p')
    again = layer.admit(make_req('pick', {'object_name': 'target_box_a'},
                                 program_id='p', simulated_s=1.0), make_world(), make_robot())
    assert again.allowed


def test_program_budget_failure_is_named(cfg, layer, make_req, make_world, make_robot):
    verdict = layer.admit(make_req('move_ee', {
        'x': 0.2, 'y': 0.0, 'z': 0.25,
        'deadline_ms': 30000, 'program_remaining_ms': 100}), make_world(), make_robot())
    assert not verdict.allowed and verdict.code == 'REJECT_DEADLINE'
    assert 'deadline' in {record.name for record in verdict.rejected_checks}


def test_request_resolved_is_not_mutated(cfg, layer, make_req, make_world, make_robot):
    req = make_req('move_ee', {'x': 0.2, 'y': 0.0, 'z': 0.25})
    layer.admit(req, make_world(), make_robot())
    assert set(req.resolved) == {'x', 'y', 'z'}


def test_malformed_resolved_rejects_without_raising(cfg, layer, make_req, make_world, make_robot):
    verdict = layer.admit(make_req('move_ee', ['not', 'a', 'mapping']),
                          make_world(), make_robot())
    assert not verdict.allowed and len(verdict.checks) == 9


def test_from_file_and_default_constructor(cfg, make_req, make_world, make_robot):
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / 'layout.json'
    for candidate in (SafetyLayer.from_file(path), SafetyLayer()):
        assert candidate.admit(make_req('observe'), make_world(), make_robot()).allowed


def test_cfg_and_layout_path_are_mutually_exclusive(cfg):
    try:
        SafetyLayer(cfg=cfg, layout_path='layout.json')
    except ValueError:
        assert True
    else:
        assert False, 'expected ValueError'
