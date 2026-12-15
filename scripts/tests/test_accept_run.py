#!/usr/bin/env python3
"""Offline sim_smoke acceptance tests. Nothing starts ROS or mutates a recording.

The ordinary and retry fixtures are unmodified slices of committed archives.
The multi-object, regrasp, already-placed and injected cases are *synthetic*
contract checks built from copies, never new simulation results.
"""
from contextlib import redirect_stderr, redirect_stdout
import copy
import io
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import accept_run  # noqa: E402


ARCHIVE = ROOT / 'setup/acceptance'
JOINT = 'joint_follow_20261029/follow_ef959c6.zip'
RETRY = 'mtc_main_failure_20261030/main_40919257769.zip'
SUCCESS = (
    (JOINT, 'trial-01/run-dde9c46f5e96'),
    (JOINT, 'trial-02/run-b558d7dadd39'),
    (RETRY, 'joint-window/trial-01/run-d4c755350e3a'),
    ('integrated_contact_20261030/window_bba0ae3.zip', 'trial-01/run-8260528c1fb7'),
    ('mtc_first_attempt_20261030/window_8df2390.zip', 'trial-01/run-e5868919f951'),
    ('preposition_world_20261031/raw-window.zip', 'window/trial-01/run-038b65f1b506'),
)
FAILURE = ('joint_place_failure_20261030/ci_40953343176.zip',
           'joint-window/trial-01/run-31479a42dbc0')
RESULT, TASK = 'result.json', 'skills/task_fsm.jsonl'
PICK, PLACE, VERIFY = [f'skills/{name}.jsonl' for name in ('pick', 'place', 'verify')]


def stage(run, sample=SUCCESS[0]):
    archive, prefix = sample
    (run / 'skills').mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(ARCHIVE / archive) as z:
        for path in [RESULT, 'params.yaml', PICK, PLACE, VERIFY, TASK]:
            name = prefix + '/' + path
            if name in z.namelist():
                (run / path).write_bytes(z.read(name))
    return run


def read(run, name):
    return json.loads((run / name).read_text())


def write(run, name, *records):
    (run / name).write_text(''.join(json.dumps(r) + '\n' for r in records))


def two_targets(run, regrasp=False):
    """Create a second assignment in test memory, not a simulator recording."""
    r, t = read(run, RESULT), read(run, TASK)
    other = copy.deepcopy(t)
    old_goal, new_goal = r['goal_pose'], [.25, .05, .0175]
    second_name = 'target_box_a' if regrasp else 'target_box_b'
    for path in (PICK, PLACE, VERIFY):
        raw = read(run, path)
        nxt = dict(raw, object_name=second_name, wall_ts=raw['wall_ts'] + 100,
                   evidence_id=raw['evidence_id'] + '-2')
        if path in (PLACE, VERIFY):
            point = 'box_after' if path == PLACE else 'measured'
            nxt[point] = [v-a+b for v, a, b in zip(raw[point], old_goal, new_goal)]
            if path == VERIFY:
                nxt['expected'] = new_goal
        write(run, path, raw, nxt)
    for step in other['steps']:
        if 'evidence_id' in step:
            step['evidence_id'] += '-2'
        if not regrasp:
            step['state'] = step['state'].replace('_A', '_B')
    other.update(place=new_goal, run_id='regrasp-2', goal_uuid='2'*32,
                 wall_ts=t['wall_ts']+100, evidence_id='task-2')
    if regrasp:
        task2 = dict(r['task'], goal_uuid=other['goal_uuid'], evidence_id='task-2')
        r.update(case='regrasp', task_regrasp=task2, regrasp_first_task_ok=True,
                 physical_tasks_dispatched=2, regrasp_goal_pose=new_goal)
        write(run, TASK, t, other)
    else:
        t['steps'] += other['steps']
        t['wall_ts'] = other['wall_ts']
        trace = t['fsm_trace'] + [s.replace('_A', '_B') for s in t['fsm_trace']]
        r.update(case='dual_object', zone_2_pose=new_goal)
        r['task'].update(action='demo', run_id=t['run_id'])
        for record in (t, r['task']):
            error = record.pop('final_position_error_m')
            record.pop('object_at_place')
            record.update(fsm_trace=trace, object_a_at_zone=True, object_b_at_zone=True,
                          zone_a_error_m=error, zone_b_error_m=error)
        (run / TASK).unlink()
        write(run, 'skills/demo_runs.jsonl', t)
    write(run, RESULT, r)


class AcceptRunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.run_dir = stage(self.root / 'run-first')

    def test_pass_reports_full_precision_not_text(self):
        report = accept_run.evaluate(self.run_dir)
        self.assertTrue(report['pass'], report['reasons'])
        self.assertEqual(report['run_dir'], str(self.run_dir.resolve()))
        self.assertEqual(report['metrics'], {
            'final_error_mm': 24.727548, 'place_drop_mm': 24.762219,
            'verify_error_mm': 24.727548, 'place_verify_delta_mm': .034671,
            'settle_shift_mm': .050003, 'lift_mm': 119.825677})
        self.assertEqual(report['assignments'][0]['path'], 'MEASURED_RELEASE')

    def test_every_complete_committed_sim_smoke_slice_and_one_real_failure(self):
        for i, source in enumerate(SUCCESS):
            with self.subTest(source=source):
                report = accept_run.evaluate(stage(self.root / str(i), source))
                self.assertTrue(report['pass'], report['reasons'])
                self.assertEqual(report['assignments'][0]['failed_attempts'], int(i == 2))
        failure = accept_run.evaluate(stage(self.root / 'failed', FAILURE))
        self.assertFalse(failure['pass'])
        self.assertIn('ROBOT_FAILURE', failure['reasons'][0])

    def test_missing_result_json_is_rejected(self):
        (self.run_dir / RESULT).unlink()
        report = accept_run.evaluate(self.run_dir)
        self.assertFalse(report['pass'])
        self.assertIn('missing result.json', report['reasons'])

    def test_missing_any_required_file_is_not_a_pass(self):
        for path in ('params.yaml', TASK, PICK, PLACE, VERIFY):
            with self.subTest(path=path):
                run = stage(self.root / Path(path).stem)
                (run / path).unlink()
                report = accept_run.evaluate(run)
                self.assertFalse(report['pass'])
                self.assertEqual(report['status'], 'INSUFFICIENT_EVIDENCE')

    def test_detail_only_legacy_pair_cannot_pass(self):
        run = self.run_dir
        write(run, RESULT, dict(status='PASS', task=dict(
            outcome='OUTCOME_SUCCEEDED', error_code='ERR_NONE', final_position_error_m=.012)))
        write(run, PLACE, dict(detail='placed target_box_a: drop error 0.012m'))
        write(run, VERIFY, dict(detail='measured within 0.060m of expected (err=0.0120)'))
        report = accept_run.evaluate(run)
        self.assertFalse(report['pass'])
        self.assertEqual(report['status'], 'INSUFFICIENT_EVIDENCE')

    def test_wrong_task_or_skill_flags_rejected(self):
        cases = [
            (RESULT, {'status': 'ROBOT_FAILURE'}), (RESULT, {'case': 'gate_refusal'}),
            ('task', {'goal_uuid': 'bad'}), ('task', {'skip_verify': True}),
            ('task', {'error_code': 'ERR_MOTION_FAILED'}), ('task', {'outcome_val': False}),
            ('task', {'residual_carry': True}), ('task', {'carry_state_unknown': True}),
            ('task', {'object_at_place': False}), ('task', {'final_position_error_m': .03}),
            (PLACE, {'released': False}), (PLACE, {'carry_release_confirmed': False}),
            (PLACE, {'motion_error_code': 10}), (PLACE, {'place_error_m': -.001}),
            (VERIFY, {'measured': [.23, -.15, .0175]}), (VERIFY, {'tolerance_m': 1.0}),
            (VERIFY, {'object_name': 'target_box_b'}), (VERIFY, {'evidence_id': 'stale'}),
            (VERIFY, {'verified': False, 'status': 2, 'outcome': '1'}),
            (VERIFY, {'status': True}), (VERIFY, {'verified': 1}),
            (VERIFY, {'error_code': False}), (VERIFY, {'wall_ts': 0}),
            (PICK, {'box_rise_m': -.1}), (PICK, {'injected': True}),
        ]
        for i, (field, change) in enumerate(cases):
            with self.subTest(field=field, change=change):
                run = stage(self.root / str(i))
                path = RESULT if field == 'task' else field
                raw = read(run, path)
                (raw['task'] if field == 'task' else raw).update(change)
                write(run, path, raw)
                self.assertFalse(accept_run.evaluate(run)['pass'])

    def test_false_success_even_when_scalar_distances_agree(self):
        # Both are exactly 100 mm out on the same side of a 60 mm zone.
        run = self.run_dir
        xyz = [.22, -.15, .0175]
        write(run, PLACE, dict(read(run, PLACE), box_after=xyz, place_error_m=.100))
        write(run, VERIFY, dict(read(run, VERIFY), measured=xyz, position_error_m=.100))
        self.assertIn('outside tolerance', ' '.join(accept_run.evaluate(run)['reasons']))

    def test_place_verify_disagreement_in_vector_not_radius(self):
        # Opposite sides of the goal, equal radius. Comparing only errors gives zero.
        run = self.run_dir
        v = read(run, VERIFY)
        reflected = [2*g-x for g, x in zip(v['expected'], v['measured'])]
        p = dict(read(run, PLACE), box_after=reflected, place_error_m=v['position_error_m'])
        write(run, PLACE, p)
        self.assertIn('place/verify disagree', ' '.join(accept_run.evaluate(run)['reasons']))
        report = accept_run.evaluate(run, max_delta_mm=50.)
        self.assertTrue(report['pass'])
        self.assertEqual(report['metrics']['place_verify_delta_mm'], 0.)
        self.assertEqual(report['metrics']['settle_shift_mm'], 49.455096)

    def test_numeric_and_configuration_integrity(self):
        for i, val in enumerate([True, None, -1, float('inf'), float('nan'), '0.02', 10**400]):
            with self.subTest(value=val):
                run = stage(self.root / str(i))
                write(run, VERIFY, dict(read(run, VERIFY), position_error_m=val))
                self.assertFalse(accept_run.evaluate(run)['pass'])
        params = self.run_dir / 'params.yaml'
        params.write_text(params.read_text().replace('box_follow_min_m: 0.03', 'box_follow_min_m: 0.01'))
        self.assertIn('profile', ' '.join(accept_run.evaluate(self.run_dir)['reasons']))

    def test_missing_early_assignment_not_hidden_by_final_success(self):
        for i, regrasp in enumerate([False, True]):
            with self.subTest(regrasp=regrasp):
                run = stage(self.root / str(i))
                two_targets(run, regrasp)
                report = accept_run.evaluate(run)
                self.assertTrue(report['pass'], report['reasons'])
                self.assertEqual(len(report['assignments']), 2)
                self.assertIsNone(report['metrics']['verify_error_mm'])
                first, last = accept_run.rows(run / VERIFY)
                write(run, VERIFY, dict(first, verified=False), last)
                self.assertFalse(accept_run.evaluate(run)['pass'])
                write(run, VERIFY, last)
                self.assertFalse(accept_run.evaluate(run)['pass'])
                write(run, VERIFY, last, first)
                self.assertFalse(accept_run.evaluate(run)['pass'])

    def test_recovery_requires_linked_failure_and_observation(self):
        run = stage(self.root / 'retry', SUCCESS[2])
        result = read(run, RESULT)
        result.update(case='recovery_once')
        write(run, RESULT, result)
        self.assertFalse(accept_run.evaluate(run)['pass'])
        p1, p2 = accept_run.rows(run / PICK)
        write(run, PICK, dict(p1, injected=True, error_code=23), p2)
        log = read(run, TASK)
        log['steps'][1]['error_code'] = 23
        write(run, TASK, log)
        self.assertTrue(accept_run.evaluate(run)['pass'])
        del log['steps'][2]
        write(run, TASK, log)
        self.assertIn('re-observation', ' '.join(accept_run.evaluate(run)['reasons']))

    def test_verify_only_path_does_not_claim_a_lift(self):
        run = self.run_dir
        result, log = read(run, RESULT), read(run, TASK)
        log['steps'] = [log['steps'][0], log['steps'][-1]]
        log['fsm_trace'] = result['task']['fsm_trace'] = [log['fsm_trace'][-1]]
        write(run, RESULT, result)
        write(run, TASK, log)
        (run / PICK).unlink()
        (run / PLACE).unlink()
        self.assertFalse(accept_run.evaluate(run)['pass'])
        write(run, RESULT, dict(result, case='already_placed'))
        report = accept_run.evaluate(run)
        self.assertTrue(report['pass'], report['reasons'])
        self.assertEqual(report['assignments'][0]['path'], 'VERIFY_ONLY')
        self.assertIsNone(report['metrics']['lift_mm'])

    def test_extra_truncated_and_duplicate_rows_fail_closed(self):
        for i, line in enumerate([b'{', b'{"a":1,"a":2}', b'null', b'\xff',
                                  (self.run_dir / VERIFY).read_bytes()]):
            for first in (True, False):
                with self.subTest(i=i, first=first):
                    path = stage(self.root / f'{i}-{first}') / VERIFY
                    good = path.read_bytes()
                    path.write_bytes(line+b'\n'+good if first else good+b'\n'+line)
                    self.assertFalse(accept_run.evaluate(path.parents[1])['pass'])

    def test_window_dir_with_one_run_is_resolved_but_two_are_rejected(self):
        report = accept_run.evaluate(self.root)
        self.assertTrue(report['pass'])
        self.assertEqual(report['run_dir'], str(self.run_dir.resolve()))
        stage(self.root / 'run-second')
        report = accept_run.evaluate(self.root)
        self.assertFalse(report['pass'])
        self.assertIn('multiple run-*', report['reasons'][0])

    def test_cli_line_json_and_exit_codes(self):
        good = self.run_dir
        bad = stage(self.root / 'failed', FAILURE)
        out = io.StringIO()
        report = self.root / 'report.json'
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            self.assertEqual(accept_run.main([str(good)]), 0)
            self.assertEqual(accept_run.main([str(bad)]), 1)
            self.assertEqual(accept_run.main([str(self.root / 'missing')]), 2)
            self.assertEqual(accept_run.main([str(good), '--json', str(report)]), 0)
            self.assertEqual(accept_run.main([str(good), '--json', str(good / RESULT)]), 2)
        self.assertTrue(out.getvalue().startswith('ACCEPT PASS '))
        self.assertTrue(json.loads(report.read_text())['pass'])
        self.assertTrue(accept_run.evaluate(good)['pass'])
        for value in (-1, math.nan, math.inf, True):
            with self.assertRaises(ValueError):
                accept_run.evaluate(good, value)


if __name__ == '__main__':
    unittest.main()
