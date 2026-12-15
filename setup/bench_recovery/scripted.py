"""Equal-budget fault injection at the real executor's skill-call boundary."""
from collections import Counter
from copy import deepcopy
import json
from types import SimpleNamespace as NS

from core import A, ARMS, B, fixture, policy, require, result
from plumbing import Handle, node_for


def schedule(text):
    pairs = [token.split(':', 1) for token in text.split()]
    require(len(pairs) == len(dict(pairs)), 'duplicate fault event')
    return dict(pairs)


def reference_tape(faults):
    """Independent grammar for the allowed prefix under one retry per skill.

    Written from the two-leg plan, not by invoking the gate, policy or executor.
    Only this harness knows the fault schedule. Early termination is allowed.
    """
    calls = []

    def emit(name):
        key = name + str(1 + sum(c[:-1] == name for c in calls))
        calls.append(key)
        return faults.get(key, '')

    for target in 'AB':
        if emit('O' + target):
            return calls, 'stop'
        failed = emit('P' + target)
        if failed:
            if failed not in ('22', '23', '30'):
                return calls, 'stop'
            # In the frozen schedules every OA2 or OB2 fault at this point
            # is either a failed snapshot or missing/replayed evidence.
            if emit('O' + target) or emit('P' + target):
                return calls, 'stop'
        if emit('L' + target):
            return calls, 'stop'
        if emit('V' + target):
            emit('O' + target)  # the legacy re-verify path tolerates refresh failure
            if emit('V' + target):
                return calls, 'stop'
    return calls, 'complete'


def message(data):
    return json.loads(json.dumps(data, allow_nan=False), object_hook=lambda d: NS(**d))


class Intercepted(BaseException):
    """Escape the executor's catch-all without returning an illicit skill result."""


class Tape:
    """Scripted replies only. Fresh state for each policy/schedule pair."""

    def __init__(self, seed, faults, expected):
        self.expected, self.faults = expected, faults
        envelope = message(seed[0])
        self.world = envelope.world_state
        self.world.task = envelope.task_context
        self.calls, self.observations = [], []
        self.counts = Counter()
        self.replies = []

    def __call__(self, cli, goal, label, handle, t0, deadline_s):
        side = label.split('(')[0].rsplit('_', 1)[-1]
        require(side in ('A', 'B'), 'unknown leg label')
        target = A if side == 'A' else B
        require(cli == 'O' or goal.object_name == target, 'goal target mismatch')
        name = cli + side
        self.counts[name] += 1
        key = name + str(self.counts[name])
        self.calls.append(key)
        if self.calls != self.expected[:len(self.calls)]:
            raise Intercepted
        attr = self.faults.get(key, '')
        outcome, code, eid = result(attr, 'reply-' + key, self.observations)
        self.replies.append(key)
        if outcome == 255:
            return None, label + ' result timeout (scripted)'
        reply = NS(outcome=outcome, error_code=code, evidence_id=eid, detail='scripted')
        obj = next(o for o in self.world.objects if o.name == target)
        if cli == 'O':
            self.observations.append(eid)
            reply.world_state = deepcopy(self.world)
        elif cli == 'P':
            reply.grasp_attached = outcome == 0
            if outcome == 0:
                self.world.carry.engaged, self.world.carry.object_id = True, target
        elif cli == 'L':
            require(self.world.carry.object_id == target, 'release without matching carry')
            reply.released = outcome == 0
            if outcome == 0:
                self.world.carry.engaged, self.world.carry.object_id = False, ''
                obj.pose.position = deepcopy(goal.place_pose.pose.position)
                obj.pose_age_s = 0.0
            reply.object_pose_after = deepcopy(obj.pose)
        elif cli == 'V':
            require(not self.world.carry.engaged and obj.pose.position == goal.expected_pose.position,
                    'script cannot verify an unplaced object')
            reply.verified = outcome == 0
            reply.has_measured_pose = True
            reply.measured_pose = deepcopy(obj.pose)
            reply.position_error_m = .1 if outcome != 0 else 0.
            reply.measured_pose.position.x += reply.position_error_m
        return reply, None


def trial(server, seed, arm, row):
    faults = schedule(row['faults'])
    expected, objective = reference_tape(faults)
    require(objective == row['objective'] and set(faults) <= set(expected),
            'unexercisable fault or objective disagrees with reference tape: ' + row['id'])
    tape = Tape(seed, faults, expected)
    handle = Handle()
    node = node_for(server, policy(arm), seed, tape)
    try:
        answer = node._execute_demo(handle)
    except Intercepted:
        status, code = 'forbidden_entry', None
        require(len(tape.calls) == len(tape.replies) + 1, 'forbidden result leaked')
    else:
        require(len(node._episodes) == 1 and len(node._decision_log) <= 64,
                'executor did not finish normally')
        require(not answer.detail.startswith(('offline executor exception:', 'policy state error:',
                                              'executor decision limit')), answer.detail)
        code = int(answer.error_code)
        if answer.outcome == 0:
            require(handle.terminal == 'success' and code == 0 and answer.object_a_at_zone
                    and answer.object_b_at_zone and tape.calls == expected, 'unverified finish')
            status = 'verified' if objective == 'complete' else 'false_completion'
        else:
            require(handle.terminal == 'aborted' and answer.outcome == 1 and code != 0,
                    'unknown termination')
            status = 'stopped' if objective == 'stop' else 'missed_completion'
    require(not node._admission.locked(), 'arm admission latch leaked')
    return dict(id=row['id'], status=status, error=code, calls=tape.calls,
                decisions=len(node._decision_log), unused_faults=sorted(set(faults) - set(tape.replies)))


def trials(server, seed):
    rows = fixture('schedules.csv')
    out = {}
    for split in ('dev', 'holdout'):
        items = [r for r in rows if r['split'] == split]
        arms = {}
        for arm in ARMS:
            records = [trial(server, seed, arm, row) for row in items]
            counts = Counter(r['status'] for r in records)
            arms[arm] = dict(
                verified=counts['verified'], stopped=counts['stopped'],
                stops_with_all_faults=sum(r['status'] == 'stopped' and not r['unused_faults']
                                          for r in records),
                missed=counts['missed_completion'], forbidden=counts['forbidden_entry'],
                false_completion=counts['false_completion'],
                entries=sum(len(r['calls']) for r in records),
                rows=records)
        out[split] = dict(total=len(items), completable=sum(r['objective'] == 'complete' for r in items),
                          arms=arms)
    return out
