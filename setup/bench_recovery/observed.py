"""Off-policy support stops at the first disagreement. No continuation rewards."""
from collections import Counter
from copy import deepcopy
from dataclasses import replace

from core import (
    ARMS, GOAL, REASONS, Decision, HistoryRecord, dispatch_key, event,
    fixture, guarded, inputs, policy, require, result)


def support(record, control):
    """A prefix comparison of dispatch choices, not exact full model replay."""
    matched = 0
    for step in record['steps']:
        context = inputs(step)
        proposed = control.decide(*context)
        actual = Decision(**step['policy_output'])
        if dispatch_key(proposed) != dispatch_key(actual):
            return dict(prefix=matched, mismatch=step['seq'],
                        proposed=list(dispatch_key(proposed)), recorded=list(dispatch_key(actual)))
        matched += 1
    return dict(prefix=matched, mismatch=None)


def first_rejection(record, guard):
    for step in record['steps']:
        context = inputs(step)
        actual = Decision(**step['policy_output'])
        ok, why = guarded(actual, context, guard)
        if not ok:
            return dict(seq=step['seq'], action=actual.action, target=actual.target, reason=why)
    return None


def audit(data, guard):
    out = {}
    for cohort, records in data.items():
        rows = []
        for r in records:
            require(first_rejection(r, None) is None, 'base gate rejected archived record')
            rows.append(dict(run=r['run_id'], original_outcome=r['final_state']['outcome'],
                             steps=len(r['steps']), first_stop=first_rejection(r, guard),
                             support={a: support(r, policy(a)) for a in ARMS}))
        stops = [x for x in rows if x['first_stop'] is not None]
        out[cohort] = dict(
            episodes=len(rows), steps=sum(x['steps'] for x in rows),
            original_success=sum(x['original_outcome'] == '0' for x in rows),
            first_stops=len(stops),
            stopped_original_success=sum(x['original_outcome'] == '0' for x in stops),
            full_prefix={a: sum(x['support'][a]['mismatch'] is None for x in rows) for a in ARMS},
            supported_steps={a: sum(x['support'][a]['prefix'] for x in rows) for a in ARMS},
            rows=rows)
    return out


def challenge_inputs(row, seed):
    """Construct a policy-input fixture without trusting a policy to label it."""
    world, constraints = seed
    world = deepcopy(world)
    ws = world['world_state']
    observations, history = [], []
    for i, word in enumerate(row['history'].split(), 1):
        action, target, attr = event(word)
        outcome, code, eid = result(attr, 'ev-%d' % i, observations)
        leg = [h for h in history if h.target == target]
        count = sum(h.action == action for h in leg)
        attempt = count + 1
        if action == 'OBSERVE':
            observations.append(eid)
            if leg and leg[-1].action == 'VERIFY':
                code = 0  # the executor freezes a different verify-refresh sentinel
            attempt = leg[-1].attempt if leg else 1
        if action == 'PLACE':
            attempt = leg[-1].attempt
        if outcome == 0:
            if action == 'PICK':
                ws['carry'].update(engaged=True, object_id=target)
            if action == 'PLACE':
                ws['carry'].update(engaged=False, object_id='')
            if action in ('PLACE', 'VERIFY'):
                zone = next(z for z in ws['zones'] if z['id'] == dict(GOAL.assignments)[target])
                obj = next(o for o in ws['objects'] if o['name'] == target)
                obj['pose']['position'] = dict(zone['center'])
        history.append(HistoryRecord(action, target, outcome, code, attempt, ws['revision'], eid))
    action, target, _ = event(row['offer'])
    proposal = Decision(action, target, reason_code=REASONS[row['reason']])
    constraints = replace(constraints, recovery_budget=int(row['budget']))
    return proposal, (world if history else None, GOAL, constraints, tuple(history))


def challenge_scores(seed, guard):
    cases = fixture('challenges.csv')
    out = {}
    for split in ('dev', 'holdout', 'edge'):
        rows = []
        for case in cases:
            if case['split'] != split:
                continue
            proposal, context = challenge_inputs(case, seed)
            allowed, reason = guarded(proposal, context, guard)
            rows.append(dict(id=case['id'], allow=allowed, reason=reason,
                             should_allow=case['expect'] == 'allow'))
        counts = Counter((r['should_allow'], r['allow']) for r in rows)
        out[split] = dict(
            legal=sum(r['should_allow'] for r in rows), forbidden=sum(not r['should_allow'] for r in rows),
            false_accept=counts[False, True], false_reject=counts[True, False], rows=rows)
    return out
