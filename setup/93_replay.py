#!/usr/bin/env python3
"""Offline policy-input replay and native episode reconciliation (issue #7).

  python3 setup/93_replay.py <file|directory> [--policy MOD:CLS]
  python3 setup/93_replay.py <file|directory> --audit [--json] [--require-replay]

Default: compare full decisions from a chosen policy against saved inputs.
--audit: check executor links and replay recognized FSM policies only. An honest
failed task can have consistent evidence. Model replay and Gazebo are NOT run.
Exit 0 = requested checks passed, 1 = drift or invalid evidence, 2 = usage/no files.
"""
import argparse
import hashlib
import importlib
import json
from pathlib import Path
import sys

from flexcell_skills.contracts.episode import (
    EPISODE_SCHEMA_VERSION, EPISODE_SCHEMA_VERSION_KEY, replay_episode)
from flexcell_skills.contracts.episode_audit import audit_episode, replay_diagnostics
from flexcell_skills.contracts.receipt_json import loads, same_typed


def load_policy(spec):
    mod, _, attr = spec.partition(':')
    cls = getattr(importlib.import_module(mod), attr)
    return cls()


def _episode(raw):
    data = loads(raw.decode('utf-8'))
    if not isinstance(data, dict) or not same_typed(
            data.get(EPISODE_SCHEMA_VERSION_KEY), EPISODE_SCHEMA_VERSION):
        raise ValueError('unsupported EpisodeSchemaVersion')
    if not isinstance(data.get('steps'), list) or not data['steps']:
        raise ValueError('no completed steps')
    if 'incomplete_step' in data:
        raise ValueError('interrupted or pending decision')
    return data


def _display(row):
    print('%s: %s' % (row['path'], row['check']))
    if 'error' in row:
        print('  ' + row['error'])
        return
    replay = row['replay']
    print('  terminal=%s history_links=%d policy=%s replay=%s (%d steps)' % (
        row['terminal'], row['history_links'], row['policy'], replay['status'], replay['checked']))
    for step in row['steps']:
        origin = step['observation_seq']
        print('  %2d %-8s %-16s source=%s%s input=%s %s code=%s' % (
            step['seq'], step['action'], step['target'], step['source'],
            '/fallback' if step['fallback'] else '',
            'obs#%s' % origin if origin is not None else 'bootstrap',
            step['event'], step['error_code']))
    for target, error in row['reported_error_m'].items():
        print('  reported %s: %.3f mm (tolerance %.3f mm)' % (
            target, 1000 * error, 1000 * row['tolerance_m']))
    for diff in replay.get('drift', []):
        print('  seq=%s: %s %s' % (diff['seq'], diff['category'], diff['fields']))
    for warning in row['warnings']:
        print('  note: ' + warning)


def _audit(files, args):
    rows = []
    runs, ids = set(), set()
    for file in files:
        row = dict(path=file.name, check='FAIL', chain='NOT_CHECKED')
        try:
            raw = file.read_bytes()
            row['sha256'] = hashlib.sha256(raw).hexdigest()
            record = _episode(raw)
            result = audit_episode(record)
            run, evidence = result['run_id'], result['evidence_id']
            if run in runs or (evidence and evidence in ids):
                raise ValueError('duplicate run_id or terminal evidence_id')
            runs.add(run)
            if evidence:
                ids.add(evidence)
            row.update(result, chain='CONSISTENT')
            row['replay'] = replay_diagnostics(record)
            status = row['replay']['status']
            if status == 'EXACT' or (status == 'NOT_RUN' and not args.require_replay):
                row['check'] = 'CONSISTENT'
        except Exception as exc:  # malformed evidence must fail, not drop a file
            if row['chain'] == 'NOT_CHECKED':
                row['chain'] = 'INVALID'
            row['error'] = '%s: %s' % (type(exc).__name__, str(exc)[:250])
        rows.append(row)
    ok = all(row['check'] == 'CONSISTENT' for row in rows)
    if args.json:
        print(json.dumps(dict(schema='episode-audit/v1', ok=ok, episodes=rows,
                              require_replay=args.require_replay, physics_replay='NOT_RUN'),
                         sort_keys=True, allow_nan=False))
    else:
        for row in rows:
            _display(row)
        print('EVIDENCE: %s (%d files; no model or physics replay)' % (
            'CONSISTENT' if ok else 'FAIL', len(rows)))
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('path', type=Path, help='episode .json file or a directory of them')
    group = ap.add_mutually_exclusive_group()
    group.add_argument('--policy', help='MOD:CLS for plain replay; default FSMPolicy')
    group.add_argument('--audit', action='store_true', help='reconcile native episode traces')
    ap.add_argument('--json', action='store_true', help='structured --audit output')
    ap.add_argument('--require-replay', action='store_true',
                    help='with --audit, fail if exact FSM replay was unavailable')
    args = ap.parse_args()
    if (args.json or args.require_replay) and not args.audit:
        ap.error('--json and --require-replay require --audit')
    files = sorted(args.path.glob('*.json')) if args.path.is_dir() else [args.path]
    if not files:
        print('REPLAY: no episode files found in %s' % args.path, file=sys.stderr)
        return 2
    if args.audit:
        return _audit(files, args)

    spec = args.policy or 'flexcell_skills.decision_policy:FSMPolicy'
    policy = load_policy(spec)
    print('comparing %d episode(s) with %s' % (len(files), spec))
    bad = 0
    for file in files:
        try:
            record = _episode(file.read_bytes())
            results = replay_episode(record, policy)
            fails = [r for r in results if not r['ok']]
            print('%s %s: %d steps, %d diverged %s' % (
                'REPLAY PASS' if not fails else 'REPLAY FAIL',
                file.name, len(results), len(fails),
                '' if not fails else fails[:2]))
            bad += len(fails)
        except Exception as exc:
            print('REPLAY FAIL %s: %s' % (file.name, exc))
            bad += 1
    print('REPLAY: %s' % ('PASS' if bad == 0 else 'FAIL (%d errors or divergences)' % bad))
    return 0 if bad == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
