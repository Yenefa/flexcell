"""Read-only fixtures and mutation tests for native episode reconciliation."""

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from flexcell_skills.canonical_state import serialize_dict
from flexcell_skills.contracts.episode import replay_episode
from flexcell_skills.contracts.episode_audit import audit_episode, replay_diagnostics
from flexcell_skills.contracts.receipt_json import loads
from flexcell_skills.decision_policy import FSMPolicy

ROOT = Path(__file__).resolve().parents[4]
CLI = ROOT / 'setup' / '93_replay.py'
ACCEPTANCE = ROOT / 'setup' / 'acceptance'
LLM = ACCEPTANCE / 'm3_deepseek_20261001' / 'confirmed_release_s1' / 'episodes'
FSM = ACCEPTANCE / 'e021_native_recovery_20261024' / 'episodes'
HARDENING = ACCEPTANCE / 'hardening_20261002' / 'episodes'
S4 = (ACCEPTANCE / 'm3_online_v2_20260930' / 'fsm_s3_s4' / 'episodes' /
      'pick_place_v1_pick_place_v1-16d5aa87.json')


SINGLE = ACCEPTANCE / 'b2_hybrid_vs_fsm_20261109' / 'fsm' / 'episode.json'


def path_to(folder, suffix):
    return folder / ('week1_demo_v1_week1_demo_v1-%s.json' % suffix)


def read(folder=LLM, suffix='e00aee26'):
    return loads(path_to(folder, suffix).read_bytes())


def change_world(record, seq, function):
    pi = record['steps'][seq-1]['policy_input']
    envelope = loads(pi['world_state_canonical'])
    function(envelope['world_state'])
    pi['world_state_canonical'] = serialize_dict(envelope)


class TestEpisodeAudit(unittest.TestCase):
    def test_two_distinct_observations_can_share_a_revision(self):
        record = read()
        before = deepcopy(record)
        result = audit_episode(record)
        self.assertEqual(record, before)
        self.assertEqual(result['terminal'], 'VERIFIED')
        self.assertEqual(result['history_links'], 9)
        self.assertAlmostEqual(result['reported_error_m']['target_box_b'], 0.007921521)
        first, refresh, retry = result['steps'][5:8]
        self.assertEqual([first['event'], refresh['event'], retry['event']],
                         ['FAILED', 'OK', 'OK'])
        self.assertEqual((first['error_code'], retry['attempt']), (23, 2))
        self.assertEqual(first['revision'], retry['revision'])
        self.assertNotEqual(first['input_stamp'], retry['input_stamp'])
        self.assertEqual([first['observation_seq'], retry['observation_seq']], [5, 7])
        self.assertEqual(refresh['next_history_index'], 6)
        self.assertEqual(result['steps'][0]['source'], 'fsm')
        self.assertTrue(result['steps'][0]['fallback'])
        self.assertEqual(replay_diagnostics(record)['status'], 'NOT_RUN')

    def test_old_replay_alone_cannot_detect_rewritten_executor_evidence(self):
        record = read(FSM, '447a4923')
        record['steps'][1]['executor_result']['evidence_id'] = 'not-the-original'
        self.assertTrue(all(x['ok'] for x in replay_episode(record, FSMPolicy())))
        with self.assertRaisesRegex(ValueError, r'seq=3: history\[1\].evidence_id'):
            audit_episode(record)

    def test_saved_failure_and_cancellation_are_not_converted_to_success(self):
        aborted = audit_episode(read(FSM, '749d8acf'))
        self.assertEqual(aborted['terminal'], 'FAILED')
        self.assertEqual(aborted['steps'][-1]['event'], 'ABORT')
        self.assertEqual(audit_episode(read(HARDENING, '21dc7bb6'))['terminal'], 'CANCELED')
        denied = audit_episode(read(
            ACCEPTANCE / 'carry_velocity_20261001' / 's1_5_initial' / 'episodes', '34eb26bb'))
        self.assertEqual(denied['steps'][-1]['event'], 'SAFETY_REJECTED')
        self.assertIsNone(denied['steps'][-1]['attempt'])

    def test_typed_observe_failure_is_not_a_transport_failure(self):
        record = read(HARDENING, '467c5f6b')
        step = audit_episode(record)['steps'][0]
        self.assertEqual((step['outcome'], step['error_code']), (1, 3))
        sentinel = record['steps'][1]['policy_input']['history'][0]
        self.assertEqual((sentinel['outcome'], sentinel['error_code']), (255, -1))
        self.assertEqual(sentinel['evidence_id'], '')
        self.assertTrue(step['evidence_id'])

    def test_timeout_and_risk_are_visible_without_mislabeling_the_log(self):
        result = audit_episode(read(LLM, 'd3edbb7e'))
        self.assertEqual(result['steps'][5]['event'], 'NO_REPLY')
        self.assertIsNone(result['steps'][5]['outcome'])
        self.assertEqual(result['terminal'], 'FAILED')
        self.assertIn('seq=8: repeated PICK without a recoverable failure', result['warnings'])

    def test_text_only_drift_still_fails_strict_policy_replay(self):
        record = loads(S4.read_bytes())
        self.assertEqual(audit_episode(record)['terminal'], 'FAILED')
        self.assertEqual(replay_diagnostics(record), dict(
            status='DRIFT', checked=4,
            drift=[dict(seq=4, fields=['explanation'], category='EXPLANATION_ONLY')]))

    def test_semantic_drift_and_bool_numeric_alias_are_not_text_drift(self):
        for key, value in [('target', 'target_box_b'), ('confidence', True)]:
            record = read(FSM, '447a4923')
            record['steps'][0]['policy_output'][key] = value
            drift = replay_diagnostics(record)['drift'][0]
            self.assertEqual(drift['category'], 'DECISION_OR_TRACE')
            self.assertEqual(drift['fields'], [key])

    def test_unverified_suffix_cannot_be_removed_even_with_adjusted_counts(self):
        record = read()
        record['steps'].pop()
        record['final_state']['safety']['evaluated'] = 9
        with self.assertRaisesRegex(ValueError, 'missing verification'):
            audit_episode(record)

    def test_reject_world_substitution_and_unrelated_pose_changes(self):
        for seq, change in [
            (3, lambda w: w['carry'].update(engaged=False)),
            (4, lambda w: w['objects'][1]['pose']['position'].update(z=0.99)),
            (5, lambda w: w.update(revision=41)),
            (7, lambda w: w.update(source='synthetic')),
            (9, lambda w: w['carry'].update(object_id='target_box_a')),
        ]:
            with self.subTest(seq=seq):
                record = read()
                change_world(record, seq, change)
                with self.assertRaisesRegex(ValueError, 'world changed'):
                    audit_episode(record)

    def test_observe_required_world_and_canonical_json(self):
        original = read()['steps'][1]['policy_input']['world_state_canonical']
        for damaged in (None, ' '+original, original.replace('Version":2', 'Version":true'),
                        original.replace('Version":2', 'Version":2,"WorldStateSchemaVersion":2')):
            record = read()
            record['steps'][1]['policy_input']['world_state_canonical'] = damaged
            with self.assertRaises(ValueError):
                audit_episode(record)

    def test_invalid_types_ids_goals_budgets_history_and_terminals(self):
        for path, value in [
            (('EpisodeSchemaVersion',), True),
            (('incomplete_step',), {}),
            (('record_kind',), 'MODEL_INPUT_FIXTURE'),
            (('steps',), []),
            (('steps', 0, 'seq'), True),
            (('steps', 1, 'policy_input', 'goal', 'scenario_id'), 'wrong-goal'),
            (('steps', 2, 'policy_input', 'constraints', 'recovery_budget'), 0),
            (('steps', 6, 'policy_input', 'history', 0, 'outcome'), False),
            (('steps', 7, 'policy_input', 'history', 5, 'attempt'), 99),
            (('steps', 7, 'policy_input', 'history', 6, 'world_revision'), 4),
            (('steps', 7, 'policy_input', 'history', 6, 'target'), 'target_box_a'),
            (('steps', 7, 'policy_output', 'policy_trace', 'fallback'), True),
            (('steps', 7, 'decide_latency_ms'), -1.0),
            (('steps', 7, 'executor_result', 'outcome'), False),
            (('steps', 7, 'executor_result', 'error_code'), 23),
            (('steps', 7, 'executor_result', 'evidence_id'), ''),
            (('steps', 9, 'executor_result', 'outcome'), 1),
            (('final_state', 'outcome'), 0),
            (('final_state', 'object_b_at_zone'), 1),
            (('final_state', 'zone_b_error_m'), -0.001),
            (('final_state', 'zone_b_error_m'), 0.061),
            (('final_state', 'zone_b_error_m'), float('nan')),
            (('final_state', 'residual_carry'), True),
            (('final_state', 'safety', 'evaluated'), 0),
            (('final_state', 'safety', 'rejected'), False),
        ]:
            with self.subTest(path=path):
                record = read()
                target = record
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value
                with self.assertRaises(ValueError):
                    audit_episode(record)

    def test_wait_is_a_decision_not_a_new_skill_result(self):
        record = read(FSM, '447a4923')
        wait = deepcopy(record['steps'][1])
        wait['policy_output'].update(action='WAIT', target='')
        wait['executor_result'].update(outcome=None, error_code=None, evidence_id='', detail='')
        record['steps'].insert(1, wait)
        for seq, step in enumerate(record['steps'], 1):
            step['seq'] = seq
        record['final_state']['safety']['evaluated'] += 1
        report = audit_episode(record)
        self.assertEqual(report['history_links'], 7)
        self.assertIsNone(report['steps'][1]['next_history_index'])
        self.assertEqual(report['steps'][2]['observation_seq'], 1)
        self.assertEqual(replay_diagnostics(record)['status'], 'DRIFT')

    def test_skip_verify_is_distinct_from_verified(self):
        record = loads(SINGLE.read_bytes())
        record['steps'].pop()
        final = record['final_state']
        final['fsm_trace'][-1] = 'VERIFY(skipped)'
        final['safety']['evaluated'] -= 1
        with self.assertRaisesRegex(ValueError, 'skip-verify'):
            audit_episode(record)
        final['final_position_error_m'] = None
        result = audit_episode(record)
        self.assertEqual(result['terminal'], 'PLACED_WITHOUT_VERIFICATION')
        self.assertEqual(result['reported_error_m'], {})

    def test_verify_retry_observation_retains_prior_world_and_ignores_error(self):
        # Construct the executor's frozen special case. Not a live task.
        record = loads(SINGLE.read_bytes())
        failed = record['steps'][-1]
        retry = deepcopy(failed)
        failed['executor_result'].update(outcome=1, error_code=0, evidence_id='mismatch')
        observe = deepcopy(failed)
        observe['seq'] = 5
        observe['policy_output'].update(action='OBSERVE', reason_code='VERIFY_MISMATCH_RETRY')
        observe['executor_result'].update(error_code=3, evidence_id='ignored-observe')
        item = dict(target=failed['policy_output']['target'], attempt=1, outcome=1,
                    error_code=0, action='VERIFY', evidence_id='mismatch',
                    world_revision=failed['policy_input']['history'][-1]['world_revision'])
        observe['policy_input']['history'].append(item)
        retry['seq'] = 6
        retry['policy_input']['history'].extend(
            [item, dict(item, action='OBSERVE', evidence_id='ignored-observe')])
        record['steps'].extend([observe, retry])
        record['final_state']['safety']['evaluated'] += 2
        rows = audit_episode(record)['steps']
        self.assertEqual(rows[-1]['attempt'], 2)
        self.assertEqual(rows[-1]['observation_seq'], 1)
        retry['policy_input']['history'][-1]['error_code'] = 3
        with self.assertRaisesRegex(ValueError, 'history.*error_code'):
            audit_episode(record)

    def test_guarded_aborts_cannot_claim_an_unrelated_code(self):
        record = read(FSM, '749d8acf')
        record['final_state']['error_code'] = 50
        with self.assertRaisesRegex(ValueError, 'abort reason/code'):
            audit_episode(record)

    def test_budget_is_reconstructed_not_just_accepted_as_constant(self):
        record = read()
        for step in record['steps']:
            step['policy_input']['constraints']['recovery_budget'] = 0
        with self.assertRaisesRegex(ValueError, 'seq=8: budget'):
            audit_episode(record)


class TestAuditCli(unittest.TestCase):
    def run_cli(self, path, *args, rc=0):
        env = dict(os.environ, PYTHONPATH=str(ROOT / 'src' / 'flexcell' / 'flexcell_skills'))
        completed = subprocess.run([sys.executable, '-B', str(CLI), str(path), *args],
                                   capture_output=True, text=True, env=env, timeout=20)
        self.assertEqual(completed.returncode, rc, completed.stderr + completed.stdout[:1000])
        self.assertNotIn('Traceback', completed.stderr)
        return completed.stdout

    def test_same_raw_source_hash_and_deterministic_json(self):
        path = path_to(LLM, 'e00aee26')
        expected = hashlib.sha256(path.read_bytes()).hexdigest()
        out = self.run_cli(path, '--audit', '--json')
        self.assertEqual(out, self.run_cli(path, '--audit', '--json'))
        row = loads(out)['episodes'][0]
        self.assertEqual(row['sha256'], expected)
        self.assertEqual(row['replay']['status'], 'NOT_RUN')
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), expected)
        self.run_cli(path, '--audit', '--require-replay', rc=1)
        drift = loads(self.run_cli(S4, '--audit', '--json', rc=1))['episodes'][0]
        self.assertEqual(drift['chain'], 'CONSISTENT')
        self.assertEqual(drift['replay']['status'], 'DRIFT')

    def test_e021_archived_fsm_and_model_routes_remain_separate(self):
        result = loads(self.run_cli(FSM, '--audit', '--json'))
        self.assertTrue(result['ok'])
        self.assertEqual(result['physics_replay'], 'NOT_RUN')
        replay = [row['replay'] for row in result['episodes']]
        self.assertEqual([r['status'] for r in replay].count('EXACT'), 20)
        self.assertEqual([r['status'] for r in replay].count('NOT_RUN'), 40)
        self.assertEqual(sum(r['checked'] for r in replay), 163)

    def test_empty_invalid_and_duplicate_records_never_pass(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.run_cli(base, rc=2)
            invalid = [b'{}', b'{"EpisodeSchemaVersion":1,"steps":[]}', b'{"a":1,"a":2}',
                       b'{"x":NaN}', b'{"x":1e9999}', b'{"a":[', b'\xff']
            for i, payload in enumerate(invalid):
                (base / ('bad%d.json' % i)).write_bytes(payload)
            for name in ('a.json', 'b.json'):
                (base / name).write_bytes(path_to(FSM, '447a4923').read_bytes())
            result = loads(self.run_cli(base, '--audit', '--json', rc=1))
            self.assertEqual(len(result['episodes']), len(invalid) + 2)
            self.assertEqual(sum(r['check'] == 'CONSISTENT' for r in result['episodes']), 1)
            self.assertIn('duplicate run_id', result['episodes'][1]['error'])
            self.run_cli(base / 'bad0.json', rc=1)
            self.run_cli(base / 'bad1.json', rc=1)


if __name__ == '__main__':
    unittest.main()
