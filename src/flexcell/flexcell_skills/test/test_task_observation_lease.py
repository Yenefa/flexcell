"""Use actual task and transport code with deterministic clocks and fake peers."""
from unittest.mock import Mock

import pytest
from flexcell_interfaces.action import VerifyObject
from flexcell_skills.contracts.observation_lease import Reading
from flexcell_skills.decision_policy import FSMPolicy
from flexcell_skills.resume_policy import ResumePolicy
from test_executor_integration import _pose
from test_skill_transport import Client
from test_task_recovery_integration import (
    goal,
    observe,
    pick,
    read_rows,
    task,
    terminal,
    verify,
)


class Clocks:
    def __init__(self):
        self.host_ms = self.ros_ms = 0

    def read(self):
        return Reading(self.host_ms * 10**6, 100 * 10**9 + self.ros_ms * 10**6)


def observed(key, *, at_goal=False, sec=100, ns=0, age=.04):
    f = observe(key)
    ws = f.value.replies[0].value.result.world_state
    ws.header.stamp.sec, ws.header.stamp.nanosec = sec, ns
    ws.objects[1].pose_age_s = age
    if at_goal:
        ws.objects[0].pose = _pose(.12, -.15)
    return f


def rig(tmp_path):
    node, _, states = task(tmp_path)
    node._max_world_age_s = .5
    clocks = Clocks()
    node._observation_clock = clocks.read
    node._cli_observe = Client(observed('o1'), observed('o2'))
    node._cli_pick = Client(pick('p'))
    return node, clocks, states


class DelayPolicy(FSMPolicy):
    def __init__(self, clocks, ms):
        self.clocks = clocks
        self.ms = ms

    def decide(self, *args):
        decision = super().decide(*args)
        if decision.action == 'PICK':
            self.clocks.host_ms += self.ms
        return decision


def test_disabled_compatibility_ignores_legacy_zero_headers_and_needs_no_clock(tmp_path):
    node, _, _ = rig(tmp_path)
    node._max_world_age_s = 0.
    node._observation_clock = Mock(side_effect=AssertionError('disabled'))
    node._cli_observe = Client(observe('old'))
    assert node._execute(goal()).outcome == 0
    node._observation_clock.assert_not_called()
    assert all('age_guard' not in row for row in read_rows(tmp_path / 'decisions_it.jsonl'))


@pytest.mark.parametrize('phase', ['observe', 'policy', 'discovery', 'ros_fast', 'ros_back'])
def test_expiration_after_slow_model_or_discovery_never_becomes_a_pick(tmp_path, phase):
    node, clocks, states = rig(tmp_path)

    def wait_observe(timeout_sec):
        clocks.host_ms += 461
        return True

    def wait_pick(timeout_sec):
        if phase == 'ros_fast':
            clocks.ros_ms += 501
        elif phase == 'ros_back':
            clocks.ros_ms -= 1
        else:
            clocks.host_ms += 461
        return True

    if phase == 'observe':
        node._cli_observe.wait_for_server = wait_observe
    if phase == 'policy':
        node._policy = DelayPolicy(clocks, 461)
    node._cli_pick.wait_for_server = Mock(side_effect=wait_pick)
    failed = node._execute(goal())
    assert failed.error_code == failed.ERR_SAFETY_REJECTED
    assert not node._cli_pick.goals and not node._cli_place.goals
    assert states[-1] == 'IDLE' and not node._has_pending_skill_goal()
    node._carry_engaged_snapshot.assert_not_called()
    before_discovery = phase in ('observe', 'policy')
    assert node._cli_pick.wait_for_server.call_count == int(not before_discovery)
    rows = read_rows(tmp_path / 'decisions_it.jsonl')
    assert [r['action'] for r in rows] == ['OBSERVE', 'PICK']
    assert not rows[-1]['dispatched']
    reason = {'ros_fast': 'ros_expired', 'ros_back': 'ros_regressed'}.get(phase, 'host_expired')
    assert rows[-1]['safety_rejection'] == 'world_stale:' + reason
    audit = rows[-1]['age_guard']
    assert ('before_send' in audit) == (not before_discovery and phase != 'ros_back')
    assert audit['reason'] == reason
    run = read_rows(tmp_path / 'task_runs_it.jsonl')[0]
    assert run['safety'] == {'evaluated': 2, 'rejected': 1, 'invalid_per_1000': 500.}
    assert [s['skill'] for s in run['steps']] == ['observe']


def test_partial_wait_and_partial_policy_delay_share_the_same_lease(tmp_path):
    node, clocks, _ = rig(tmp_path)
    node._policy = DelayPolicy(clocks, 250)

    def wait_pick(timeout_sec):
        clocks.host_ms += 211
        return True

    node._cli_pick.wait_for_server = wait_pick
    assert node._execute(goal()).error_code == 53
    a = read_rows(tmp_path / 'decisions_it.jsonl')[-1]['age_guard']
    assert a['after_policy']['host_bound_ns'] == 290_000_000
    assert a['before_send']['host_bound_ns'] == 501_000_000
    assert not node._cli_pick.goals


def test_full_task_rebinds_lease_on_recovery_and_spends_each_permit_once(tmp_path):
    node, clocks, _ = rig(tmp_path)
    node._policy = DelayPolicy(clocks, 460)
    node._cli_pick = Client(pick('p', 23), pick('retry'))
    assert node._execute(goal()).outcome == 0
    rows = [r for r in read_rows(tmp_path / 'decisions_it.jsonl') if r['action'] == 'PICK']
    assert len(rows) == len(node._cli_pick.goals) == 2
    assert clocks.host_ms == 920
    for idx, entry in enumerate(rows):
        assert entry['dispatched']
        age = entry['age_guard']
        assert age['observation']['evidence_id'] == ['o1', 'o2'][idx]
        assert age['before_send']['host_bound_ns'] == 500_000_000


def test_slow_retry_rejected_after_same_revision_refresh(tmp_path):
    node, clocks, _ = rig(tmp_path)
    node._cli_pick = Client(pick('p', 23), pick('forbidden'))

    def wait_pick(timeout_sec):
        if node._cli_pick.goals:
            clocks.host_ms += 461
        return True

    node._cli_pick.wait_for_server = wait_pick
    failed = node._execute(goal())
    assert failed.error_code == 53
    assert len(node._cli_observe.goals) == 2 and len(node._cli_pick.goals) == 1
    row = read_rows(tmp_path / 'decisions_it.jsonl')[-1]
    assert row['age_guard']['reason'] == 'host_expired'
    assert row['recovery']['refresh_evidence_id'] == row['age_guard']['observation']['evidence_id'] == 'o2'
    assert not row['dispatched']


@pytest.mark.parametrize('sec,ns,age', [(0, 0, .04), (100, 1, .04), (99, 0, .04),
                                        (100, 0, -1.), (100, 0, -.1e-9)])
def test_zero_previous_future_stamp_or_negative_age_is_not_usable(tmp_path, sec, ns, age):
    node, _, _ = rig(tmp_path)
    node._cli_observe = Client(observed('o', sec=sec, ns=ns, age=age))
    failed = node._execute(goal())
    assert failed.error_code == failed.ERR_SKILL_CONTRACT_VIOLATION
    assert 'invalid observation lease' in failed.detail
    assert not node._cli_pick.goals and not node._cli_verify.goals


def test_evidence_and_revision_alone_do_not_prove_time(tmp_path):
    node, clocks, _ = rig(tmp_path)
    node._cli_pick = Client(pick('p', 23), pick('forbidden'))

    def wait_observe(timeout_sec):
        if node._cli_observe.goals:
            clocks.ros_ms -= 100
        return True

    node._cli_observe.wait_for_server = wait_observe
    result = node._execute(goal())
    assert result.error_code == 52 and 'ros_regressed' in result.detail
    assert len(node._cli_pick.goals) == 1


@pytest.mark.parametrize('other', ['clear', 'mismatch', 'late', 'verify_failure'])
def test_resume_is_measurement_first_and_a_failed_measurement_never_grants_a_pick(tmp_path, other):
    node, clocks, _ = rig(tmp_path)
    node._policy = ResumePolicy(DelayPolicy(clocks, 461 if other == 'late' else 0))
    node._cli_observe = Client(observed('o', at_goal=True), observed('refreshed'))
    if other == 'verify_failure':
        # Typed VERIFY failure, not a mismatch with a valid measurement.
        failed = VerifyObject.Result()
        failed.status, failed.outcome, failed.error_code = 2, 2, 21
        failed.evidence_id = 'failed-probe'
        node._cli_verify = Client(terminal(6, failed))
    elif other != 'clear':
        node._cli_verify = Client(verify('mismatch', mismatch=True), verify('v2'))
    result = node._execute(goal())
    assert result.outcome == int(other in ('late', 'verify_failure'))
    assert len(node._cli_pick.goals) == int(other == 'mismatch')
    assert len(node._cli_place.goals) == int(other == 'mismatch')
    assert len(node._cli_verify.goals) == 1 + int(other == 'mismatch')
    rows = read_rows(tmp_path / 'decisions_it.jsonl')
    assert [row['action'] for row in rows[:2]] == ['OBSERVE', 'VERIFY']
    if other == 'verify_failure':
        assert result.error_code == 53 and 'recovery_reverify_required' in result.detail
    if other == 'mismatch':
        assert rows[3]['age_guard']['observation']['evidence_id'] == 'refreshed'
        assert rows[3]['recovery']['resume_probe'] is True


def test_invalid_launch_bound_never_degrades_into_disabled_guard(tmp_path):
    node, _, _ = rig(tmp_path)
    node._max_world_age_s = float('nan')
    result = node._execute(goal())
    assert result.outcome == 1 and 'invalid_age_limit' in result.detail
    assert not node._cli_observe.goals and not node._cli_pick.goals


def test_service_unavailable_is_not_an_age_fault_or_an_ambiguous_send(tmp_path):
    node, _, _ = rig(tmp_path)
    node._cli_pick.available = False
    failed = node._execute(goal())
    assert failed.outcome == 1 and not node._cli_pick.goals
    row = read_rows(tmp_path / 'decisions_it.jsonl')[1]
    assert row['safety_rejection'] is None and not row['dispatched']
    assert 'before_send' not in row['age_guard']
    assert not node._has_pending_skill_goal()
    node._carry_engaged_snapshot.assert_not_called()


def test_elapsed_motion_does_not_strand_a_payload_by_expiring_its_placement(tmp_path):
    node, clocks, states = rig(tmp_path)
    send_first = node._cli_pick.send_goal_async

    def motion_finished(g):
        response = send_first(g)
        clocks.host_ms += 10_000
        clocks.ros_ms += 9_000
        return response

    node._cli_pick.send_goal_async = motion_finished
    result = node._execute(goal())
    assert result.outcome == 0 and result.object_at_place
    assert len(node._cli_place.goals) == len(node._cli_verify.goals) == 1
    assert states[-1] == 'IDLE'


def test_discovery_that_raises_cannot_be_logged_as_a_sent_grasp(tmp_path):
    node, _, states = rig(tmp_path)
    node._cli_pick.wait_for_server = Mock(side_effect=TimeoutError('discovery'))
    result = node._execute(goal())
    assert result.outcome == 1 and not node._cli_pick.goals
    row = read_rows(tmp_path / 'decisions_it.jsonl')[-1]
    assert not row['dispatched'] and row['safety_rejection'] is None
    assert 'before_send' not in row['age_guard']
    assert not node._has_pending_skill_goal() and states[-1] == 'IDLE'
