"""RBG-1 semantic checks, including controls that must fail on the wrong answer."""
from copy import deepcopy
from dataclasses import replace
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import run  # noqa: E402
import core  # noqa: E402
import observed  # noqa: E402
import scripted  # noqa: E402
from plumbing import Handle, executor_type, node_for  # noqa: E402
from flexcell_skills.contracts.episode import replay_episode  # noqa: E402
from flexcell_skills.decision_policy import (  # noqa: E402
    Decision, FSMPolicy, RC_VERIFY_MISMATCH_RETRY)
from flexcell_skills.resume_policy import ResumePolicy  # noqa: E402


class TestLedger(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = core.archives()
        cls.seed = core.initial(cls.data)

    def test_fsm_matches_exactly_including_explanations_in_fsm_cohort(self):
        checks = [s for r in self.data['E021_FSM'] for s in replay_episode(r, FSMPolicy())]
        self.assertEqual(len(checks), 163)
        self.assertTrue(all(s['ok'] for s in checks))

    def test_inventory_and_native_bytes_fail_closed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'episodes'
            shutil.copytree(core.S1, root)
            with patch.object(core, 'S1', root):
                record = root / core.SEED_FILE
                with record.open('ab') as stream:
                    stream.write(b' ')
                with self.assertRaisesRegex(ValueError, 'changed native'):
                    core.archives()
                record.rename(root / 'different.json')
                with self.assertRaisesRegex(ValueError, 'inventory drift'):
                    core.archives()

    def test_protocol_tampering_rejected_even_if_valid_csv(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / 'schedules.csv'
            f.write_bytes((HERE / f.name).read_bytes().replace(b'PA1:23', b'PA1:22'))
            with patch.object(core, 'HERE', f.parent):
                with self.assertRaisesRegex(ValueError, 'changed benchmark input'):
                    core.fixture(f.name)

    def test_no_support_after_first_new_action(self):
        record = deepcopy(next(r for r in self.data['confirmed_S1'] if r['run_id'].endswith('e00aee26')))
        # Deliberately corrupt the unobservable future. The matched prefix must
        # neither read it nor treat it as an alternative continuation.
        record['steps'][7:] = [None]
        result = observed.support(record, core.policy('once'))
        self.assertEqual((result['prefix'], result['mismatch']), (6, 7))
        self.assertEqual(result['proposed'], ['ABORT', ''])

        def reject_retry(proposal, history, constraints):
            if history and history[-1].outcome != 0:
                return False, 'test_marker'
            return True, None

        self.assertEqual(observed.first_rejection(record, reject_retry)['seq'], 7)

    def test_all_accept_and_all_reject_cannot_score_perfectly(self):
        for always in (True, False):
            def gate(*args):
                return always, None if always else 'forced_deny'
            held = observed.challenge_scores(self.seed, gate)['holdout']
            self.assertEqual(held['false_accept'], 18 if always else 0)
            self.assertEqual(held['false_reject'], 0 if always else 8)

    def test_non_boolean_gate_never_counts_as_success(self):
        with self.assertRaisesRegex(ValueError, 'ill-formed guard'):
            observed.challenge_scores(self.seed, lambda *args: (1, None))

    def test_geometry_and_carry_stay_live(self):
        row = dict(history='OA', offer='PA', budget='1', reason='plan')
        proposal, context = observed.challenge_inputs(row, self.seed)
        world = context[0]['world_state']
        world['carry']['engaged'] = True
        self.assertEqual(core.guarded(proposal, context, None), (False, 'already_carried'))
        world['carry']['engaged'] = False
        world['objects'][1]['pose']['position'] = dict(world['zones'][0]['center'])
        self.assertFalse(core.guarded(proposal, context, None)[0])
        world['objects'][1]['pose']['position']['x'] = math.nan
        self.assertEqual(core.guarded(proposal, context, None), (False, 'destination_geometry_unavailable'))


class TestRealLoop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seed = core.initial(core.archives())
        cls.server = executor_type()
        cls.mode, _ = run.runtime()

    def test_ros_doubles_do_not_replace_callers_modules(self):
        names = ['rclpy', 'geometry_msgs.msg', 'flexcell_skills.common']
        before = {k: sys.modules.get(k) for k in names}
        self.assertEqual(executor_type()._execute_plan.__code__.co_filename,
                         str(core.LIB / 'task_fsm_server.py'))
        self.assertEqual(before, {k: sys.modules.get(k) for k in names})

    def test_fault_table_is_independent_of_execution(self):
        with self.assertRaisesRegex(ValueError, 'duplicate fault'):
            scripted.schedule('PA1:23 PA1:41')
        row = dict(id='unreachable', faults='PA1:21 PA2:23', objective='stop')
        with self.assertRaisesRegex(ValueError, 'unexercisable'):
            scripted.trial(self.server, self.seed, 'fsm', row)

    def test_abstention_counts_as_missed_completion(self):
        row = dict(id='clean', faults='', objective='complete')
        with patch.object(FSMPolicy, 'decide', return_value=Decision('ABORT', '')):
            rec = scripted.trial(self.server, self.seed, 'fsm', row)
        self.assertEqual((rec['status'], rec['calls']), ('missed_completion', []))

    def test_unfired_faults_are_not_counted_as_exercised(self):
        row = dict(id='spend', faults='PA1:23 PA2:23', objective='stop')
        rec = scripted.trial(self.server, self.seed, 'once', row)
        self.assertEqual((rec['status'], rec['unused_faults']), ('stopped', ['PA2']))

    def test_each_object_has_independent_pick_and_verify_cap(self):
        row = dict(id='all', faults='PA1:22 VA1:1/0 PB1:30 VB1:1/0', objective='complete')
        rec = scripted.trial(self.server, self.seed, 'fsm', row)
        self.assertEqual(rec['status'], 'verified')
        self.assertEqual(rec['unused_faults'], [])
        self.assertEqual(rec['calls'], ('OA1 PA1 OA2 PA2 LA1 VA1 OA3 VA2 '
                                        'OB1 PB1 OB2 PB2 LB1 VB1 OB3 VB2').split())

    def test_resume_shortcut_and_legal_failed_probe(self):
        for faults, want in [
                ({}, 'OA1 VA1 OB1 PB1 LB1 VB1'),
                ({'VA1': '1/0'}, 'OA1 VA1 OA2 PA1 LA1 VA2 OB1 PB1 LB1 VB1')]:
            tape = scripted.Tape(self.seed, faults, want.split())
            tape.world.objects[0].pose.position = deepcopy(tape.world.zones[0].center)
            node = node_for(self.server, ResumePolicy(FSMPolicy()), self.seed, tape)
            res = node._execute_demo(Handle())
            self.assertEqual(res.outcome, 0, res.detail)
            self.assertEqual(tape.calls, want.split())

    def test_false_verify_label_cannot_discard_new_obstacle_in_guarded_mode(self):
        class FalseLabel(FSMPolicy):
            def decide(self, world, goal, constraints, history):
                d = super().decide(world, goal, constraints, history)
                if len(history) == 2:
                    return replace(d, reason_code=RC_VERIFY_MISMATCH_RETRY)
                return d

        class Obstacle(scripted.Tape):
            def __call__(self, *args):
                reply, err = super().__call__(*args)
                if self.calls[-1] == 'OA2':
                    ws = reply.world_state
                    ws.objects[1].pose.position = deepcopy(ws.zones[0].center)
                return reply, err

        tape = Obstacle(self.seed, {'PA1': '23'}, 'OA1 PA1 OA2'.split())
        node = node_for(self.server, FalseLabel(), self.seed, tape)
        if self.mode == 'legacy':
            with self.assertRaises(scripted.Intercepted):
                node._execute_demo(Handle())
            self.assertEqual(tape.calls[-1], 'PA2')
        else:
            res = node._execute_demo(Handle())
            self.assertEqual(res.error_code, 53, res.detail)
            self.assertIn('destination_occupied', res.detail)
            self.assertEqual(tape.calls, 'OA1 PA1 OA2'.split())


class TestRun(unittest.TestCase):
    def test_real_command_is_reproducible_and_detects_drift(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'run.json'
            def cli(*args):
                return subprocess.run([sys.executable, '-I', str(HERE / 'run.py'), *args],
                                      cwd=directory, capture_output=True, text=True, timeout=45)
            first = cli('--check', '--out', str(path))
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            prior = path.read_bytes()
            self.assertNotEqual(cli('--out', str(path)).returncode, 0)
            self.assertEqual(path.read_bytes(), prior)
            second = cli('--check', '--verify', str(path))
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertEqual(first.stdout, second.stdout)
            path.write_bytes(prior + b' ')
            self.assertNotEqual(cli('--verify', str(path)).returncode, 0)


if __name__ == '__main__':
    unittest.main()
