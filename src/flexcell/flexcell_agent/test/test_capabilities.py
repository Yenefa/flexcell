"""Capability registry contract tests (docs/evolution/ARCHITECTURE.md 3.1)."""

import math

import pytest

from flexcell_agent import capabilities as caps


def test_catalog_contains_the_contract_capabilities():
    assert set(caps.names()) == {'observe', 'pick', 'place', 'verify_at', 'move_ee'}
    assert caps.CATALOG['observe'].action == 'Observe'
    assert caps.CATALOG['pick'].action == 'PickObject'
    assert caps.CATALOG['place'].action == 'PlaceObject'
    assert caps.CATALOG['verify_at'].action == 'VerifyObject'
    assert caps.CATALOG['move_ee'].action == 'MoveToPose'


def test_safety_classes_match_the_contract():
    assert caps.MOTION_CAPABILITIES == ('move_ee', 'pick', 'place')
    assert caps.SENSING_CAPABILITIES == ('observe', 'verify_at')
    assert caps.is_motion('pick') and not caps.is_motion('observe')


def test_postconditions_are_the_declared_semantic_names():
    assert caps.CATALOG['observe'].postconditions == ('world_fresh',)
    assert caps.CATALOG['pick'].postconditions == ('object_carried',)
    assert set(caps.CATALOG['place'].postconditions) == {'object_released', 'object_at_zone'}
    assert caps.CATALOG['move_ee'].postconditions == ('pose_reached',)


def test_unknown_capability_is_rejected_with_its_own_code():
    with pytest.raises(caps.ParamError) as excinfo:
        caps.spec_for('teleport')
    assert excinfo.value.code == caps.ERR_BROKER_INVALID_CAPABILITY
    assert 'teleport' in str(excinfo.value)


def test_validate_fills_defaults_and_normalises_numbers():
    resolved = caps.validate_params(caps.CATALOG['pick'], {'object_name': 'target_box_a'})
    assert resolved == {'object_name': 'target_box_a', 'deadline_ms': 0}
    resolved = caps.validate_params(caps.CATALOG['pick'],
                                    {'object_name': 'target_box_a', 'deadline_ms': 500.0})
    assert resolved['deadline_ms'] == 500 and isinstance(resolved['deadline_ms'], int)
    resolved = caps.validate_params(
        caps.CATALOG['move_ee'],
        {'x': 0.2, 'y': 0.0, 'z': 0.25, 'qx': 0.0, 'qy': 0.0, 'qz': 0.0, 'qw': 1.0})
    assert resolved['x'] == 0.2 and resolved['profile'] == 'demo_slow'


def test_validate_rejects_an_unknown_parameter():
    with pytest.raises(caps.ParamError) as excinfo:
        caps.validate_params(caps.CATALOG['place'],
                             {'object_name': 'a', 'zone': 'zone_1', 'speed': 9})
    assert excinfo.value.param == 'speed'


def test_validate_rejects_a_missing_required_parameter():
    with pytest.raises(caps.ParamError) as excinfo:
        caps.validate_params(caps.CATALOG['place'], {'zone': 'zone_1'})
    assert excinfo.value.param == 'object_name'


def test_validate_rejects_a_wrong_type():
    with pytest.raises(caps.ParamError):
        caps.validate_params(caps.CATALOG['pick'], {'object_name': 17})
    with pytest.raises(caps.ParamError):
        caps.validate_params(caps.CATALOG['place'], {'object_name': 'a', 'zone': ['zone_1']})


def test_validate_rejects_out_of_range_and_non_finite_values():
    with pytest.raises(caps.ParamError):
        caps.validate_params(caps.CATALOG['pick'],
                             {'object_name': 'a', 'deadline_ms': 10 ** 9})
    with pytest.raises(caps.ParamError):
        caps.validate_params(
            caps.CATALOG['move_ee'],
            {'x': math.inf, 'y': 0.0, 'z': 0.25, 'qx': 0.0, 'qy': 0.0, 'qz': 0.0, 'qw': 1.0})


def test_validate_rejects_a_profile_outside_the_whitelist():
    with pytest.raises(caps.ParamError):
        caps.validate_params(
            caps.CATALOG['move_ee'],
            {'x': 0.2, 'y': 0.0, 'z': 0.25, 'qx': 0.0, 'qy': 0.0, 'qz': 0.0,
             'qw': 1.0, 'profile': 'turbo'})


def test_capability_result_rejects_an_unknown_status():
    with pytest.raises(ValueError):
        caps.CapabilityResult(ok=True, status='MAYBE')


def test_capability_result_to_dict_is_json_safe():
    result = caps.CapabilityResult(ok=True, status=caps.STATUS_EXECUTED,
                                   data={'pose': (1.0, 2.0)}, evidence_id='e1',
                                   elapsed_s=0.25)
    payload = result.to_dict()
    assert payload['ok'] is True
    assert payload['data']['pose'] == [1.0, 2.0]
    assert payload['elapsed_s'] == 0.25


def test_param_spec_rejects_an_unknown_kind():
    with pytest.raises(ValueError):
        caps.ParamSpec(name='x', kind='quaternion')


def test_describe_catalog_lists_every_capability():
    text = caps.describe_catalog()
    for name in caps.names():
        assert name in text
