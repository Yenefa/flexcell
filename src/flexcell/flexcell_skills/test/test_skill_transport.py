"""Lost acknowledgments, status mismatches and late cancellation, without ROS."""
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest
from flexcell_skills.contracts.action_result import AcceptedGoalResult
from flexcell_skills.contracts.skill_transport import SkillTransport, consistent_result


class Clock:
    def __init__(self):
        self.now = 0.

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Future:
    def __init__(self, value=None, ready=True):
        self.value, self.ready = value, ready

    def done(self):
        return self.ready

    def result(self):
        assert self.ready
        if isinstance(self.value, Exception):
            raise self.value
        return self.value


class Handle:
    def __init__(self, *replies, accepted=True, fail_cancel=False):
        self.replies = replies
        self.accepted = accepted
        self.reads = self.cancels = 0
        self.fail_cancel = fail_cancel

    def get_result_async(self):
        self.reads += 1
        reply = self.replies[min(self.reads, len(self.replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply

    def cancel_goal_async(self):
        self.cancels += 1
        if self.fail_cancel:
            raise RuntimeError('no confirmation')


class Client:
    def __init__(self, *sends, available=True):
        self.sends = sends
        self.goals = []
        self.available = available

    def wait_for_server(self, timeout_sec):
        return self.available

    def send_goal_async(self, goal):
        self.goals.append(goal)
        send = self.sends[len(self.goals) - 1]
        if isinstance(send, Exception):
            raise send
        return send


def reply(status=4, outcome=0, error=0, skill_status=1, *, verify=False, evidence='e'):
    result = NS(outcome=outcome, error_code=error, status=skill_status, evidence_id=evidence,
                OUTCOME_FAILED=2 if verify else 1, OUTCOME_CANCELED=3 if verify else 2)
    if verify:
        result.OUTCOME_MISMATCH = 1
        result.has_measured_pose = outcome in (0, 1)
        result.verified = outcome == 0
    return NS(status=status, result=result)


@pytest.fixture
def rig():
    clock = Clock()
    events = []
    transport = SkillTransport(events.append, clock=clock.monotonic, sleep=clock.sleep)
    return transport, clock, events


@pytest.mark.parametrize('response', [
    reply(), reply(5, 2, 32, 4), reply(6, 1, 23, 2), reply(6, 1, 30, 2),
    reply(4, 1, 0, 2, verify=True), reply(5, 3, 32, 4, verify=True),
    reply(6, 2, 21, 2, verify=True)])
def test_valid_terminal_response_including_honest_verify_mismatch(rig, response):
    transport, _, events = rig
    client = Client(Future(Handle(Future(response))))
    assert transport.call(client, 'goal', 'skill', 1.) == (response.result, None)
    assert client.goals == ['goal'] and not transport.pending and not events


@pytest.mark.parametrize('response', [
    reply(6), reply(5), reply(4, 1, 23, 2), reply(6, 1, 0, 2),
    reply(5, 2, 23, 4), reply(5, 2, 32, 0), reply(6, 1, 32, 2),
    reply(4, 1, 22, 2, verify=True), reply(4, 0, 22, 1),
    reply(4, 0, 0, 0), reply(outcome=False), reply(outcome=255),
    reply(evidence=''), reply(evidence='  '), reply(evidence=None)])
def test_phantom_or_contradictory_payload_cannot_reach_the_policy(rig, response):
    transport, _, _ = rig
    assert not consistent_result(response)
    handle = Handle(Future(response))
    client = Client(Future(handle))
    result, error = transport.call(client, 'g', 'PICK', 1.)
    assert result is None and 'inconsistent terminal' in error
    assert transport.pending and handle.cancels == 0
    assert transport.poll(lambda: False)


@pytest.mark.parametrize('status', [0, 1, 2, 3, 4., None, 99])
def test_unknown_status_must_not_be_used_or_polled_as_a_terminal(rig, status):
    transport, _, events = rig
    assert not consistent_result(reply(status))
    handle = Handle(Future(reply(status)))
    client = Client(Future(handle))
    assert transport.call(client, 'g', 'PICK', 1.)[0] is None
    snapshot = Mock(return_value=False)
    assert not transport.poll(snapshot)
    assert not transport.poll(snapshot)
    snapshot.assert_not_called()
    assert handle.cancels == 1 and transport.pending
    assert events[-1]['event'] == 'late_goal_cleanup_unconfirmed'


@pytest.mark.parametrize('value', [None, NS(accepted=None), RuntimeError('acceptance lost')])
def test_missing_or_malformed_acceptance_is_not_a_rejection(rig, value):
    transport, _, _ = rig
    client = Client(Future(value))
    assert transport.call(client, 'g', 'PICK', 1.)[0] is None
    assert not transport.poll(lambda: False) and transport.pending
    assert 'not dispatched' in transport.call(client, 'second', 'PICK', 1.)[1]
    assert client.goals == ['g']


def test_uncertain_send_without_future_never_unblocks_on_carry_alone(rig):
    transport, _, _ = rig
    client = Client(RuntimeError('publish failed'))
    result, error = transport.call(client, 'g', 'PLACE', 1.)
    assert result is None and 'unconfirmed' in error
    assert not transport.poll(lambda: False)
    assert transport.pending


def test_unavailable_server_and_explicit_rejection_have_no_outstanding_goal(rig):
    transport, _, _ = rig
    unavailable = Client(available=False)
    assert transport.call(unavailable, 'g', 'PICK', 1.) == (None, 'PICK skill server unavailable')
    assert not unavailable.goals and not transport.pending
    rejected = Client(Future(Handle(accepted=False)))
    assert transport.call(rejected, 'g', 'PICK', 1.) == (None, 'PICK goal rejected')
    assert rejected.goals == ['g'] and not transport.pending


def test_cancel_before_or_during_server_wait_cannot_send(rig):
    transport, _, _ = rig
    client = Client()
    for answers in ((True,), (False, True)):
        check = iter(answers)
        _, error = transport.call(client, 'g', 'PICK', 1., canceled=lambda check=check: next(check))
        assert 'canceled before dispatch' in error
    assert not client.goals and not transport.pending


@pytest.mark.parametrize('deadline', [float('nan'), float('inf'), -.1, 0, True, None])
def test_invalid_deadline_refused_before_any_send(rig, deadline):
    transport, _, _ = rig
    client = Client()
    _, error = transport.call(client, 'g', 'PICK', deadline)
    assert 'invalid' in error and not client.goals and not transport.pending


def test_late_acceptance_cancels_original_handle_then_confirms_carry(rig):
    transport, clock, events = rig
    terminal = Future(reply(5, 2, 32, 4), ready=False)
    handle = Handle(terminal)
    accepted = Future(handle, ready=False)
    client = Client(accepted)
    _, error = transport.call(client, 'first', 'PICK', 1., run_id='first-run')
    assert 'acceptance unknown' in error and clock.now >= 15.
    assert not transport.poll(lambda: False) and handle.cancels == 0
    accepted.ready = True
    assert not transport.poll(lambda: False) and handle.cancels == 1
    assert not transport.poll(lambda: False) and handle.cancels == 1
    assert 'not dispatched' in transport.call(client, 'other', 'PLACE', 1., run_id='new-run')[1]
    assert client.goals == ['first']
    terminal.ready = True
    for value, state in ((True, 'RESIDUAL_CARRY'), (None, 'RESIDUAL_UNKNOWN'), (0, 'RESIDUAL_UNKNOWN')):
        assert not transport.poll(lambda value=value: value)
        assert transport.state == state
    assert not transport.poll(Mock(side_effect=TimeoutError))
    assert transport.poll(lambda: False)
    assert not transport.poll(lambda: False) and not transport.pending
    assert transport.state == 'IDLE' and handle.cancels == 1
    assert all(e['run_id'] == 'first-run' and e['label'] == 'PICK' for e in events)
    assert [e['event'] for e in events] == [
        'skill_held', 'late_goal_cancel_sent', 'late_goal_terminal',
        'carry_held', 'carry_held', 'skill_hold_cleared']


def test_late_rejection_still_needs_a_clear_carry_snapshot(rig):
    transport, _, _ = rig
    accepted = Future(Handle(accepted=False), ready=False)
    transport.call(Client(accepted), 'g', 'PLACE', 1.)
    accepted.ready = True
    assert not transport.poll(lambda: True)
    assert transport.poll(lambda: False)
    assert accepted.value.cancels == 0


def test_timeout_cancel_does_not_send_again_and_late_reads_are_bounded(rig):
    transport, clock, _ = rig
    terminal = Future(reply(5, 2, 32, 4), ready=False)
    handle = Handle(terminal)
    client = Client(Future(handle))
    result, error = transport.call(client, 'g', 'PICK', .1)
    assert result is None and error == 'PICK result timeout (cancel sent)'
    for _ in range(1000):
        clock.now += 6.
        assert not transport.poll(lambda: False)
    assert handle.reads == 32 and handle.cancels == 1 and client.goals == ['g']
    terminal.ready = True
    assert transport.poll(lambda: False)


def test_cancel_during_pending_send_and_stop_confirmation_timeout(rig):
    transport, clock, _ = rig
    accepted = Future(Handle(accepted=False), ready=False)
    transport.call(Client(accepted), 'g', 'PICK', 5., canceled=lambda: clock.now > .02)
    assert clock.now < 1. and transport.pending
    accepted.ready = True
    assert transport.poll(lambda: False)
    terminal = Future(reply(5, 2, 32, 4), ready=False)
    handle = Handle(terminal)
    _, error = transport.call(Client(Future(handle)), 'next', 'PICK', 5.,
                              canceled=lambda: clock.now > .15)
    assert error == 'PICK canceled: stop confirmation timeout'
    assert transport.pending and handle.cancels == 1
    transport.hold_carry('next-run', True)
    snapshot = Mock(return_value=False)
    assert not transport.poll(snapshot)
    snapshot.assert_not_called()
    terminal.ready = True
    assert transport.poll(snapshot)
    assert handle.cancels == 1


def test_confirmed_cancel_is_returned_once_without_creating_a_pending_read(rig):
    transport, clock, _ = rig
    terminal = Future(reply(5, 2, 32, 4), ready=False)
    handle = Handle(terminal)
    handle.cancel_goal_async = Mock(side_effect=lambda: setattr(terminal, 'ready', True))
    result, err = transport.call(Client(Future(handle)), 'g', 'PICK', 5.,
                                 canceled=lambda: clock.now > .1)
    assert result is terminal.value.result and err is None and not transport.pending
    handle.cancel_goal_async.assert_called_once()


def test_get_result_and_cancel_errors_do_not_unlock_or_resend(rig):
    transport, _, _ = rig
    reply_after = Future(reply(5, 2, 32, 4), ready=False)
    first = Handle(RuntimeError('GetResult failed'), reply_after)
    assert transport.call(Client(Future(first)), 'g', 'PICK', 1.)[0] is None
    assert transport.pending and first.cancels == 1
    reply_after.ready = True
    assert transport.poll(lambda: False)
    lost = Future(reply(), ready=False)
    second = Handle(lost, fail_cancel=True)
    assert transport.call(Client(Future(second)), 'g', 'PICK', .1)[0] is None
    assert not transport.poll(lambda: False)
    lost.ready = True
    assert transport.poll(lambda: False)
    assert second.cancels == 1


def test_missing_payload_or_broken_logger_does_not_clear_latch():
    clock = Clock()
    transport = SkillTransport(Mock(side_effect=OSError), clock=clock.monotonic, sleep=clock.sleep)
    client = Client(Future(Handle(Future(NS(status=4)))))
    assert transport.call(client, 'g', 'PICK', 1.)[0] is None
    assert transport.pending and transport.snapshot()['logging_failed']
    assert transport.poll(lambda: False)


def test_confirmed_residual_carry_requires_a_fresh_clear_snapshot(rig):
    transport, _, _ = rig
    transport.hold_carry('canceled-run', None)
    assert transport.state == 'RESIDUAL_UNKNOWN'
    assert not transport.poll(lambda: True) and transport.state == 'RESIDUAL_CARRY'
    assert transport.poll(lambda: False)


@pytest.mark.parametrize('limit', [0, -1, True, 1.5])
def test_result_request_limit_is_positive_integer(limit):
    with pytest.raises(ValueError, match='positive integer'):
        AcceptedGoalResult(Handle(), max_reads=limit)


@pytest.mark.parametrize('key,bad', [
    ('has_measured_pose', None), ('has_measured_pose', False), ('has_measured_pose', 1),
    ('verified', None), ('verified', True), ('verified', 0)])
def test_mismatch_is_not_a_default_missing_or_contradictory_observation(rig, key, bad):
    transport, _, _ = rig
    response = reply(4, 1, 0, 2, verify=True)
    if bad is None:
        delattr(response.result, key)
    else:
        setattr(response.result, key, bad)
    assert not consistent_result(response)
    result, error = transport.call(Client(Future(Handle(Future(response)))), 'v', 'VERIFY', 1.)
    assert result is None and 'inconsistent terminal' in error
    assert transport.pending
