"""One SendGoal, bounded reads, and task-level isolation after uncertain results.

This module is independent of ROS imports. The caller must hold its arm
admission lock for call(), hold_carry() and poll(). A canceled goal being
*requested* to stop is not a terminal result. After a lost reply retain the
original future/handle, cancel at most once, and wait for that goal to end.
A new task additionally requires a fresh disengaged carry snapshot. Neither
condition is proof of a physically stationary robot or a return to home.
"""

import math
import time

from flexcell_skills.contracts.action_result import AcceptedGoalResult
from flexcell_skills.contracts.error_codes import (
    ERR_CANCELED,
    STATUS_CANCELED,
    STATUS_FAILURE,
    STATUS_SUCCESS,
)
from flexcell_skills.contracts.goal_response import LateGoalCleanup

# action_msgs/GoalStatus. Verify mismatch is a successfully executed
# measurement, NOT a successful placement; see verify_server.finish().
_SUCCEEDED, _CANCELED, _ABORTED = 4, 5, 6


def consistent_result(response):
    """Do not interpret a default or contradictory Result as skill evidence."""
    if type(response.status) is not int:
        return False
    r = response.result
    if any(type(v) is not int for v in (r.status, r.outcome, r.error_code)):
        return False
    if not isinstance(r.evidence_id, str) or not r.evidence_id.strip():
        return False
    if r.outcome == 0:
        expected = (_SUCCEEDED, STATUS_SUCCESS)
        valid_code = r.error_code == 0
    elif r.outcome == getattr(r, 'OUTCOME_MISMATCH', None):
        expected = (_SUCCEEDED, STATUS_FAILURE)
        # Only a measured mismatch may cause a failed Resume probe to
        # reopen a first grasp. Missing evidence is not a mismatch.
        valid_code = (r.error_code == 0 and getattr(r, 'has_measured_pose', None) is True
                      and getattr(r, 'verified', None) is False)
    elif r.outcome == r.OUTCOME_CANCELED:
        expected = (_CANCELED, STATUS_CANCELED)
        valid_code = r.error_code == ERR_CANCELED
    elif r.outcome == r.OUTCOME_FAILED:
        expected = (_ABORTED, STATUS_FAILURE)
        valid_code = r.error_code not in (0, ERR_CANCELED)
    else:
        return False
    return valid_code and (response.status, r.status) == expected


class SkillTransport:
    """Single outstanding skill. No SendGoal replay and no automatic motion."""

    def __init__(self, emit=None, *, clock=None, sleep=None):
        self._write = emit
        self._now = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._cleanup = None
        self._unowned = False
        self.pending = False
        self.state = 'IDLE'
        self.run_id = self.label = self.reason = ''
        self.logging_failed = False

    def _emit(self, event, **fields):
        if self._write is not None:
            try:
                self._write(dict(run_id=self.run_id, label=self.label,
                                 event=event, **fields))
            except Exception:  # noqa: BLE001 -- a non-authoritative diagnostics sink
                # Never lose the latch or send a second cancel because a
                # diagnostics sink raised. The task record exposes the failure.
                self.logging_failed = True

    def snapshot(self):
        return {'run_id': self.run_id, 'label': self.label, 'state': self.state,
                'reason': self.reason, 'logging_failed': self.logging_failed}

    def _hold(self, reason, cleanup=None, *, unowned=False):
        self.pending, self.state, self.reason = True, 'BUSY', reason
        self._cleanup, self._unowned = cleanup, unowned
        self._emit('skill_held', reason=reason)
        # If a goal was accepted, request cancellation now, not on the next
        # admission or timer tick. after_cancel() does not cancel twice.
        if cleanup is not None:
            cleanup.poll()
        return None, f'{self.label} {reason}'

    def hold_carry(self, run_id, engaged, *, label='CANCEL'):
        """Extend (never replace) any hold after a cancellation or failure."""
        if not self.pending:
            self.run_id, self.label = run_id, label
            self._hold('carry not confirmed clear')
        self.state = 'RESIDUAL_CARRY' if engaged is True else 'RESIDUAL_UNKNOWN'
        self._emit('carry_held', state=self.state)

    def poll(self, carry_snapshot):
        """Return True only on transition from blocked to reusable transport."""
        if not self.pending or self._unowned:
            return False
        if self._cleanup is not None and not self._cleanup.poll():
            return False
        try:
            engaged = carry_snapshot()
        except Exception:  # noqa: BLE001 -- a failed snapshot is not a clear arm
            engaged = None
        if engaged is not False:  # no truthy/falsy coercion of missing replies
            state = 'RESIDUAL_CARRY' if engaged is True else 'RESIDUAL_UNKNOWN'
            if state != self.state:
                self.state = state
                self._emit('carry_held', state=state)
            return False
        self._emit('skill_hold_cleared', carry_engaged=False)
        self.pending, self._cleanup, self.state = False, None, 'IDLE'
        return True

    def call(self, client, goal, label, deadline_s, *, canceled=lambda: False, run_id='',
             before_send=None):
        if self.pending:
            return None, f'{label} not dispatched: previous skill is unresolved'
        if type(deadline_s) not in (int, float) or not math.isfinite(deadline_s) or deadline_s <= 0:
            return None, f'{label} invalid skill deadline'
        self.run_id, self.label, self.logging_failed = run_id, label, False
        if canceled():
            return None, f'{label} canceled before dispatch'
        if not client.wait_for_server(timeout_sec=10.0):
            return None, f'{label} skill server unavailable'
        if canceled():
            return None, f'{label} canceled before dispatch'
        send = handle = read = None
        cancel_sent = terminal = False
        # Discovery may have blocked. The final authorization belongs here,
        # not before wait_for_server, and is outside the ambiguous-send path.
        if before_send is not None and before_send() is not True:
            return None, f'{label} not dispatched: pre-send check failed'
        try:
            send = client.send_goal_async(goal)
            started = self._now()
            while not send.done():
                if canceled() or self._now() - started > 15.0:
                    return self._hold('goal acceptance unknown',
                                      LateGoalCleanup(send, self._emit))
                self._sleep(.02)
            handle = send.result()
            if handle is None or type(handle.accepted) is not bool:
                return self._hold('goal acceptance unknown', unowned=True)
            if not handle.accepted:
                return None, f'{label} goal rejected'

            # At most 32 requests on this one accepted goal even if it never
            # replies. LateGoalCleanup polls existing reads after the cap.
            read = AcceptedGoalResult(handle, clock=self._now, max_reads=32)
            started = self._now()
            while not read.done():
                if canceled() or self._now() - started > deadline_s:
                    cancel_sent = True
                    handle.cancel_goal_async()
                    if canceled():
                        start_cancel = self._now()
                        while not read.done() and self._now() - start_cancel < 15.0:
                            self._sleep(.05)
                        if read.done():
                            break
                        reason = 'canceled: stop confirmation timeout'
                    else:
                        reason = 'result timeout (cancel sent)'
                    return self._hold(reason, LateGoalCleanup.after_cancel(read, self._emit))
                self._sleep(.05)
            response = read.result()
            terminal = (type(response.status) is int
                        and response.status in (_SUCCEEDED, _CANCELED, _ABORTED))
            if not terminal:
                raise RuntimeError('nonterminal skill reply')
            if not consistent_result(response):
                return self._hold('inconsistent terminal result')
            return response.result, None
        except Exception as exc:  # noqa: BLE001 -- isolate any ambiguous transport failure
            reason = f'skill response unconfirmed ({type(exc).__name__})'
            if terminal:
                return self._hold(reason)
            if cancel_sent:
                cleanup = LateGoalCleanup.after_cancel(read, self._emit)
            elif handle is not None:
                cleanup = LateGoalCleanup.for_accepted(handle, self._emit)
            elif send is not None:
                cleanup = LateGoalCleanup(send, self._emit)
            else:
                # A send that raised need not mean the server never received
                # it. There is no goal identity against which to prove stop.
                return self._hold(reason, unowned=True)
            return self._hold(reason, cleanup)
