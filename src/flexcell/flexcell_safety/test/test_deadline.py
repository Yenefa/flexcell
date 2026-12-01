"""Check 6: deadline bounds and remaining program budget."""
from flexcell_safety.checks import check_deadline


def run(cfg, make_req, resolved):
    return check_deadline(make_req('move_ee', resolved), None, None, cfg)


def test_zero_means_server_default_and_is_recorded(cfg, make_req):
    rec = run(cfg, make_req, {'deadline_ms': 0})
    assert rec.passed and rec.observed['defaulted'] is True
    assert rec.observed['deadline_ms'] == 20000


def test_exact_upper_bound_passes(cfg, make_req):
    rec = run(cfg, make_req, {'deadline_ms': 60000})
    assert rec.passed and rec.limit['max_ms'] == 60000


def test_one_millisecond_over_upper_bound_rejected(cfg, make_req):
    rec = run(cfg, make_req, {'deadline_ms': 60001})
    assert not rec.passed and 'outside' in rec.reason


def test_below_lower_bound_rejected(cfg, make_req):
    rec = run(cfg, make_req, {'deadline_ms': 499})
    assert not rec.passed


def test_extreme_deadline_rejected(cfg, make_req):
    assert not run(cfg, make_req, {'deadline_ms': 1e18}).passed


def test_negative_deadline_rejected(cfg, make_req):
    assert not run(cfg, make_req, {'deadline_ms': -1}).passed


def test_nan_deadline_rejected(cfg, make_req):
    assert not run(cfg, make_req, {'deadline_ms': float('nan')}).passed


def test_deadline_over_program_budget_rejected(cfg, make_req):
    rec = run(cfg, make_req, {'deadline_ms': 30000, 'program_remaining_ms': 29999})
    assert not rec.passed and 'remaining program budget' in rec.reason


def test_deadline_not_applicable_to_observe(cfg, make_req):
    rec = check_deadline(make_req('observe', {'deadline_ms': 1}), None, None, cfg)
    assert rec.passed and rec.observed['applicable'] is False
