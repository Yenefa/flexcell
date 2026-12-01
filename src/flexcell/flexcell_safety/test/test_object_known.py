"""Check 7: object_known uses the ground-truth snapshot, not a carry belief."""
from flexcell_safety.checks import check_object_known


def run(cfg, make_req, world, capability='pick', resolved=None):
    if resolved is None:
        resolved = {'object_name': 'target_box_a'}
    return check_object_known(make_req(capability, resolved), world, None, cfg)


def test_available_object_passes(cfg, make_req, make_world):
    rec = run(cfg, make_req, make_world())
    assert rec.passed and rec.observed['available'] is True


def test_unavailable_object_rejected(cfg, make_req, make_world):
    world = make_world(objects={'target_box_a': type('O', (), {
        'name': 'target_box_a', 'pose': (0.22, 0, 0.0175, 0, 0, 0, 1),
        'available': False, 'pose_age_s': 0.0})()})
    rec = run(cfg, make_req, world)
    assert not rec.passed and 'unavailable' in rec.reason


def test_missing_object_rejected(cfg, make_req, make_world):
    rec = run(cfg, make_req, make_world(objects={}))
    assert not rec.passed and 'missing from the snapshot' in rec.reason
    assert rec.observed['available_objects'] == []


def test_empty_snapshot_rejected(cfg, make_req):
    from flexcell_safety import WorldSnapshot
    rec = run(cfg, make_req, WorldSnapshot(0, 0.0, {}, None, None))
    assert not rec.passed and 'missing' in rec.reason


def test_wrong_name_type_rejected(cfg, make_req, make_world):
    rec = run(cfg, make_req, make_world(), resolved={'object_name': 42})
    assert not rec.passed and 'must be a string' in rec.reason


def test_extreme_unknown_name_rejected(cfg, make_req, make_world):
    rec = run(cfg, make_req, make_world(), resolved={'object_name': 'x' * 10000})
    assert not rec.passed


def test_object_known_not_applicable_to_move_ee(cfg, make_req, make_world):
    rec = check_object_known(make_req('move_ee', {'x': 0.2}), make_world(), None, cfg)
    assert rec.passed and rec.observed['applicable'] is False
