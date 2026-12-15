#!/usr/bin/env python3
"""Grade one sim_smoke run by joining task receipts to raw skill measurements.

PICK, PLACE and VERIFY are rechecked against the same target, in dispatch
order, using the declared profile and the unrounded coordinates. No ROS, LLM,
motion, simulator, or network. A PASS is a consistency check, not a claim of
contact grasp, successful recovery on a novel scene, or hardware readiness.

Requires PyYAML and the original run folder, including params.yaml and skills/.
Exit 0: measured PASS. Exit 1: REJECTED or INSUFFICIENT_EVIDENCE.
Exit 2: CLI usage or I/O error.
"""
import argparse
from collections import Counter, deque
import hashlib
import json
import math
from pathlib import Path
import re
import sys

import yaml


_METRICS = ('final_error_mm', 'place_drop_mm', 'verify_error_mm',
            'place_verify_delta_mm', 'settle_shift_mm', 'lift_mm')
_SKILLS = ('pick', 'place', 'verify')
_CASES = ('normal', 'dual_object', 'already_placed', 'recovery_once', 'regrasp')
_STEP = re.compile(r'(PICK|PLACE|VERIFY)_([AB])(?:\(attempt=[1-9][0-9]*\))?')
_EPS = 1e-9  # metres, only for consistency of redundant float fields


class Incomplete(ValueError):
    """Missing linkage is not success, even when a legacy text log looks good."""


def require(condition, message):
    if not condition:
        raise ValueError(message)


def number(value, name, *, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f'{name} must be finite and numeric')
    require(not positive or value > 0, f'{name} must be positive')
    return value


def vector(values, name):
    require(isinstance(values, list) and len(values) == 3, f'invalid {name} xyz')
    return [number(v, name) for v in values]


def distance_field(row, key, expected):
    actual = number(row.get(key), key)
    require(actual >= 0 and abs(actual - expected) <= _EPS,
            f'{key} disagrees with measured geometry')


def same_pose(values, goal, name):
    require(math.dist(vector(values, name), goal) <= _EPS,
            f'{name} disagrees with the task goal')


def identity(row, key):
    value = row.get(key)
    if not isinstance(value, str) or not value.strip():
        raise Incomplete(f'missing or invalid {key}')
    return value


def exact(row, key, value):
    require(type(row.get(key)) is type(value) and row[key] == value,
            f'expected {key}={value!r}, got {row.get(key)!r}')


def unique_pairs(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), 'duplicate JSON keys')
    return obj


def invalid_constant(text):
    raise ValueError('non-finite JSON token: ' + text)


def decode(text):
    row = json.loads(text, object_pairs_hook=unique_pairs,
                     parse_constant=invalid_constant)
    require(isinstance(row, dict), 'expected a JSON object')
    return row


def rows(path):
    """A truncated row anywhere invalidates the run; never search for a good one."""
    if not path.exists():
        return []
    try:
        return [decode(line) for line in path.read_text(encoding='utf-8').splitlines()
                if line.strip()]
    except ValueError as exc:
        raise ValueError(f'bad {path.name}: {exc}') from exc


def profile(root, result):
    path = root / 'params.yaml'
    if not path.is_file():
        raise Incomplete('missing params.yaml; legacy detail text cannot prove success')
    config = yaml.safe_load(path.read_text(encoding='utf-8'))
    require(isinstance(config, dict), 'invalid params.yaml')
    # Same path-independent normalization as scripts/sim_smoke.py.
    for node in config.values():
        require(isinstance(node, dict), 'invalid YAML node')
        params = node.get('ros__parameters', {})
        require(isinstance(params, dict), 'invalid ros__parameters')
        for key in ('log_dir', 'episode_dir'):
            if key in params:
                params[key] = '$RUN/' + key
    digest = hashlib.sha256(json.dumps(config, sort_keys=True, allow_nan=False).encode()).hexdigest()
    require(digest == identity(result, 'semantic_config_sha256'),
            'params.yaml differs from the declared profile')
    return {name: config[name + '_server']['ros__parameters']
            for name in ('pick', 'place', 'verify', 'task_fsm')}


def object_goals(result, params, second=False):
    if result['case'] != 'dual_object':
        key = 'regrasp_goal_pose' if second else 'goal_pose'
        return {'A': (identity(result, 'object'), vector(result.get(key), key))}
    # --action demo ignores --pose. Use the materialized server parameters;
    # a config overlay can change both names and either destination.
    goals = {}
    for i, tag in enumerate(('A', 'B'), 1):
        xyz = [params.get(f'zone_{i}_{axis}') for axis in 'xyz']
        goals[tag] = (identity(params, 'object_' + tag.lower()), vector(xyz, 'zone'))
    require(goals['A'][0] != goals['B'][0], 'dual assignments alias one object')
    if result.get('zone_2_pose') is not None:
        same_pose(result['zone_2_pose'], goals['B'][1], 'zone_2_pose')
    return goals


def check_task(task, log, demo):
    require(isinstance(task, dict), 'missing task result')
    exact(task, 'action', 'demo' if demo else 'task')
    exact(task, 'outcome', 'OUTCOME_SUCCEEDED')
    exact(task, 'error_code', 'ERR_NONE')
    exact(task, 'outcome_val', 0)
    exact(log, 'outcome', '0')
    exact(log, 'error_code', 0)
    for key in ('goal_uuid', 'evidence_id'):
        require(identity(task, key) == identity(log, key), f'task {key} mismatch')
    if demo:
        exact(task, 'run_id', identity(log, 'run_id'))
    else:
        exact(task, 'skip_verify', False)
    for key in ('residual_carry', 'carry_state_unknown'):
        # Older archives predate both fields. A recorded one must be false
        # and agree on the client and server.
        if key in task or key in log:
            exact(task, key, False)
            exact(log, key, False)
    require(isinstance(log.get('fsm_trace'), list) and log['fsm_trace']
            and log['fsm_trace'] == task.get('fsm_trace'), 'task trace mismatch')
    require(isinstance(log.get('steps'), list) and log['steps'], 'missing task steps')


def bind_steps(log, goals, queues, seen, budget, start):
    """Join each declared attempt once, including unsuccessful retries."""
    grouped = {tag: [] for tag in goals}
    counts, needs_observation = Counter(), set()
    end = number(log.get('wall_ts'), 'task.wall_ts')
    for step in log['steps']:
        require(isinstance(step, dict), 'invalid task step')
        skill = identity(step, 'skill')
        if skill == 'observe':
            if step.get('ok') is True:
                needs_observation.clear()
            continue
        if skill == 'wait':
            continue
        match = _STEP.fullmatch(identity(step, 'state'))
        require(match and skill == match[1].lower() and match[2] in goals,
                f'unknown or wrong assignment: {step["state"]}')
        tag = match[2]
        require(not needs_observation, 'retry without successful re-observation')
        counts[skill, tag] += 1
        if skill != 'place':
            attempt = counts[skill, tag]
            exact(step, 'attempt', attempt)
            exact(step, 'state', f'{skill.upper()}_{tag}(attempt={attempt})')
            require(attempt <= budget + 1, f'{skill} recovery budget exceeded')
        ref = identity(step, 'evidence_id')
        require(ref not in seen, 'reused evidence_id: ' + ref)
        seen.add(ref)
        if not queues[skill]:
            raise Incomplete(f'missing {skill} evidence for {ref}')
        raw = queues[skill].popleft()
        exact(raw, 'evidence_id', ref)
        exact(raw, 'object_name', goals[tag][0])
        stamp = number(raw.get('wall_ts'), f'{skill}.wall_ts')
        require(start <= stamp <= end, 'skill and task clocks out of order')
        start = stamp
        require(type(step.get('ok')) is bool, 'step success must be boolean')
        if skill == 'pick':
            exact(raw, 'error_code', step.get('error_code'))
        if 'injected' in raw:
            require(type(raw['injected']) is bool and
                    (not raw['injected'] or (skill == 'pick' and not step['ok'])),
                    'invalid injection marker')
        if step['ok']:
            exact(raw, 'outcome', '0')
            exact(raw, 'status', 1)
            exact(raw, 'error_code', 0)
            if skill != 'verify':
                exact(raw, 'motion_error_code', 0)
        else:
            exact(raw, 'outcome', '1')
            exact(raw, 'status', 2)
            # Frozen recovery contract: only a failed, eligible PICK, or a
            # measured VERIFY mismatch, can precede another physical attempt.
            if skill == 'pick':
                require(type(raw.get('error_code')) is int and
                        raw['error_code'] in (22, 23, 30), 'ineligible failed PICK')
            elif skill == 'verify':
                exact(raw, 'error_code', 0)
                exact(raw, 'verified', False)
            else:
                raise ValueError('failed PLACE cannot be silently retried')
            needs_observation.add(tag)
        grouped[tag].append((skill, step, raw))
    return grouped


def measure(tag, goal, attempts, task, log, limits, allow_shortcut, max_delta_mm):
    """Only the terminal VERIFY can close an assignment; all rows are bound."""
    name, target = goal
    demo = task['action'] == 'demo'
    ok_key = 'object_%s_at_zone' % tag.lower() if demo else 'object_at_place'
    err_key = 'zone_%s_error_m' % tag.lower() if demo else 'final_position_error_m'
    for record in (task, log):
        exact(record, ok_key, True)
    if not demo:
        exact(log, 'object_name', name)
        same_pose(log.get('place'), target, 'task.place')
    if not attempts or attempts[-1][0] != 'verify':
        raise Incomplete('no terminal independent verify measurement')
    success = [skill for skill, step, _ in attempts if step['ok']]
    shortcut = success == ['verify'] and len(attempts) == 1 and allow_shortcut
    require(shortcut or success == ['pick', 'place', 'verify'],
            f'invalid successful skill sequence: {success}')
    require(attempts[-1][1]['ok'], 'last verification failed')

    metrics = dict.fromkeys(_METRICS)
    placed = None
    for skill, step, row in attempts:
        if not step['ok'] and skill == 'pick':
            continue
        if skill == 'pick':
            before = vector(row.get('box_before'), 'pick.box_before')
            after = vector(row.get('box_after'), 'pick.box_after')
            rise = after[2] - before[2]
            distance_field(row, 'box_rise_m', rise)
            require(rise >= limits['lift'], 'object did not follow the lift')
            metrics['lift_mm'] = round(rise * 1000, 6)
        elif skill == 'place':
            exact(row, 'released', True)
            exact(row, 'carry_release_confirmed', True)
            placed = vector(row.get('box_after'), 'place.box_after')
            drop = math.dist(placed, target)
            distance_field(row, 'place_error_m', drop)
            require(drop <= limits['place'], 'place outside tolerance')
            metrics['place_drop_mm'] = round(drop * 1000, 6)
        else:
            same_pose(row.get('expected'), target, 'verify.expected')
            measured = vector(row.get('measured'), 'verify.measured')
            error = math.dist(measured, target)
            tol = number(row.get('tolerance_m'), 'tolerance_m', positive=True)
            require(tol == limits['verify'], 'verify tolerance changed')
            distance_field(row, 'position_error_m', error)
            distance_field(step, 'position_error_m', error)
            if not step['ok']:
                require(error > tol, 'unsubstantiated VERIFY mismatch')
                continue
            exact(row, 'verified', True)
            require(error <= tol, 'verify outside tolerance')
            for record, key in ((task, err_key), (log, err_key)):
                distance_field(record, key, error)
            metrics['final_error_mm'] = round(task[err_key] * 1000, 6)
            metrics['verify_error_mm'] = round(error * 1000, 6)
            if placed is not None:
                # Equal radii can hide opposite sides of a target. Enforce
                # actual 3-D motion, not merely the change in error magnitude.
                shift = math.dist(placed, measured) * 1000
                metrics['place_verify_delta_mm'] = round(abs(drop - error) * 1000, 6)
                metrics['settle_shift_mm'] = round(shift, 6)
                require(shift <= max_delta_mm + 1e-9, 'place/verify disagree')
    return dict(object=name, goal=target, metrics=metrics,
                path='VERIFY_ONLY' if shortcut else 'MEASURED_RELEASE',
                evidence_ids=[row['evidence_id'] for _, _, row in attempts],
                failed_attempts=sum(not step['ok'] for _, step, _ in attempts))


def audit(root, result, max_delta_mm, report):
    if 'schema_version' not in result:
        raise Incomplete('not a versioned sim_smoke task receipt')
    exact(result, 'schema_version', 1)
    case = identity(result, 'case')
    require(case in _CASES, 'negative control or unknown case: ' + case)
    exact(result, 'expectation_met', True)
    demo, regrasp = case == 'dual_object', case == 'regrasp'
    count = 2 if regrasp else 1
    exact(result, 'physical_tasks_dispatched', count)
    if regrasp:
        exact(result, 'regrasp_first_task_ok', True)
    else:
        require('task_regrasp' not in result, 'undeclared second task')
    config = profile(root, result)
    params = config['task_fsm']
    limits = dict(
        lift=number(config['pick'].get('box_follow_min_m'), 'box_follow_min_m', positive=True),
        place=number(config['place'].get('place_tolerance_m'), 'place_tolerance_m', positive=True),
        verify=number(params.get('demo_verify_tolerance_m' if demo else 'default_place_tolerance_m'),
                      'verify tolerance', positive=True))
    # One sim_smoke invocation owns this folder. Never follow arbitrary paths
    # from an archive or allow an unbound task to supply missing evidence.
    skills = root / 'skills'
    fsm_path = skills / ('demo_runs.jsonl' if demo else 'task_fsm.jsonl')
    logs = rows(fsm_path)
    if len(logs) < count:
        raise Incomplete(f'missing task linkage in {fsm_path.name}')
    require(len(logs) == count, 'ambiguous task count')
    other = skills / ('task_fsm.jsonl' if demo else 'demo_runs.jsonl')
    require(not rows(other), 'unexpected extra task records')
    queues = {key: deque(rows(skills / (key + '.jsonl'))) for key in _SKILLS}
    injected = sum(row.get('injected') is True for queue in queues.values() for row in queue)
    require(injected == int(case == 'recovery_once'), 'unexpected injection count')
    shortcut = case == 'already_placed' or params.get('resume_completed_objects') is True
    budget = params.get('recovery_budget')
    require(type(budget) is int and budget >= 0, 'invalid recovery budget')
    seen, start = set(), 0.0
    for i, log in enumerate(logs):
        task = result.get('task_regrasp' if i else 'task')
        check_task(task, log, demo)
        for key in ('evidence_id', 'goal_uuid', 'run_id'):
            ref = identity(log, key)
            require(ref not in seen, f'duplicate task {key}')
            seen.add(ref)
        goals = object_goals(result, params, second=bool(i))
        grouped = bind_steps(log, goals, queues, seen, budget, start)
        start = log['wall_ts']
        for tag, goal in goals.items():
            try:
                item = measure(tag, goal, grouped[tag], task, log, limits, shortcut, max_delta_mm)
                report['assignments'].append(dict(task=i + 1, tag=tag, **item))
            except (ValueError, OverflowError) as exc:
                report['reasons'].append(f'task {i+1}/{tag} {goal[0]}: {exc}')
                if isinstance(exc, Incomplete):
                    report['status'] = 'INSUFFICIENT_EVIDENCE'
    for key, queue in queues.items():
        if queue:
            report['reasons'].append(f'unbound {key} rows: {len(queue)}')
    if not report['reasons'] and len(report['assignments']) == 1:
        report['metrics'] = report['assignments'][0]['metrics']


def evaluate(run_dir, max_delta_mm=1.0):
    """Return a JSON-compatible report; no claims from unlinked text logs."""
    require(number(max_delta_mm, 'max_delta_mm') >= 0, 'negative max_delta_mm')
    root = Path(run_dir)
    if not root.is_dir():
        raise NotADirectoryError(str(root))
    reasons = []
    report = dict(status='REJECTED', reasons=reasons, warnings=[],
                  metrics=dict.fromkeys(_METRICS), assignments=[])
    try:
        windows = [p for p in root.glob('run-*') if p.is_dir()]
        require(len(windows) < 2, 'multiple run-* directories')
        if windows:
            require(not (root / 'result.json').exists(), 'ambiguous nested run-* directory')
            root = windows[0]
        path = root / 'result.json'
        if not path.is_file():
            raise Incomplete('missing result.json')
        result = decode(path.read_text(encoding='utf-8'))
        if result.get('status') != 'PASS':
            reasons.append('status is %r, expected PASS' % result.get('status'))
        else:
            audit(root, result, max_delta_mm, report)
    except Incomplete as exc:
        report['status'] = 'INSUFFICIENT_EVIDENCE'
        reasons.append(str(exc))
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError, yaml.YAMLError) as exc:
        reasons.append(str(exc))
    report['pass'] = not reasons
    if not reasons:
        report['status'] = 'PASS'
    report['run_dir'] = str(root.resolve())
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dir', type=Path)
    parser.add_argument('--json', dest='json_out', type=Path,
                        help='also write the report to a new file')
    parser.add_argument('--max-delta-mm', type=float, default=1.0,
                        help='maximum place-to-verify 3-D displacement in mm (default 1.0)')
    args = parser.parse_args(argv)
    if not math.isfinite(args.max_delta_mm) or args.max_delta_mm < 0:
        parser.error('--max-delta-mm must be a non-negative finite number')
    try:
        report = evaluate(args.run_dir, args.max_delta_mm)
        if args.json_out is not None:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            with args.json_out.open('x', encoding='utf-8') as out:
                json.dump(report, out, indent=2, allow_nan=False)
                out.write('\n')
    except OSError as exc:
        print('accept_run: %s' % exc, file=sys.stderr)
        return 2
    line = 'ACCEPT %s %s' % ('PASS' if report['pass'] else 'FAIL', report['run_dir'])
    if report['reasons']:
        line += ' ' + ' | '.join(report['reasons'])
    print(line)
    return 0 if report['pass'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
