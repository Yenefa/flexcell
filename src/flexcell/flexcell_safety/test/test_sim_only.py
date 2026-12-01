"""Check 9: sim_only. Hardware is disabled with no switch (contract I5)."""
from flexcell_safety.checks import check_sim_only


def run(cfg, make_req, backend, source='SIMULATION_GROUND_TRUTH', world=True):
    from flexcell_safety import WorldSnapshot
    snapshot = WorldSnapshot(1, 0.1, {}, None, None, source) if world else None
    return check_sim_only(make_req('observe', backend=backend), snapshot, None, cfg)


def test_sim_backend_passes(cfg, make_req):
    rec = run(cfg, make_req, 'sim')
    assert rec.passed and rec.observed['sim_only'] is True


def test_hardware_backend_rejected(cfg, make_req):
    rec = run(cfg, make_req, 'hardware')
    assert not rec.passed and 'hardware is disabled' in rec.reason


def test_real_backend_rejected(cfg, make_req):
    assert not run(cfg, make_req, 'real').passed


def test_empty_backend_rejected(cfg, make_req):
    assert not run(cfg, make_req, '').passed


def test_none_backend_rejected(cfg, make_req):
    assert not run(cfg, make_req, None).passed


def test_non_ground_truth_source_rejected(cfg, make_req):
    rec = run(cfg, make_req, 'sim', source='BACKEND_BELIEF')
    assert not rec.passed and 'not simulation ground truth' in rec.reason


def test_missing_snapshot_rejected(cfg, make_req):
    rec = run(cfg, make_req, 'sim', world=False)
    assert not rec.passed and 'no world snapshot' in rec.reason
