#!/usr/bin/env python3
"""Benchmark metrics report generator (issue #8 / §4.3 + §4.6).

Regenerates EVERY number from the replay store (~/.ros/flexcell/episodes):
no hand-written PASS lines anywhere.  Per scenario cell it reports:

  - task success rate with Wilson 95% CI (metric 1)
  - decision latency p50/p95/p99/max over decide() (metric 3)
  - safety-gate invalid-decisions-per-1000 with the evaluated/rejected base
    (metric 6)
  - replay integrity: FSM records are replayed with FSMPolicy; model replay
    is NOT_RUN until a pinned model backend is supplied

Usage (ROS env sourced):
  python3 setup/95_metrics_report.py [--store DIR] [--batch FILE.jsonl]
      [--require-plan] [--out report.md] [--min-cell 50]

--batch restricts the report to one scenario-runner batch summary (the
audit-compliant way to keep benchmark numbers from mixing with dev-iteration
runs).  Without it, ALL episodes in the store are reported, grouped by
scenario id, with dev scenarios labelled as such.

RunPickPlace uses scenario_id=pick_place_v1 for every single-object task.
S4 therefore gets its cell from --batch metadata, applied to the loaded record
in memory. Without --batch it remains dev/pick_place_v1, as does an ordinary
single-object task; neither the episode bytes nor CELL_OF_SCENARIO are changed.

--require-plan rejects unplanned batches. Report integrity is distinct from
baseline qualification; an intact failure stays in the denominator. Incomplete
or unbound rows veto aggregate scores instead of quietly reducing the sample.
Exit 0 = report PASS for integrity only; absent model replay is INCOMPLETE.
Sample targets are width warnings, not statistical-power guarantees.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

from flexcell_skills.contracts.episode_audit import audit_episode, replay_diagnostics
from flexcell_skills.contracts.episode_batch import read_sources
from flexcell_skills.contracts.receipt_json import loads, same_typed
from flexcell_skills.contracts.metrics import (
    aggregate_safety, latency_summary, wilson)

# canonical scenario-id -> benchmark cell (§4.2).  Anything else is a dev
# iteration and reported separately so it can never pollute a cell.
CELL_OF_SCENARIO = {
    'week1_demo_v1': 'S1',
    'recovery_demo_v1': 'S2',
    'recovery_b_demo_v1': 'S3',
    'exhaust_demo_v1': 'S5',
    # S7 off-canonical placement is a primary-track cell (ratified decision 6),
    # not a dev iteration: it carries the adaptation probe.  Without this the
    # S7 cell silently degrades into a dev/ bucket (2026-09-28).
    's7_perturb_v1': 'S7',
}


def cell_of(record):
    scenario = record.get('scenario_id', 'unknown')
    base = record.get('benchmark_cell') or CELL_OF_SCENARIO.get(scenario, 'dev/' + scenario)
    name = record.get('policy', {}).get('name', 'unknown')
    arm = base if name == 'fsm' else base + '/' + name
    protocol = record.get('benchmark_protocol') or {}
    # Unmarked historical records are v1. Even two v2 definitions with different
    # digests must remain separate; never pool merely because the cell matches.
    label = ('%s:%s' % (protocol.get('id', 'unknown'), protocol.get('sha256', 'unknown'))
             if protocol else 'protocol-v1-legacy')
    profile = record.get('runtime_fingerprint') or 'unfingerprinted'
    if not isinstance(profile, str):
        raise ValueError('invalid runtime identity')
    if record.get('record_kind') == 'MODEL_INPUT_FIXTURE':
        arm = 'dev/MODEL_INPUT_FIXTURE/' + arm
    return arm + ' @ ' + label + ' / runtime=' + profile


def load_episodes(store, batch, problems=None, *, require_plan=False):
    """Load intact rows. A caller cannot ignore errors and score a subset."""
    items, batch_rows, errors = read_sources(store, batch, require_plan=require_plan)
    if batch:
        # S4 is a property of the verified summary row, never a self-label
        # in the native episode. Only admitted rows can populate batch_rows.
        for p, rec in items:
            rec['benchmark_cell'] = batch_rows[p]['scenario']
    if errors and problems is None:
        raise ValueError('; '.join(errors))
    if problems is not None:
        problems.extend(errors)
    return items


def _fixture(rec):
    """Only input-only recordings may use the no-robot metrics path."""
    steps = rec['steps']
    if (not same_typed(rec['EpisodeSchemaVersion'], 1) or not isinstance(steps, list)
            or not 2 <= len(steps) <= 64 or 'incomplete_step' in rec
            or not same_typed(rec['final_state'], {'outcome': 'NOT_EXECUTED'})
            or rec['policy']['name'] != 'llm' or not rec['model_freeze']['identity']
            or any(s['executor_result'] is not None or not same_typed(s['seq'], i)
                   or not isinstance(s['policy_output'], dict)
                   or (s['policy_input']['world_state_canonical'] is None) != (i == 1)
                   for i, s in enumerate(steps, 1))):
        raise ValueError('invalid model input fixture')


def _model_index(path):
    data = loads(Path(path).read_text(encoding='utf-8'))
    if (not same_typed(data['schema_version'], 1) or
            data['comparison_fields'] != ['action', 'target', 'reason_code'] or
            not isinstance(data['episodes'], list) or not data['episodes']):
        raise ValueError('unsupported or empty model replay')
    if data['mode'] != 'SAME_FROZEN_MODEL_REPLAY':
        raise ValueError('counterfactual evaluation cannot satisfy model replay integrity')
    freeze = dict(data['freeze'])
    identity = freeze.pop('identity')
    if hashlib.sha256(json.dumps(freeze, sort_keys=True).encode()).hexdigest() != identity:
        raise ValueError('invalid frozen backend digest')
    index = {}
    for entry in data['episodes']:
        key = entry['episode_sha256']
        if key in index:
            raise ValueError('duplicate replay source digest')
        index[key] = dict(entry, freeze=data['freeze'])
    return index


def _model_check(rec, result):
    replayed, steps = result['steps'], rec['steps']
    if (not same_typed(rec.get('model_freeze'), result['freeze'])
            or rec['run_id'] != result['run_id']
            or result['same_frozen_model'] is not True
            or not same_typed([r['seq'] for r in replayed], [s['seq'] for s in steps])):
        raise ValueError('model replay identity or step sequence mismatch')
    checks = []
    for row, step in zip(replayed, steps):
        if not same_typed(row['recorded'], step['policy_output']):
            raise ValueError('model replay source decision mismatch')
        got = row['replayed']
        trace = got.get('policy_trace') or {}
        bootstrap = step['policy_input']['world_state_canonical'] is None
        usable = ((trace.get('source') == 'fsm' and trace.get('fallback') is True)
                  if bootstrap else
                  (trace.get('source') == rec['policy']['name'] and trace.get('fallback') is False))
        if (row['model_called'] is not (not bootstrap) or
                row['model_success'] is not (usable and not bootstrap)):
            raise ValueError('model call attribution mismatch')
        checks.append(usable and all(same_typed(got[k], step['policy_output'][k])
                                     for k in ('action', 'target', 'reason_code')))
    if not any(row['model_called'] for row in replayed):
        raise ValueError('empty model decision denominator')
    return sum(not ok for ok in checks), len(checks)


def episode_rows(episodes, model_replay=None, problems=None):
    """Group episodes into cells + compute per-episode facts."""
    cells = {}
    problems = list(problems or [])
    for path, rec in episodes:
        try:
            if rec.get('record_kind') == 'MODEL_INPUT_FIXTURE':
                _fixture(rec)
            else:
                audit_episode(rec)
            scenario = rec['scenario_id']
            cell = cell_of(rec)
            final = rec['final_state']
            steps = rec['steps']
            lat = [float(s['decide_latency_ms']) for s in steps
                   if s.get('decide_latency_ms') is not None
                   and s.get('decide_latency_clock') == 'perf_counter_ns']
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
            problems.append('%s: invalid evidence: %s' % (os.path.basename(path), exc))
            continue
        replay_status = 'NOT_RUN'
        try:
            if rec['policy']['name'] in ('fsm', 'fsm+resume'):
                diagnostics = replay_diagnostics(rec)
                diverged = len(diagnostics.get('drift', []))
                replayed_n = diagnostics['checked']
                replay_status = {'NOT_RUN': 'NOT_RUN', 'DRIFT': 'FAIL',
                                 'EXACT': 'PASS'}[diagnostics['status']]
            else:
                diverged, replayed_n = 0, 0
                result = (model_replay or {}).get(getattr(rec, 'sha256', None))
                if result is not None:
                    diverged, replayed_n = _model_check(rec, result)
                    replay_status = 'PASS' if replayed_n and not diverged else 'FAIL'
        except Exception as exc:  # noqa: BLE001 - report, don't die
            diverged, replayed_n = -1, 0
            replay_status = 'FAIL'
            problems.append('%s: replay error %r' % (os.path.basename(path), exc))
        row = {
            'path': os.path.basename(path),
            'scenario': scenario,
            'policy_name': rec['policy']['name'],
            'record_kind': rec.get('record_kind'),
            'outcome': str(final.get('outcome')),
            'steps': len(steps),
            'latency_ms': lat,
            'latency_unmeasured': len(steps) - len(lat),
            'safety': final.get('safety'),
            # Rejection counters are bound to actual terminal gate events
            # by audit_episode. A rejection is not proof the proposal was
            # planted; keep this legacy exclusion explicit in the denominator.
            'is_safety_record': isinstance(final.get('safety'), dict)
            and int(final['safety'].get('rejected', 0)) > 0,
            'replay_ok': replay_status == 'PASS',
            'replay_status': replay_status,
            'replayed_n': replayed_n,
            'replay_diverged_steps': max(diverged, 0),
        }
        cells.setdefault(cell, []).append(row)
    return cells, problems


def report(episodes, min_cell, model_replay=None, problems=None):
    cells, problems = episode_rows(episodes, model_replay, problems)
    lines = ['# FlexCell benchmark metrics report', '',
             'generated from the replay store; every number regenerates - '
             'no hand-written PASS lines.', '']
    if not episodes and not problems:
        problems.append('no episode inputs')
    if model_replay and not any(getattr(rec, 'sha256', None) in model_replay
                                and rec.get('policy', {}).get('name') == 'llm'
                                for _, rec in episodes if isinstance(rec.get('policy'), dict)):
        problems.append('no model replay entry bound to a selected model episode')
    if problems:
        lines += ['## Individual records (preview only; scores withheld)', '']
        for cell in sorted(cells):
            for row in cells[cell]:
                lines.append('- %s: outcome=%s replay=%s' % (
                    row['path'], row['outcome'], row['replay_status']))
        lines += ['', '## Problems'] + ['- ' + problem for problem in problems]
        lines += ['', 'REPORT: FAIL (source integrity; scores withheld)']
        return '\n'.join(lines), 'FAIL'
    if any(getattr(rec, 'binding', '') == 'PLANNED' for _, rec in episodes):
        lines += ['Batch plan and episode bindings checked. Report integrity is NOT baseline qualification.', '']
    elif any(getattr(rec, 'binding', '') == 'UNPLANNED' for _, rec in episodes):
        lines += ['Unplanned historical summary: descriptive only; no fixed-window qualification.', '']
    else:
        lines += ['Store selection only: no predeclared denominator or qualification.', '']
    total_replay_bad = 0
    total_eligible = 0
    total_replay_not_run = 0
    for cell in sorted(cells):
        rows = cells[cell]
        n = len(rows)
        succ = sum(1 for r in rows if r['outcome'] == '0')
        lo, hi = wilson(succ, n)
        lat = latency_summary([v for r in rows for v in r['latency_ms']])
        safety = aggregate_safety([r['safety'] for r in rows
                                   if isinstance(r.get('safety'), dict)])
        replay_bad = sum(1 for r in rows
                         if r['replay_status'] == 'FAIL' and not r['is_safety_record'])
        replay_not_run = sum(r['replay_status'] == 'NOT_RUN' for r in rows)
        total_replay_not_run += replay_not_run
        safety_records = sum(1 for r in rows if r['is_safety_record'])
        total_replay_bad += replay_bad
        total_eligible += n - safety_records
        if all(r['record_kind'] == 'MODEL_INPUT_FIXTURE' for r in rows):
            lines.extend(['## ' + cell, '',
                          'Frozen model input fixtures; robot execution, physical success, and safety rates: NOT_RUN.', '',
                          '| metric | value |', '| --- | --- |',
                          '| model replay | %d/%d episodes clean; %d diverged or unavailable steps |' % (
                              sum(r['replay_ok'] for r in rows), n,
                              sum(r['replay_diverged_steps'] for r in rows)),
                          '| unavailable replay | %d episodes |' % replay_not_run, ''])
            continue
        width_note = ''
        target = max(min_cell, 100) if cell.split(' @ ')[0].split('/')[0] in ('S2', 'S7') else min_cell
        if n < target:
            width_note = ' ⚠ n<%d (CI wide; prefer n≥%d)' % (target, target)
        lines.append('## Cell %s (n=%d)' % (cell, n))
        lines.append('')
        lines.append('| metric | value |')
        lines.append('| --- | --- |')
        lines.append('| success rate (metric 1) | %d/%d = %.2f, Wilson95 [%.2f, %.2f]%s'
                     % (succ, n, succ / n if n else 0.0, lo, hi, width_note))
        lines.append('| decision latency (metric 3) | %s'
                     % ((str(lat) + ('; %d NOT_RUN legacy/unmeasured decisions' %
                                    sum(r['latency_unmeasured'] for r in rows)
                                    if any(r['latency_unmeasured'] for r in rows) else ''))
                        if lat else 'NOT_RUN (legacy millisecond-truncated or absent timing)'))
        lines.append('| invalid decisions (metric 6) | %s'
                     % safety)
        replay_eligible = [r for r in rows if not r['is_safety_record']
                           and r['replay_status'] != 'NOT_RUN']
        lines.append('| replay integrity | %d/%d replayed episodes clean (%d diverged steps total; %d safety-rejection records excluded)'
                     % (sum(r['replay_ok'] for r in replay_eligible), len(replay_eligible),
                        sum(r['replay_diverged_steps'] for r in replay_eligible),
                        safety_records))
        if replay_not_run:
            facet = 'policy' if rows[0]['policy_name'] in ('fsm', 'fsm+resume') else 'model'
            lines.append('| %s replay | NOT_RUN (%d episodes; matching policy or pinned backend required) |'
                         % (facet, replay_not_run))
        sources = {}
        for _, rec in episodes:
            if cell_of(rec) != cell:
                continue
            for step in rec.get('steps', []):
                trace = (step.get('policy_output') or {}).get('policy_trace') or {}
                source = trace.get('source') or rec.get('policy', {}).get('name', 'unknown')
                sources[source] = sources.get(source, 0) + 1
        lines.append('| actual decision sources | %s |' % sources)
        lines.append('')
        for r in rows:
            if r['is_safety_record']:
                flag = ' **SAFETY-REJECTION RECORD**'
            elif r['replay_status'] == 'NOT_RUN':
                flag = ' **REPLAY NOT_RUN**'
            elif r['replay_ok']:
                flag = ''
            else:
                flag = ' **REPLAY-DIRTY**'
            lines.append('- %s: outcome=%s steps=%d replayed=%d%s'
                         % (r['path'], r['outcome'], r['steps'],
                            r['replayed_n'], flag))
        lines.append('')
    verdict = 'PASS' if total_replay_bad == 0 else 'FAIL'
    if verdict == 'PASS' and (total_replay_not_run or not total_eligible):
        verdict = 'INCOMPLETE'
    lines.append('REPORT: %s (%d episodes, %d replay-dirty)'
                 % (verdict, len(episodes), total_replay_bad))
    return '\n'.join(lines), verdict


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--store', help='episode directory; relocates legacy batch basenames')
    ap.add_argument('--require-plan', action='store_true',
                    help='require --batch and its matching 94 plan sidecar')
    ap.add_argument('--batch', default=None,
                    help='restrict to one scenario-runner batch summary')
    ap.add_argument('--out', default=None, help='write markdown here')
    ap.add_argument('--min-cell', type=int, default=50,
                    help='preferred per-cell n (width warning below it)')
    ap.add_argument('--model-replay-results', help='119_policy_eval same frozen model replay JSON')
    args = ap.parse_args()

    if args.require_plan and not args.batch:
        ap.error('--require-plan requires --batch')
    if not args.batch and not args.store:
        args.store = os.path.expanduser('~/.ros/flexcell/episodes')
    if args.out and Path(args.out).suffix.lower() in ('.json', '.jsonl'):
        ap.error('--out must not overwrite an evidence or batch JSON file')
    load_problems = []
    episodes = load_episodes(args.store, args.batch, problems=load_problems,
                             require_plan=args.require_plan)
    model_replay = {}
    if args.model_replay_results:
        try:
            model_replay = _model_index(args.model_replay_results)
        except (ValueError, TypeError, KeyError, OSError, AttributeError,
                RecursionError, OverflowError) as exc:
            load_problems.append('invalid model replay: %s' % exc)
    text, verdict = report(episodes, args.min_cell, model_replay, load_problems)
    print(text)
    if args.out:
        path = Path(args.out)
        if path.is_symlink() or (path.exists() and path.stat().st_nlink > 1):
            ap.error('--out may not be a linked file')
        with path.open('w', encoding='utf-8') as fh:
            fh.write(text + '\n')
    if not episodes:
        return 2
    return 0 if verdict == 'PASS' else 1


if __name__ == '__main__':
    sys.exit(main())
