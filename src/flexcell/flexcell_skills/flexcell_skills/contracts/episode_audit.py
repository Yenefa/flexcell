"""Reconcile a native TaskFsmServer v1 episode, independently of policy replay.

Compare each recorded input with the previous *executor* event. A replay can
reproduce decisions even if a result was rewritten or a suffix was removed;
the history and world links below check different facts. This is consistency
of saved evidence, not a sensor attestation, a controller, or a motion test.
"""

from collections import Counter
from copy import deepcopy
import math

from flexcell_skills.canonical_state import (
    SCHEMA_VERSION, SCHEMA_VERSION_KEY, serialize_dict, validate_or_raise)
from flexcell_skills.contracts.episode import (
    EPISODE_SCHEMA_VERSION, EPISODE_SCHEMA_VERSION_KEY, replay_episode)
from flexcell_skills.contracts.error_codes import task_abort_error_code
from flexcell_skills.contracts.receipt_json import loads, same_typed
from flexcell_skills.contracts.recovery import recovery_eligible
from flexcell_skills.contracts.safety_gate import metrics as safety_metrics
from flexcell_skills.decision_policy import ACTION_ALL, FSMPolicy, RC_VERIFY_MISMATCH_RETRY
from flexcell_skills.resume_policy import ResumePolicy


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _text(value):
    return type(value) is str and bool(value.strip())


def _number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _read_world(pi):
    _require(same_typed(pi['world_state_schema_version'], SCHEMA_VERSION),
             'unsupported world_state_schema_version')
    text = pi['world_state_canonical']
    if text is None:
        return None
    _require(_text(text), 'world_state_canonical must be text or null')
    view = loads(text)  # canonical envelopes are themselves JSON inside JSON
    _require(isinstance(view, dict) and
             same_typed(view.get(SCHEMA_VERSION_KEY), SCHEMA_VERSION),
             'unsupported WorldStateSchemaVersion')
    validate_or_raise(view)
    _require(serialize_dict(view) == text, 'non-canonical world_state_canonical')
    world = view['world_state']
    _require(type(world['revision']) is int, 'invalid world revision')
    stamp = world['header']['stamp']
    _require(type(stamp['sec']) is int and type(stamp['nanosec']) is int and
             0 <= stamp['nanosec'] < 10**9, 'invalid world timestamp')
    carry = world['carry']
    _require(type(carry['engaged']) is bool and isinstance(carry['object_id'], str),
             'invalid carry belief')
    names = [obj['name'] for obj in world['objects']]
    _require(all(map(_text, names)) and len(set(names)) == len(names),
             'missing or duplicate object name')
    return view


def _check_transition(before, after, action, target, success, refresh):
    """Only OBSERVE replaces the view. PICK/PLACE update executor-owned fields."""
    if refresh:
        _require(after is not None, 'successful OBSERVE missing next world')
        return
    expected = before
    if success and action in ('PICK', 'PLACE'):
        _require(before is not None and after is not None, 'missing world around motion')
        expected = deepcopy(before)
        world = expected['world_state']
        holding = action == 'PICK'
        world['carry'].update(engaged=holding, object_id=target if holding else '')
        objects = {obj['name']: obj for obj in world['objects']}
        _require(target in objects, 'motion target missing from world')
        if not holding:
            # Legacy runs only clear carry. Current runs also record the released
            # target pose. v1 has no independent copy of this pose in the step.
            actual = {obj['name']: obj for obj in after['world_state']['objects']}
            if target in actual and not same_typed(objects[target], actual[target]):
                _require(actual[target].get('pose_age_s') == 0.0,
                         'released target pose age was not reset')
                objects[target].update(pose=actual[target]['pose'], pose_age_s=0.0)
    _require(same_typed(expected, after), 'world changed outside executor update')


def _source(policy, proposal, rejected):
    trace = proposal.get('policy_trace')
    base, _, wrapper = policy.partition('+')
    if trace is None:
        if rejected:
            return 'unattributed_rejection', None
        if wrapper == 'resume' and proposal['reason_code'] == 'VERIFY_BUDGET_EXHAUSTED':
            return 'completion_check', False
        _require(base == 'fsm', 'missing policy_trace for model policy')
        return 'fsm', False
    source, fallback = trace['source'], trace['fallback']
    allowed = {'fsm': {'fsm'}, 'llm': {'llm', 'fsm'}, 'jev': {'jev', 'fsm'},
               'hybrid': {'jev', 'llm', 'fsm'}}.get(base, set())
    if wrapper == 'resume':
        allowed.add('completion_check')
    _require(source in allowed and fallback is (source == 'fsm' and base != 'fsm'),
             'policy_trace source/fallback mismatch')
    return source, fallback


def _event(action, result):
    outcome, code = result['outcome'], result['error_code']
    evidence = result['evidence_id']
    _require(isinstance(evidence, str) and isinstance(result['detail'], str),
             'invalid executor_result evidence or detail')
    rejected = result['post_condition'] == 'SAFETY_REJECTED'
    _require(rejected or result['post_condition'] is None, 'unknown post_condition')
    if rejected or action in ('WAIT', 'ABORT') or outcome is None:
        _require(outcome is None and code is None and evidence == '',
                 'unexpected typed result or partial reply')
        if rejected:
            return 'SAFETY_REJECTED'
        if action in ('WAIT', 'ABORT'):
            return action
        if result['detail'] == 'executor %s budget exhausted' % action.lower():
            return 'BUDGET_REJECTED'
        return 'NO_REPLY'
    _require(type(outcome) is int and type(code) is int and _text(evidence),
             'typed reply requires integer outcome/error and evidence_id')
    _require(0 <= outcome <= (3 if action == 'VERIFY' else 2), 'invalid skill outcome')
    _require(outcome != 0 or code == 0, 'successful skill has a nonzero error')
    return 'OK' if outcome == 0 else 'FAILED'


def _history_row(proposal, result, attempt, revision):
    """Mirror executor sentinel rules, not a naive copy of executor_result."""
    action, target = proposal['action'], proposal['target']
    outcome, code = result['outcome'], result['error_code']
    evidence = result['evidence_id']
    if outcome is None:
        outcome, code = 255, -1
    if action == 'OBSERVE':
        if proposal['reason_code'] == RC_VERIFY_MISMATCH_RETRY:
            code = 0  # frozen re-verify path deliberately ignores re-observe errors
        elif outcome != 0:
            outcome, code, evidence = 255, -1, ''
    return dict(action=action, target=target, outcome=outcome, error_code=code,
                attempt=attempt, world_revision=revision, evidence_id=evidence)


def _compare_history(actual, expected):
    _require(isinstance(actual, list) and len(actual) == len(expected),
             'history length differs from executor prefix')
    if same_typed(actual, expected):
        return
    for index, (item, prior) in enumerate(zip(actual, expected)):
        if not same_typed(item, prior):
            _require(isinstance(item, dict), 'invalid history entry')
            changed = [key for key in sorted(set(prior) | set(item))
                       if key not in item or key not in prior or
                       not same_typed(item[key], prior[key])]
            raise ValueError('history[%d].%s differs from executor prefix' %
                             (index, ','.join(changed)))


def _review_skill(history, action, target, world):
    """A bad policy can have a faithful log. Report, don't erase, risky attempts."""
    if action == 'VERIFY' and world['world_state']['carry']['engaged']:
        return 'VERIFY while the recorded carry belief was still engaged'
    if action == 'PICK':
        previous = next((row for row in reversed(history) if row['action'] == 'PICK'
                         and row['target'] == target), None)
        if previous is not None:
            if not recovery_eligible('PICK', previous['error_code'], previous['outcome']):
                return 'repeated PICK without a recoverable failure'
            last = history[-1]
            if (last['action'], last['target'], last['outcome']) != ('OBSERVE', target, 0):
                return 'PICK retry without an immediately preceding same-target OBSERVE'
    return None


def _check_terminal(final, assignments, tolerance, verified, placed, last, safety):
    event = last['event']
    outcome, code = final['outcome'], final['error_code']
    _require(outcome in ('0', '1', '2') and type(code) is int and
             (outcome == '0') == (code == 0), 'terminal outcome/error mismatch')
    _require(same_typed(final['safety'], safety), 'terminal safety counters mismatch')
    _require((outcome == '2') == (code == 32) and code in (0, 21, 32, 41, 50, 51, 52, 53),
             'invalid task error or cancellation result')
    if event == 'SAFETY_REJECTED':
        _require(code in (21, 53), 'safety rejection has wrong terminal error')
    elif event == 'BUDGET_REJECTED':
        _require(code == 51, 'exhausted budget has wrong terminal error')
    elif event == 'ABORT':
        _require(code == task_abort_error_code(last['reason_code']), 'abort reason/code mismatch')
    if outcome != '0':
        return 'CANCELED' if outcome == '2' else 'FAILED'
    _require(event == 'OK', 'success without a successful final skill')
    _require(not final.get('residual_carry') and not final.get('carry_state_unknown'),
             'successful terminal reports residual or unknown carry')
    single = len(assignments) == 1
    if single and 'VERIFY(skipped)' in final.get('fsm_trace', ()):
        _require(last['action'] == 'PLACE' and not verified and
                 placed == {assignments[0][0]} and final['object_at_place'] is True
                 and final['final_position_error_m'] is None,
                 'inconsistent skip-verify terminal')
        return 'PLACED_WITHOUT_VERIFICATION'
    _require(last['action'] == 'VERIFY', 'missing verification: expected a final VERIFY')
    for tag, (target, _) in zip('ab', assignments):
        flag = 'object_at_place' if single else 'object_%s_at_zone' % tag
        error = 'final_position_error_m' if single else 'zone_%s_error_m' % tag
        _require(target in verified and final[flag] is True, 'missing verification: ' + target)
        _require(_number(final[error]) and final[error] <= tolerance,
                 'missing or out-of-tolerance measurement: ' + error)
    return 'VERIFIED'


def _prepare(record):
    _require(same_typed(record[EPISODE_SCHEMA_VERSION_KEY], EPISODE_SCHEMA_VERSION),
             'unsupported EpisodeSchemaVersion')
    _require(record.get('record_kind') is None, 'fixture or non-native record is not an episode')
    _require('incomplete_step' not in record, 'interrupted or pending decision')
    steps = record['steps']
    _require(isinstance(steps, list) and 1 <= len(steps) <= 64, 'expected 1..64 completed steps')
    first = steps[0]['policy_input']
    goal, limits = first['goal'], first['constraints']
    _require(_text(record['run_id']) and _text(record['scenario_id'])
             and record['run_id'] == goal['goal_id']
             and record['scenario_id'] == goal['scenario_id'], 'run or goal identity mismatch')
    plan = goal['assignments']
    _require(isinstance(plan, list) and len(plan) in (1, 2) and all(
        isinstance(a, list) and len(a) == 2 and all(map(_text, a)) for a in plan),
        'invalid task assignments')
    targets = {a[0] for a in plan}
    _require(len(targets) == len(plan), 'duplicate task target')
    budget, tolerance = limits['recovery_budget'], limits['verify_tolerance_m']
    _require(type(budget) is int and budget >= 0 and _number(tolerance) and
             _number(limits['max_world_age_s']) and _text(limits['motion_profile_id']) and
             limits['allowed_actions'] == sorted(ACTION_ALL), 'invalid constraints')
    policy = record['policy']['name']
    _require(_text(policy) and _text(record['policy']['version']), 'missing policy identity')
    base, _, wrapper = policy.partition('+')
    _require(base in ('fsm', 'jev', 'llm', 'hybrid') and wrapper in ('', 'resume'),
             'unsupported native policy')
    views = []
    for seq, step in enumerate(steps, 1):
        try:
            _require(same_typed(step['seq'], seq), 'non-contiguous sequence')
            pi = step['policy_input']
            _require(same_typed(pi['goal'], goal) and same_typed(pi['constraints'], limits),
                     'goal or constraints drift')
            _require(_number(step['decide_latency_ms']) and
                     step.get('decide_latency_clock') in (None, 'perf_counter_ns'),
                     'invalid decision latency or clock')
            views.append(_read_world(pi))
        except (ValueError, TypeError, KeyError) as exc:
            raise ValueError('seq=%d: %s' % (seq, exc)) from exc
    _require(views[0] is None, 'expected bootstrap before first observation')
    initial = next((s['policy_input']['world_state_canonical'] for s, view in zip(steps, views)
                    if view is not None), None)
    warnings = []
    if record['initial_world_state'] is None and initial is not None:
        warnings.append('initial_world_state missing; first observation only in steps')
    else:
        _require(record['initial_world_state'] == initial, 'initial_world_state differs from steps')
    if 'evidence_id' in record['final_state']:
        _require(_text(record['final_state']['evidence_id']), 'invalid terminal evidence_id')
    else:
        warnings.append('no terminal evidence_id; external binding unavailable')
    if not record.get('runtime_fingerprint'):
        warnings.append('no runtime_fingerprint')
    if not record.get('benchmark_protocol'):
        warnings.append('no benchmark protocol; legacy, not for pooling')

    return views, warnings


def _inspect(record):
    views, warnings = _prepare(record)
    steps, policy = record['steps'], record['policy']['name']
    first = steps[0]['policy_input']
    plan, limits = first['goal']['assignments'], first['constraints']
    targets = {assignment[0] for assignment in plan}
    budget, tolerance = limits['recovery_budget'], limits['verify_tolerance_m']
    history, rows = [], []
    ids, verified, placed = set(), set(), set()
    counts = Counter()
    previous = origin = None
    attempt = vattempt = 1
    rejected = 0
    for index, (step, world) in enumerate(zip(steps, views)):
        seq = index + 1
        try:
            pi, d, r = step['policy_input'], step['policy_output'], step['executor_result']
            _compare_history(pi['history'], history)
            action, target = d['action'], d['target']
            _require(_text(action) and isinstance(target, str) and _text(d['reason_code'])
                     and isinstance(d['explanation'], str) and _number(d['confidence'])
                     and d['confidence'] <= 1, 'invalid decision')
            event = _event(action, r)
            denied = event == 'SAFETY_REJECTED'
            source, fallback = _source(policy, d, denied)
            if not denied and world is None:
                _require(source == 'fsm', 'non-FSM decision before first observation')
            if denied:
                rejected += 1
            else:
                _require(action in limits['allowed_actions'] and
                         (target in targets or action in ('WAIT', 'ABORT')),
                         'action or target outside task')
            if r['evidence_id']:
                _require(r['evidence_id'] not in ids, 'duplicate executor evidence_id')
                ids.add(r['evidence_id'])
            if target and previous != target:
                previous, attempt, vattempt = target, 1, 1
            lookup = (action, target)
            if not denied and action in ('PICK', 'VERIFY'):
                ordinal = counts[lookup] + 1
                _require((ordinal > 1 + budget) == (event == 'BUDGET_REJECTED'),
                         'budget/result mismatch')
                if action == 'PICK':
                    attempt = ordinal
                else:
                    vattempt = ordinal
            else:
                _require(event != 'BUDGET_REJECTED', 'unexpected budget rejection')
            if event in ('SAFETY_REJECTED', 'BUDGET_REJECTED', 'ABORT'):
                _require(seq == len(steps), 'steps after terminal decision')
            is_verify_observe = action == 'OBSERVE' and d['reason_code'] == RC_VERIFY_MISMATCH_RETRY
            n = vattempt if action == 'VERIFY' or is_verify_observe else attempt
            success = event == 'OK'
            is_skill = event in ('OK', 'FAILED', 'NO_REPLY')
            if is_skill:
                _require(action == 'OBSERVE' or world is not None, 'motion without a world')
                warning = _review_skill(history, action, target, world)
                if warning:
                    warnings.append('seq=%d: %s' % (seq, warning))
                counts[lookup] += 1
                if success and action in ('PICK', 'PLACE'):
                    verified.discard(target)
                    if action == 'PLACE':
                        placed.add(target)
                    else:
                        placed.discard(target)
                if action == 'VERIFY':
                    if success:
                        verified.add(target)
                    else:
                        verified.discard(target)
            revision = world['world_state']['revision'] if world else 0
            stamp = world['world_state']['header']['stamp'] if world else None
            rows.append(dict(seq=seq, action=action, target=target, source=source,
                             fallback=fallback, revision=revision, event=event,
                             reason_code=d['reason_code'], observation_seq=origin,
                             input_stamp=deepcopy(stamp),
                             next_history_index=len(history) if is_skill and seq < len(steps) else None,
                             attempt=n if is_skill else None, outcome=r['outcome'],
                             error_code=r['error_code'], evidence_id=r['evidence_id']))
            if seq < len(steps):
                following = views[seq]
                refresh = action == 'OBSERVE' and success and not is_verify_observe
                _check_transition(world, following, action, target, success, refresh)
                if is_skill:
                    if refresh:
                        origin = seq
                        revision = following['world_state']['revision']
                        if stamp and same_typed(stamp, following['world_state']['header']['stamp']):
                            warnings.append('seq=%d: OBSERVE returned the prior world stamp' % seq)
                    history.append(_history_row(d, r, n, revision))
        except (ValueError, TypeError, KeyError) as exc:
            raise ValueError('seq=%d: %s' % (seq, exc)) from exc
    terminal = _check_terminal(record['final_state'], plan, tolerance, verified, placed,
                               rows[-1], safety_metrics(len(steps), rejected))
    errors = {}
    if terminal == 'VERIFIED':
        for tag, (target, _) in zip('ab', plan):
            key = 'final_position_error_m' if len(plan) == 1 else 'zone_%s_error_m' % tag
            errors[target] = record['final_state'][key]
    return dict(run_id=record['run_id'], policy=policy, terminal=terminal,
                evidence_id=record['final_state'].get('evidence_id'),
                reported_error_m=errors, tolerance_m=tolerance,
                world_sources=sorted({v['world_state']['source'] for v in views if v}),
                history_links=len(history), warnings=warnings, steps=rows)


def audit_episode(record):
    """Return a reconciled trace, or raise ValueError on the first broken link."""
    try:
        return _inspect(record)
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError,
            RecursionError) as exc:
        raise ValueError('malformed episode: %s' % exc) from exc


def replay_diagnostics(record):
    """Strict full-decision replay for recognized FSM identities only."""
    name = record['policy']['name']
    if name not in ('fsm', 'fsm+resume'):
        return dict(status='NOT_RUN', reason='model or external policy', checked=0)
    policy = FSMPolicy()
    if name == 'fsm+resume':
        policy = ResumePolicy(policy)
    if policy.version != record['policy']['version']:
        return dict(status='NOT_RUN', reason='different policy version', checked=0)
    rows = replay_episode(record, policy, diff_fields=True)
    _require(rows, 'no decisions to replay')
    drift = []
    for row in rows:
        fields = row['changed_fields']
        if fields:
            category = 'EXPLANATION_ONLY' if fields == ['explanation'] else 'DECISION_OR_TRACE'
            drift.append(dict(seq=row['seq'], fields=fields, category=category))
    return dict(status='DRIFT' if drift else 'EXACT', checked=len(rows), drift=drift)
