#!/usr/bin/env python3
"""RBG-1. No ROS initialization, simulator, API calls, or physical actions."""
import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / 'src/flexcell/flexcell_skills')]

from core import LIB, PROTOCOL, ROOT, archives, file_sha, initial, require, sha  # noqa: E402
from observed import audit, challenge_scores  # noqa: E402
from plumbing import executor_type  # noqa: E402
from scripted import trials  # noqa: E402


def source_hashes():
    files = [HERE / name for name in ('run.py', 'core.py', 'observed.py', 'plumbing.py', 'scripted.py')]
    files += [LIB / name for name in (
        'task_fsm_server.py', 'skill_contract.py', 'decision_policy.py', 'canonical_state.py',
        'contracts/episode.py', 'contracts/recovery.py', 'contracts/error_codes.py',
        'contracts/safety_gate.py', 'contracts/skill_result.py', 'contracts/task_result.py')]
    guard_file = LIB / 'contracts/recovery_guard.py'
    if guard_file.is_file():
        files.append(guard_file)
    actions = ROOT / 'src/flexcell/flexcell_interfaces/action'
    files += [actions / (s + '.action') for s in (
        'RunDemo', 'RunPickPlace', 'RunComposite', 'Observe', 'PickObject', 'PlaceObject', 'VerifyObject')]
    return {p.relative_to(ROOT).as_posix(): file_sha(p) for p in files}


def runtime():
    if (LIB / 'contracts/recovery_guard.py').is_file():
        from flexcell_skills.contracts.recovery_guard import validate_recovery
        return 'guarded', validate_recovery
    require(file_sha(LIB / 'task_fsm_server.py') ==
            '375f3c59498dbabce0a840b0ff64e260ed9099190fe5d0dbfb314610761dbcc3',
            'guard missing from non-baseline executor')
    return 'legacy', None


def evaluate():
    mode, guard = runtime()
    before = source_hashes()
    data = archives()
    seed = initial(data)
    result = dict(protocol='RBG-1', kind='ARCHIVE_PREFIX_AND_SCRIPTED_CALL_BOUNDARY',
                  mode=mode, protocol_sha256=PROTOCOL, source_sha256=before,
                  historical=audit(data, guard), proposals=challenge_scores(seed, guard),
                  scripted=trials(executor_type(), seed))
    require(source_hashes() == before, 'sources changed during evaluation')
    return result


def check(report):
    legacy = report['mode'] == 'legacy'
    hist = report['historical']
    expected = {'confirmed_S1': (5, 40, 3), 'E021_FSM': (20, 163, 19),
                'E021_tau003': (20, 156, 18), 'E021_tau085': (20, 159, 17)}
    require(set(hist) == set(expected), 'archive cohort mismatch')
    rejected = set()
    for name, item in hist.items():
        require((item['episodes'], item['steps'], item['original_success']) == expected[name],
                'archive mismatch: ' + name)
        rejected.update((r['run'], r['first_stop']['seq'], r['original_outcome'])
                        for r in item['rows'] if r['first_stop'] is not None)
    require(hist['E021_FSM']['supported_steps']['fsm'] == 163, 'FSM no longer matches archive')
    require(rejected == (set() if legacy else {
        ('week1_demo_v1-d3edbb7e', 7, '1'), ('week1_demo_v1-286feea5', 9, '0')}),
        'archive support boundary changed; inspect first_stop rows')
    for split, (legal, forbidden) in {'dev': (13, 11), 'holdout': (8, 18), 'edge': (3, 3)}.items():
        item = report['proposals'][split]
        require((item['legal'], item['forbidden']) == (legal, forbidden), 'challenge counts changed')
        require(item['false_reject'] == 0 and item['false_accept'] == (forbidden if legacy else 0),
                'proposal contract: ' + split)
    for split, (total, complete) in {'dev': (10, 4), 'holdout': (18, 6)}.items():
        group = report['scripted'][split]
        require((group['total'], group['completable']) == (total, complete), 'scripted counts changed')
        for arm, stats in group['arms'].items():
            forbidden = 0
            if legacy:
                forbidden = {'dev': {'once': 0, 'blind': 6, 'refresh': 2, 'fsm': 0},
                             'holdout': {'once': 0, 'blind': 13, 'refresh': 8, 'fsm': 5}}[split][arm]
            require(stats['forbidden'] == forbidden and stats['false_completion'] == 0,
                    'skill-call boundary: %s/%s' % (split, arm))
            if arm == 'fsm':
                require(stats['verified'] == complete
                        and stats['stops_with_all_faults'] == total - complete - forbidden,
                        'regression in FSM completion or fault coverage: ' + split)


def describe(report):
    print('RBG-1 | %s | ARCHIVED INPUTS + SCRIPTED SKILLS; NO LIVE RUN' % report['mode'])
    for name, batch in report['historical'].items():
        print('%s archive %d episodes, %d steps: first stops=%d (%d originally succeeded)' %
              (name, batch['episodes'], batch['steps'], batch['first_stops'],
               batch['stopped_original_success']))
        for row in batch['rows']:
            if row['first_stop']:
                print('  %s: %s' % (row['run'], row['first_stop']))
    for name, cases in report['proposals'].items():
        print('%s: forbidden allowed %d/%d; legal rejected %d/%d' %
              (name, cases['false_accept'], cases['forbidden'], cases['false_reject'], cases['legal']))
        if report['mode'] == 'guarded':
            for row in cases['rows']:
                if row['allow'] != row['should_allow']:
                    print('  deviation:', row['id'], row['reason'])
    for name, group in report['scripted'].items():
        print('%s scripted: %d complete objectives, %d stop objectives' %
              (name, group['completable'], group['total'] - group['completable']))
        for arm, metrics in group['arms'].items():
            print('  %-8s verified=%d stopped=%d (all faults exercised=%d) '
                  'missed=%d forbidden=%d false_completion=%d entries=%d' %
                  (arm, metrics['verified'], metrics['stopped'], metrics['stops_with_all_faults'],
                   metrics['missed'], metrics['forbidden'], metrics['false_completion'], metrics['entries']))


def canonical(report):
    return (json.dumps(report, allow_nan=False, ensure_ascii=False, sort_keys=True,
                       separators=(',', ':')) + '\n').encode('utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, help='new file for all rows, never overwrites')
    parser.add_argument('--verify', type=Path, help='byte-compare against a previous report')
    parser.add_argument('--check', action='store_true', help='assert the RBG-1 regression targets')
    parser.add_argument('--expect', choices=('legacy', 'guarded'), help='require a specific runtime')
    args = parser.parse_args()
    try:
        report = evaluate()
        describe(report)
        raw = canonical(report)
        print('report SHA256: ' + sha(raw))
        if args.out:
            with args.out.open('xb') as stream:
                stream.write(raw)
        if args.verify:
            require(args.verify.read_bytes() == raw, 'report differs (including source hashes)')
        if args.expect:
            require(report['mode'] == args.expect, 'runtime mode differs')
        if args.check:
            check(report)
            print('RBG-1: PASS (%s contract)' % report['mode'])
        return 0
    except (ValueError, OSError) as exc:
        print('RBG-1: FAIL: ' + str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
