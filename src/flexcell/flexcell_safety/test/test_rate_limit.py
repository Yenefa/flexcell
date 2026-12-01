"""Check 8: motion-call rate limit (ledger injected by SafetyLayer)."""
from flexcell_safety.checks import check_rate_limit


def run(cfg, make_req, history, simulated_s=10.0):
    resolved = {'recent_motion_calls_s': list(history)} if history is not None else {}
    return check_rate_limit(make_req('move_ee', resolved, simulated_s=simulated_s),
                            None, None, cfg)


def test_empty_history_passes(cfg, make_req):
    rec = run(cfg, make_req, [])
    assert rec.passed and rec.observed['calls_in_window'] == 0


def test_nine_calls_in_window_passes(cfg, make_req):
    rec = run(cfg, make_req, [9.9] * 9)
    assert rec.passed and rec.observed['calls_in_window'] == 9


def test_tenth_call_in_window_rejected(cfg, make_req):
    rec = run(cfg, make_req, [9.9] * 10)
    assert not rec.passed and 'limit 10' in rec.reason


def test_extreme_number_of_calls_rejected(cfg, make_req):
    assert not run(cfg, make_req, [9.9] * 1000).passed


def test_old_calls_outside_window_ignored(cfg, make_req):
    rec = run(cfg, make_req, [0.0] * 50, simulated_s=11.0)
    assert rec.passed and rec.observed['calls_in_window'] == 0


def test_future_timestamp_not_counted(cfg, make_req):
    rec = run(cfg, make_req, [11.0] * 20)
    assert rec.passed


def test_nan_history_rejected(cfg, make_req):
    assert not run(cfg, make_req, [float('nan')]).passed


def test_nan_program_clock_rejected(cfg, make_req):
    rec = run(cfg, make_req, [1.0], simulated_s=float('nan'))
    assert not rec.passed


def test_rate_limit_not_applicable_to_observe(cfg, make_req):
    rec = check_rate_limit(make_req('observe'), None, None, cfg)
    assert rec.passed and rec.observed['applicable'] is False
