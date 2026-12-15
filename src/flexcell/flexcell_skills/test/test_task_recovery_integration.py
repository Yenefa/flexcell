"""Drive task + real transport against fake action peers; no node spin or actuation."""
import json
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest
from flexcell_interfaces.action import (
    Observe,
    PickObject,
    PlaceObject,
    RunComposite,
    RunDemo,
    RunPickPlace,
    VerifyObject,
)
from flexcell_skills.contracts.skill_transport import SkillTransport
from flexcell_skills.decision_policy import Decision, FSMPolicy
from flexcell_skills.jev_policy import JevPolicy
from flexcell_skills.resume_policy import ResumePolicy
from test_executor_integration import (
    _GoalHandle,
    _make_fsm,
    _pose,
    _ScriptedJevBackend,
    _world_state,
)
from test_skill_transport import Client, Clock, Future, Handle


def goal():
    request = RunPickPlace.Goal()
    request.object_name = 'target_box_a'
    request.motion_profile_id = 'demo_slow'
    request.place_pose.pose = _pose(.12, -.15)
    return _GoalHandle(request)


def terminal(ros_status, result):
    return Future(Handle(Future(NS(status=ros_status, result=result))))


def observe(evidence, *, bad=False, blocked=False):
    r = Observe.Result()
    r.world_state = _world_state()
    if blocked:
        r.world_state.objects[1].pose = _pose(.12, -.15)
    r.evidence_id = evidence
    r.status, r.outcome, r.error_code = (2, 1, 3) if bad else (1, 0, 0)
    return terminal(6 if bad else 4, r)


def pick(evidence, error=0):
    r = PickObject.Result()
    r.evidence_id = evidence
    r.grasp_attached = not error
    r.status, r.outcome, r.error_code = (2, 1, error) if error else (1, 0, 0)
    return terminal(6 if error else 4, r)


def place(evidence, error=0):
    r = PlaceObject.Result()
    r.evidence_id, r.released = evidence, not error
    r.status, r.outcome, r.error_code = (2, 1, error) if error else (1, 0, 0)
    r.object_pose_after = _pose(.12, -.15)
    return terminal(6 if error else 4, r)


def verify(evidence, mismatch=False):
    r = VerifyObject.Result()
    r.evidence_id, r.verified, r.has_measured_pose = evidence, not mismatch, True
    r.position_error_m = .12 if mismatch else .002
    r.measured_pose = _pose(.12 + r.position_error_m, -.15)
    r.status, r.outcome, r.error_code = (2, 1, 0) if mismatch else (1, 0, 0)
    return terminal(4, r)


def task(tmp_path):
    node = _make_fsm(str(tmp_path), None)
    del node._demo_call  # the real dispatch function, including SendGoal
    node._composite_dir = str(tmp_path / 'composite')
    node._skill_wait = 20.
    node._cli_observe = Client(observe('obs-1'), observe('obs-2'))
    node._cli_pick = Client(pick('pick-1', 23), pick('pick-2'))
    node._cli_place = Client(place('place-1'))
    node._cli_verify = Client(verify('verify-1'))
    clock, events, states = Clock(), [], []

    def record(state):
        assert node._admission.locked(), 'terminal state must not race the next owner'
        states.append(state)

    node._publish_task_state = record
    node._skill_transport = SkillTransport(events.append, clock=clock.monotonic, sleep=clock.sleep)
    node._carry_engaged_snapshot = Mock(return_value=(False, 'clear'))
    return node, events, states


def read_rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_real_jev_blind_retry_is_rejected_before_second_send(tmp_path):
    node, _, states = task(tmp_path)
    node._policy = JevPolicy(_ScriptedJevBackend(['PICK', 'PICK']))
    res = node._execute(goal())
    assert res.error_code == res.ERR_SAFETY_REJECTED
    assert len(node._cli_pick.goals) == len(node._cli_observe.goals) == 1
    assert not node._cli_place.goals and not node._cli_verify.goals
    assert states[-1] == 'IDLE'
    row = read_rows(tmp_path / 'decisions_it.jsonl')[-1]
    assert not row['dispatched'] and row['safety_rejection'] == 'recovery_reobserve_required'
    assert row['recovery']['trigger_evidence_id'] == 'pick-1'
    record = json.loads(next(tmp_path.glob('pick_place_v1_*.json')).read_text())
    assert record['steps'][-1]['executor_result']['post_condition'] == 'SAFETY_REJECTED'
    assert record['final_state']['safety']['rejected'] == 1


@pytest.mark.parametrize('error', [22, 23, 30])
def test_recovery_rebinds_evidence_without_movement_and_finishes_once(tmp_path, error):
    node, _, states = task(tmp_path)
    node._cli_pick = Client(pick('pick-1', error), pick('pick-2'))
    result = node._execute(goal())
    assert result.outcome == 0 and result.object_at_place
    assert len(node._cli_pick.goals) == len(node._cli_observe.goals) == 2
    assert all(g.refresh for g in node._cli_observe.goals)
    assert len(node._cli_place.goals) == len(node._cli_verify.goals) == 1
    assert states == ['BUSY', 'IDLE']
    rows = read_rows(tmp_path / 'decisions_it.jsonl')
    assert rows[1]['world_revision'] == rows[3]['world_revision'] == 7
    assert rows[3]['recovery']['trigger_evidence_id'] == 'pick-1'
    assert rows[3]['recovery']['refresh_evidence_id'] == rows[3]['observe_evidence_id'] == 'obs-2'
    assert rows[3]['recovery']['error_code'] == error
    run = read_rows(tmp_path / 'task_runs_it.jsonl')[0]
    assert [s['evidence_id'] for s in run['steps']] == [
        'obs-1', 'pick-1', 'obs-2', 'pick-2', 'place-1', 'verify-1']


def test_duplicate_observation_identity_cannot_authorize_a_second_pick(tmp_path):
    node, _, _ = task(tmp_path)
    node._cli_observe = Client(observe('same'), observe('same'))
    result = node._execute(goal())
    assert result.error_code == result.ERR_SAFETY_REJECTED
    assert 'recovery_reused_evidence' in result.detail
    assert len(node._cli_pick.goals) == 1


def test_spoofed_verify_reason_cannot_discard_new_destination_occupancy(tmp_path):
    class Mislabel(FSMPolicy):
        def decide(self, world, goal, constraints, history):
            if history and history[-1].action == 'PICK' and history[-1].outcome == 1:
                return Decision('OBSERVE', history[-1].target, reason_code='VERIFY_MISMATCH_RETRY')
            return super().decide(world, goal, constraints, history)

    node, _, _ = task(tmp_path)
    node._policy = Mislabel()
    node._cli_observe = Client(observe('obs-1'), observe('obs-2', blocked=True))
    result = node._execute(goal())
    assert result.error_code == result.ERR_SAFETY_REJECTED and 'destination_occupied' in result.detail
    assert len(node._cli_pick.goals) == 1 and not node._cli_place.goals


def test_failed_place_is_not_repeated_when_jev_asks_again(tmp_path):
    node, _, _ = task(tmp_path)
    node._cli_pick, node._cli_place = Client(pick('p')), Client(place('l', 25))
    node._policy = JevPolicy(_ScriptedJevBackend(['PICK', 'PLACE', 'PLACE']))
    result = node._execute(goal())
    assert result.error_code == result.ERR_SAFETY_REJECTED
    assert 'recovery_place_failed' in result.detail and len(node._cli_place.goals) == 1


@pytest.mark.parametrize('bad', [False, True])
def test_verify_refresh_receipt_is_not_silently_omitted(tmp_path, bad):
    node, _, _ = task(tmp_path)
    node._cli_pick = Client(pick('p'))
    node._cli_observe = Client(observe('o'), observe('o2', bad=bad))
    node._cli_verify = Client(verify('v', mismatch=True), verify('v2'))
    result = node._execute(goal())
    assert result.outcome == 0 and result.object_at_place
    assert len(node._cli_pick.goals) == 1 and len(node._cli_verify.goals) == 2
    run = read_rows(tmp_path / 'task_runs_it.jsonl')[0]
    step = run['steps'][-2]
    assert step['state'] == 'REOBSERVE_A' and step['evidence_id'] == 'o2'
    assert step['ok'] is not bad and step['error_code'] == (3 if bad else 0)


def test_unconfirmed_goal_blocks_both_native_tasks_and_composite_until_clear(tmp_path):
    node, events, states = task(tmp_path)
    terminal_reply = Future(NS(status=5), ready=False)
    late_handle = Handle(terminal_reply)
    accepted = Future(late_handle, ready=False)
    node._cli_pick = Client(accepted)
    failed = node._execute(goal())
    assert failed.error_code == failed.ERR_SKILL_FAILED and not failed.object_at_place
    assert node._has_pending_skill_goal() and 'IDLE' not in states
    held_episode = json.loads(next(tmp_path.glob('pick_place_v1_*.json')).read_text())
    assert held_episode['final_state']['transport_hold']['label'] == 'PICK_A(attempt=1)'
    assert node._execute(goal()).error_code == 41
    assert node._execute_demo(_GoalHandle(RunDemo.Goal())).error_code == 41
    outer = _GoalHandle(RunComposite.Goal())
    outer.goal_id = NS(uuid=[1] * 16)
    assert node._execute_composite(outer).error_code == 41
    assert len(node._cli_observe.goals) == len(node._cli_pick.goals) == 1
    assert not node._cli_place.goals and not node._cli_verify.goals
    accepted.ready = True
    with node._admission:
        node._poll_skill_quarantine()
    assert late_handle.cancels == 0
    node._poll_skill_quarantine()
    node._poll_skill_quarantine()
    assert late_handle.cancels == 1 and 'IDLE' not in states
    node._carry_engaged_snapshot.assert_not_called()
    terminal_reply.ready = True
    node._carry_engaged_snapshot.side_effect = [(True, 'held'), (None, 'lost'), (False, 'clear')]
    for expected in ('RESIDUAL_CARRY', 'RESIDUAL_UNKNOWN', 'IDLE'):
        node._poll_skill_quarantine()
        assert states[-1] == expected
    assert not node._has_pending_skill_goal()
    assert late_handle.cancels == 1 and len(node._cli_pick.goals) == 1
    assert all(e['run_id'] == held_episode['run_id'] for e in events)
    node._cli_pick = Client(pick('new-independent-pick'))
    assert node._execute(goal()).outcome == 0
    assert failed.outcome == 1  # late terminal never rewrites a failed task


def test_unresolved_verify_does_not_use_read_only_recovery_to_bypass_hold(tmp_path):
    node, _, states = task(tmp_path)
    node._cli_pick = Client(pick('p'))
    child = Handle(Future(ready=False))
    node._cli_verify = Client(Future(child))
    result = node._execute(goal())
    assert result.outcome == 1 and child.cancels == 1
    assert len(node._cli_observe.goals) == len(node._cli_verify.goals) == 1
    assert node._has_pending_skill_goal() and 'IDLE' not in states


def test_cancel_residual_holds_next_task_until_a_fresh_disengaged_snapshot(tmp_path):
    node, _, states = task(tmp_path)
    node._carry_engaged_snapshot.side_effect = [TimeoutError('lost'), (True, 'held'), (False, 'clear')]
    h = goal()
    h.cancel_requested = True
    result = node._execute(h)
    assert result.error_code == result.ERR_CANCELED and result.carry_state_unknown
    assert states[-1] == 'RESIDUAL_UNKNOWN'
    assert node._execute(goal()).error_code == 41 and not node._cli_observe.goals
    node._poll_skill_quarantine()
    assert states[-1] == 'RESIDUAL_CARRY'
    node._poll_skill_quarantine()
    assert states[-1] == 'IDLE'


def test_legacy_helper_and_native_dispatch_share_the_same_latch(tmp_path):
    node, _, _ = task(tmp_path)
    handle = Handle(Future(ready=False))
    client = Client(Future(handle))
    result, error = node._call_skill(client, PickObject.Goal(), 'PICK', [], {}, .1)
    assert result is None and 'cancel sent' in error
    result, error = node._demo_call(client, PickObject.Goal(), 'PICK_A', None, 0., .1)
    assert result is None and 'not dispatched' in error
    assert len(client.goals) == handle.cancels == 1


@pytest.mark.parametrize('state,label', [
    (True, 'RESIDUAL_CARRY'), (None, 'RESIDUAL_UNKNOWN'), (False, 'IDLE'),
])
def test_carrying_verify_is_stopped_before_send_and_failed_owner_is_reconciled(tmp_path, state, label):
    node, events, states = task(tmp_path)
    node._policy = JevPolicy(_ScriptedJevBackend(['PICK', 'VERIFY']))
    node._cli_pick = Client(pick('p'))
    node._carry_engaged_snapshot.side_effect = [(state, 'post failure'), (False, 'cleared')]
    failed = node._execute(goal())
    assert failed.error_code == failed.ERR_SAFETY_REJECTED
    assert not failed.object_at_place and 'verify_while_carrying' in failed.detail
    assert not node._cli_place.goals and not node._cli_verify.goals
    # Cancellation wire fields retain their documented, cancellation-only meaning.
    assert not failed.residual_carry and not failed.carry_state_unknown
    assert states[-1] == label
    assert node._has_pending_skill_goal() is (state is not False)
    if state is not False:
        assert events[-1]['label'] == 'FAILURE' and events[-1]['state'] == label
        assert node._execute(goal()).error_code == 41
        assert len(node._cli_pick.goals) == 1
        node._poll_skill_quarantine()
        assert states[-1] == 'IDLE' and not node._has_pending_skill_goal()


def test_failure_without_cancel_after_place_requires_a_clear_read(tmp_path):
    node, events, states = task(tmp_path)
    node._cli_pick, node._cli_place = Client(pick('p')), Client(place('l', 25))
    node._carry_engaged_snapshot.side_effect = [TimeoutError('unknown'), (False, 'clear')]
    result = node._execute(goal())
    assert result.outcome == 1 and 'carry state unknown after failure' in result.detail
    assert len(node._cli_place.goals) == 1 and not node._cli_verify.goals
    assert events[-1]['label'] == 'FAILURE'
    assert states[-1] == 'RESIDUAL_UNKNOWN'
    assert node._execute_demo(_GoalHandle(RunDemo.Goal())).error_code == 41
    node._poll_skill_quarantine()
    assert states[-1] == 'IDLE'


def test_failure_before_a_motion_or_engaged_observation_does_not_invent_a_hold(tmp_path):
    node, events, states = task(tmp_path)
    node._cli_observe = Client(observe('bad', bad=True))
    result = node._execute(goal())
    assert result.outcome == 1 and states[-1] == 'IDLE'
    assert not events and not node._cli_pick.goals
    node._carry_engaged_snapshot.assert_not_called()


def test_policy_cannot_clear_executor_carry_during_a_wait(tmp_path):
    class Mutator(FSMPolicy):
        mutated = False

        def decide(self, world, goal, constraints, history):
            if history and history[-1].action == 'PICK':
                if self.mutated:
                    return Decision('VERIFY', history[-1].target)
                self.mutated = True
                world.carry.engaged, world.carry.object_id = False, ''
                return Decision('WAIT', '')
            return super().decide(world, goal, constraints, history)

    node, _, _ = task(tmp_path)
    node._policy, node._cli_pick = Mutator(), Client(pick('p'))
    result = node._execute(goal())
    assert 'verify_while_carrying' in result.detail and not node._cli_verify.goals


def test_verify_refresh_cannot_discard_a_confirmed_engaged_snapshot(tmp_path):
    node, _, states = task(tmp_path)
    node._cli_pick = Client(pick('p'))
    node._cli_verify = Client(verify('v', mismatch=True), verify('should-not-run'))
    refresh = observe('o2')
    carry = refresh.value.replies[0].value.result.world_state.carry
    carry.engaged, carry.object_id = True, 'target_box_a'
    node._cli_observe = Client(observe('o'), refresh)
    node._carry_engaged_snapshot.return_value = True, 'held'
    result = node._execute(goal())
    assert result.error_code == result.ERR_SAFETY_REJECTED
    assert len(node._cli_verify.goals) == 1
    assert states[-1] == 'RESIDUAL_CARRY'


def test_resume_independently_verifies_without_motion_on_a_clear_arm(tmp_path):
    node, _, states = task(tmp_path)
    node._policy = ResumePolicy(FSMPolicy())
    initial = observe('o')
    initial.value.replies[0].value.result.world_state.objects[0].pose = _pose(.12, -.15)
    node._cli_observe = Client(initial)
    result = node._execute(goal())
    assert result.outcome == 0 and result.object_at_place
    assert not node._cli_pick.goals and not node._cli_place.goals
    assert len(node._cli_verify.goals) == 1 and states[-1] == 'IDLE'


@pytest.mark.parametrize('bad_flag', ['verified', 'has_measured_pose'])
def test_unmeasured_or_contradictory_resume_probe_cannot_trigger_repick(tmp_path, bad_flag):
    node, _, states = task(tmp_path)
    node._policy = ResumePolicy(FSMPolicy())
    initial = observe('o')
    initial.value.replies[0].value.result.world_state.objects[0].pose = _pose(.12, -.15)
    node._cli_observe = Client(initial, observe('must-not-run'))
    mismatch = verify('v', mismatch=True)
    result = mismatch.value.replies[0].value.result
    setattr(result, bad_flag, not getattr(result, bad_flag))
    node._cli_verify = Client(mismatch)
    failed = node._execute(goal())
    assert failed.error_code == failed.ERR_SKILL_FAILED
    assert 'inconsistent terminal' in failed.detail
    assert states[-1] != 'IDLE' and node._has_pending_skill_goal()
    assert len(node._cli_verify.goals) == len(node._cli_observe.goals) == 1
    assert not node._cli_pick.goals and not node._cli_place.goals
    node._poll_skill_quarantine()
    assert states[-1] == 'IDLE' and failed.outcome == 1
