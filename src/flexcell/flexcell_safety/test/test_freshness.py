"""Check 5: freshness, snapshot age only (never a caller-supplied timestamp)."""
from flexcell_safety.checks import check_freshness


def run(cfg, make_req, age_s, source='SIMULATION_GROUND_TRUTH'):
    world = type('W', (), {'age_s': age_s, 'revision': 7, 'source': source})()
    return check_freshness(make_req('observe'), world, None, cfg)


def test_zero_age_passes(cfg, make_req):
    rec = run(cfg, make_req, 0.0)
    assert rec.passed and rec.observed['age_s'] == 0.0


def test_exact_max_age_passes(cfg, make_req):
    rec = run(cfg, make_req, 1.0)
    assert rec.passed and rec.limit['max_age_s'] == 1.0


def test_one_millisecond_over_max_age_rejected(cfg, make_req):
    rec = run(cfg, make_req, 1.001)
    assert not rec.passed and 'exceeds' in rec.reason


def test_extreme_age_rejected(cfg, make_req):
    assert not run(cfg, make_req, 1e12).passed


def test_negative_age_rejected(cfg, make_req):
    rec = run(cfg, make_req, -0.001)
    assert not rec.passed and 'negative age' in rec.reason


def test_nan_age_rejected(cfg, make_req):
    assert not run(cfg, make_req, float('nan')).passed


def test_inf_age_rejected(cfg, make_req):
    assert not run(cfg, make_req, float('inf')).passed


def test_missing_world_rejected(cfg, make_req):
    rec = check_freshness(make_req('observe'), None, None, cfg)
    assert not rec.passed and 'missing' in rec.reason
