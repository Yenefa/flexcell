"""Fixed-schema JSONL audit records for verdicts and verifications."""
import json

from flexcell_safety import AuditRecorder, AUDIT_FIELDS, SafetyLayer


def test_audit_records_both_events(tmp_path, cfg, make_req, make_world, make_robot,
                                   make_object):
    recorder = AuditRecorder(tmp_path)
    layer = SafetyLayer(cfg=cfg, audit=recorder)
    layer.admit(make_req('move_ee', {'x': 0.2, 'y': 0.0, 'z': 0.25}), make_world(), make_robot())
    obj = make_object('target_box_a', (0.12, -0.15, 0.0175))
    from flexcell_safety import WorldSnapshot
    layer.verify('object_at_zone', object_name='target_box_a', zone='zone_1',
                 world_before=None,
                 world_after=WorldSnapshot(2, 0.1, {'target_box_a': obj}, make_robot()))
    rows = AuditRecorder.read_rows(recorder.path)
    assert [row['event'] for row in rows] == ['admit', 'verify']
    assert all(set(AUDIT_FIELDS) == set(row) for row in rows)
    assert len(rows[0]['checks']) == 9
    assert rows[0]['allowed'] is True and rows[0]['code'] == 'OK'
    assert 'position_error_m' in rows[1]['measured']
    assert rows[1]['measured']['object_at_zone'] is True
    assert rows[0]['layout_sha256'] == layer.layout_digest


def test_rejected_admit_audit_keeps_all_failed_checks(tmp_path, cfg, make_req, make_robot):
    recorder = AuditRecorder(tmp_path, clock=lambda: 123.0)
    layer = SafetyLayer(cfg=cfg, audit=recorder)
    layer.admit(make_req('move_ee', {'x': 1e9}, backend='hardware'),
                make_world := None, make_robot())
    row = AuditRecorder.read_rows(recorder.path)[0]
    assert row['allowed'] is False and row['code'] == 'REJECT_HARDWARE_DISABLED'
    assert any(not check['passed'] for check in row['checks'])
    assert row['ts_wall'] == 123.0


def test_nonfinite_measured_values_are_json_safe(tmp_path):
    recorder = AuditRecorder(tmp_path / 'nested')
    row = recorder.record({'event': 'verify', 'measured': {'position_error_m': float('inf')}})
    assert row['measured']['position_error_m'] == 'inf'
    reloaded = json.loads(recorder.path.read_text().strip())
    assert reloaded['measured']['position_error_m'] == 'inf'


def test_read_rows_on_missing_file_returns_empty(tmp_path):
    assert AuditRecorder.read_rows(tmp_path / 'nothing.jsonl') == []
