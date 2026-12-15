"""Independently sampled monotonic and ROS clocks; no sleep or ROS dependencies."""
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest
from flexcell_skills.contracts.error_codes import ERR_STALE_WORLD
from flexcell_skills.contracts.observation_lease import (
    AgeFault,
    Observation,
    PickPermit,
    Reading,
    TaskClock,
    age_limit_ns,
    pose_age_ns,
)
from flexcell_skills.contracts.safety_gate import rejection_canonical_code, validate
from flexcell_skills.decision_policy import Decision


def world():
    return NS(header=NS(frame_id='world', stamp=NS(sec=100, nanosec=0)),
              source='SIMULATION_GROUND_TRUTH', schema_version='2.0',
              objects=[NS(name='a', available=True, pose_age_s=.01),
                       NS(name='b', available=True, pose_age_s=.04)])


def moment(host_ms, ros_ms=0):
    return Reading(host_ms * 10**6, 100 * 10**9 + ros_ms * 10**6)


def setup(*samples, reply=None):
    clock = TaskClock(Mock(side_effect=samples))
    obs = Observation.capture(reply or world(), 'obs', clock, clock.sample())
    return obs, clock


@pytest.mark.parametrize('bad', [True, False, -1, float('nan'), float('inf'), '',
                                  '0.0', 10**500, None])
def test_clocks_do_not_infer_unknown_values_as_fresh(bad):
    for convert in (age_limit_ns, pose_age_ns):
        with pytest.raises(AgeFault):
            convert(bad)


def test_one_nanosecond_is_the_smallest_positive_limit():
    assert age_limit_ns(0) == 0
    assert age_limit_ns(1.e-9) == pose_age_ns(1.e-9) == 1
    assert age_limit_ns(1.1e-9) == 1 and pose_age_ns(1.1e-9) == 2
    with pytest.raises(AgeFault):
        age_limit_ns(1.e-12)


@pytest.mark.parametrize('bad', [None, False, -0.01, float('nan'), float('inf'), '0.0'])
def test_policy_gate_rejects_missing_or_malformed_ages_only_when_enabled(bad):
    obj = {'name': 'a', 'available': True, 'pose_age_s': bad}
    w = {'world_state': {'objects': [obj], 'carry': {'engaged': False}}}
    goal = NS(assignments=[('a', 'z')])
    c = NS(allowed_actions=['PICK'], max_world_age_s=0.0)
    assert validate(Decision('PICK', 'a'), goal, w, c) == (True, None)
    c.max_world_age_s = 1.
    assert validate(Decision('PICK', 'a'), goal, w, c) == (False, 'world_stale')
    obj.pop('pose_age_s')
    assert validate(Decision('PICK', 'a'), goal, w, c) == (False, 'world_stale')
    assert rejection_canonical_code('world_stale:host_expired') == ERR_STALE_WORLD


@pytest.mark.parametrize('when', [0, 1, 2, 3])
@pytest.mark.parametrize('bad', [None, TimeoutError(), Reading(-1, 100), Reading(True, 100),
                                  Reading(0, 0), Reading(0, -1), Reading(0, .5)])
def test_unavailable_or_uninitialized_clocks_always_fail_closed(when, bad):
    samples = [moment(0)] * 4
    samples[when] = bad
    if when < 2:
        with pytest.raises(AgeFault):
            setup(*samples)
        return
    obs, clock = setup(*samples)
    permit = PickPermit(obs, 'obs', age_limit_ns(.5), clock)
    assert permit.decide() is (when == 3)
    assert not permit() and not permit.authorized
    assert permit.reason in ('clock_unavailable', 'invalid_clock')


@pytest.mark.parametrize('sec,ns', [
    (100, -1), (99, 10**9), (-1, 0), (0, 0), (2**31, 0), (True, 0),
    (100, False), (100, 0.), (100, None), (99, 999999999), (100, 1)])
def test_header_must_be_valid_and_within_request_and_receipt(sec, ns):
    w = world()
    w.header.stamp.sec, w.header.stamp.nanosec = sec, ns
    with pytest.raises(AgeFault):
        setup(moment(0), moment(1), reply=w)


@pytest.mark.parametrize('defect', ['no_stamp', 'no_age', 'nan_age', 'bad_name', 'duplicate_name',
                                     'bad_available', 'source', 'schema', 'frame', 'no_available'])
def test_reject_uninterpretable_source_data_before_json_rounding(defect):
    w = world()
    if defect == 'no_stamp':
        del w.header.stamp
    elif defect == 'no_age':
        del w.objects[1].pose_age_s
    elif defect == 'nan_age':
        w.objects[1].pose_age_s = float('nan')
    elif defect == 'bad_name':
        w.objects[0].name = ''
    elif defect == 'duplicate_name':
        w.objects[0].name = 'b'
    elif defect == 'bad_available':
        w.objects[0].available = 'true'
    elif defect == 'source':
        w.source = 'CAMERA'
    elif defect == 'schema':
        w.schema_version = '1'
    elif defect == 'frame':
        w.header.frame_id = 'camera'
    else:
        for obj in w.objects:
            obj.available = False
    with pytest.raises(AgeFault):
        setup(moment(0), moment(1), reply=w)


@pytest.mark.parametrize('late,reason', [
    (moment(461), 'host_expired'), (moment(450, 501), 'ros_expired'),
    (moment(399), 'monotonic_regressed'), (moment(430, -1), 'ros_regressed')])
def test_recheck_both_domains_after_a_fully_valid_policy_check(late, reason):
    obs, clock = setup(moment(0), moment(100), moment(400), late)
    permit = PickPermit(obs, 'obs', 500_000_000, clock)
    assert permit.decide()
    assert not permit() and permit.reason == reason
    assert not permit() and not permit.authorized


def test_bound_includes_entire_observation_and_oldest_passive_box_inclusive():
    obs, clock = setup(moment(0), moment(100), moment(420), moment(460, 500))
    permit = PickPermit(obs, 'obs', 500_000_000, clock)
    assert permit.decide() and permit() and permit.authorized
    assert permit.audit['after_policy']['host_bound_ns'] == 460_000_000
    assert permit.audit['before_send']['host_bound_ns'] == 500_000_000
    assert permit.audit['before_send']['ros_age_ns'] == 500_000_000
    assert not permit(), 'a second invocation cannot replay an old permit'


def test_single_use_and_evidence_binding():
    obs, clock = setup(moment(0), moment(10), moment(20))
    wrong = PickPermit(obs, 'other', 100_000_000, clock)
    assert not wrong.decide() and wrong.reason == 'observation_mismatch'
    no_first = PickPermit(obs, 'obs', 100_000_000, clock)
    assert not no_first() and no_first.reason == 'missing_policy_check'
    twice = PickPermit(obs, 'obs', 100_000_000, clock)
    assert twice.decide() and not twice.decide() and not twice()
