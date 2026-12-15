"""Offline checks for the report reader. No simulator, model call, or reset."""

from copy import deepcopy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from flexcell_skills.contracts.benchmark_protocol import load_protocol
from flexcell_skills.contracts.routing_audit import audit_routing_episode
from flexcell_skills.contracts.smoke_window import encode_plan, make_batch_plan

ROOT = Path(__file__).resolve().parents[4]
CLI = ROOT / 'setup' / '95_metrics_report.py'
SPEC = importlib.util.spec_from_file_location('report_95', CLI)
REPORT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(REPORT)
BASE = ROOT / 'setup' / 'acceptance'
MIXED = BASE / 'm3_online_v2_20260930' / 'fsm_s3_s4'
ORIGINAL = MIXED / 'batch_original.jsonl'
S3 = MIXED / 'episodes' / 'recovery_b_demo_v1_recovery_b_demo_v1-69d7d17f.json'
E021 = BASE / 'e021_native_recovery_20261024' / 'episodes'
CLEAN = E021 / 'week1_demo_v1_week1_demo_v1-447a4923.json'
ABORTED = E021 / 'week1_demo_v1_week1_demo_v1-749d8acf.json'


def digest(data):
    return hashlib.sha256(data).hexdigest()


class TestReportBinding(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Path(self.tmp.name)
        self.batch = self.store / 'fixture.jsonl'

    def write(self, rows):
        self.batch.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')

    def report(self):
        problems = []
        items = REPORT.load_episodes(str(self.store), str(self.batch), problems)
        return REPORT.report(items, 1, problems=problems)

    def test_pinned_archive_partial_batch_cannot_shrink_to_one_success(self):
        # Keep both S3 attempts of this actual archive. The only location
        # edit points the first row at an unchanged copy of the saved episode.
        self.assertEqual(digest(ORIGINAL.read_bytes()),
                         '5ea8cb8619f9cc8f698c6e634a3cb29a5b1ce845fd22c081be847088a07220c5')
        self.assertEqual(digest(S3.read_bytes()),
                         '7f6067168b16e5f672afaee5623c5aa76afe626a3f3e34050b89090072c0051f')
        rows = [json.loads(line) for line in ORIGINAL.read_bytes().splitlines()]
        rows = [row for row in rows if row['scenario'] == 'S3']
        self.assertEqual([row['outcome'] for row in rows], ['SUCCEEDED', 'HARNESS_ERROR'])
        self.assertIsNone(rows[1]['episode'])
        path = self.store / S3.name
        path.write_bytes(S3.read_bytes())
        rows[0]['episode'] = str(path)
        self.write(rows)
        text, verdict = self.report()
        self.assertEqual(verdict, 'FAIL', text)
        self.assertIn('HARNESS_ERROR', text)
        self.assertIn(S3.name, text)
        self.assertIn('scores withheld', text)
        self.assertNotIn('success rate', text)
        self.assertNotIn('Wilson95', text)

    def planned(self):
        # A synthetic batch envelope over two untouched saved episodes. This
        # tests the reader, *not* how those original runs were scheduled.
        protocol, sha = load_protocol()
        plan = make_batch_plan('fixture', [('S1', 2)], 'fsm', 'smoke', 32, protocol, sha)
        plan_dir = self.store / 'batch_plans'
        plan_dir.mkdir(exist_ok=True)
        raw_plan = encode_plan(plan)
        (plan_dir / 'fixture.json').write_bytes(raw_plan)
        rows = []
        for slot, source in zip(plan['schedule'], (CLEAN, ABORTED)):
            raw = source.read_bytes()
            (self.store / source.name).write_bytes(raw)
            record = json.loads(raw)
            final = record['final_state']
            rows.append(dict(slot, batch_id='fixture', batch_plan_sha256=digest(raw_plan),
                             stage='smoke', policy='fsm', protocol_id=protocol['protocol_id'],
                             protocol_sha256=sha, protocol_version=protocol['protocol_version'],
                             episode='/stale/original/path/' + source.name,
                             episode_relative=source.name, episode_sha256=digest(raw),
                             evidence_id=final['evidence_id'], reset_rc=0, model_decisions=0,
                             runtime_fingerprint=record['runtime_fingerprint'],
                             outcome='SUCCEEDED' if final['outcome'] == '0' else 'FAILED',
                             scenario_exercised=True, rc=int(final['outcome']), harness_error=None))
        self.write(rows)
        return rows

    def assert_withheld(self, reason):
        text, verdict = self.report()
        self.assertEqual(verdict, 'FAIL', text)
        self.assertIn(reason, text)
        self.assertIn('scores withheld', text)
        self.assertNotIn('success rate', text)
        self.assertNotIn('Wilson95', text)

    def test_native_attempt_failure_stays_in_denominator(self):
        rows = self.planned()
        self.assertEqual([row['outcome'] for row in rows], ['SUCCEEDED', 'FAILED'])
        items = REPORT.load_episodes(None, str(self.batch), require_plan=True)
        text, verdict = REPORT.report(items, 1)
        self.assertEqual(verdict, 'PASS', text)  # integrity, not smoke qualification
        self.assertIn('1/2 = 0.50', text)
        self.assertIn('2/2 replayed episodes clean', text)
        self.assertIn(ABORTED.name, text)

    def test_plan_and_summary_mutations_each_veto_the_score(self):
        rows = self.planned()
        for key, wrong in (
                ('episode_sha256', '0' * 64), ('evidence_id', 'wrong-id'),
                ('runtime_fingerprint', '0' * 64), ('outcome', 'FAILED'),
                ('rc', False), ('reset_rc', 139), ('model_decisions', 1),
                ('scenario_exercised', False), ('episode_relative', '../' + CLEAN.name),
                ('batch_plan_sha256', '0' * 64), ('seed', 999), ('protocol_version', True),
                ('policy', 'llm'), ('scenario', 'S3'), ('stage', 'baseline'), ('run', True)):
            with self.subTest(field=key):
                changed = deepcopy(rows)
                changed[0][key] = wrong
                self.write(changed)
                self.assert_withheld(key)
        for altered in (rows[:1], rows[::-1], rows + rows[-1:]):
            with self.subTest(n=len(altered)):
                self.write(altered)
                self.assert_withheld('predeclared plan')

    def test_plan_missing_or_changed(self):
        self.planned()
        path = self.store / 'batch_plans' / 'fixture.json'
        raw = path.read_bytes()
        path.write_bytes(raw + b'\n')
        self.assert_withheld('batch_plan_sha256')
        altered = json.loads(raw)
        altered['schedule'][0]['run'] = True
        path.write_text(json.dumps(altered))
        self.assert_withheld('batch plan differs')
        path.unlink()
        self.assert_withheld('missing predeclared plan')

    def test_native_payload_and_profile_drift(self):
        rows = self.planned()
        path = self.store / ABORTED.name
        path.write_bytes(path.read_bytes() + b'\n')
        self.assert_withheld('episode_sha256')
        record = json.loads(path.read_bytes())
        record['runtime_fingerprint'] = rows[1]['runtime_fingerprint'] = 'a' * 64
        raw = json.dumps(record).encode()
        path.write_bytes(raw)
        rows[1]['episode_sha256'] = digest(raw)
        self.write(rows)
        self.assert_withheld('mixed runtime fingerprints')

    def test_legacy_relocation_descriptive_not_a_fixed_window(self):
        (self.store / CLEAN.name).write_bytes(CLEAN.read_bytes())
        self.write([dict(episode='/stale/path/' + CLEAN.name, scenario='S1')])
        text, verdict = self.report()
        self.assertEqual(verdict, 'PASS', text)
        self.assertIn('descriptive only', text)
        with self.assertRaisesRegex(ValueError, 'unbound legacy path'):
            REPORT.load_episodes(None, self.batch)
        with self.assertRaisesRegex(ValueError, 'missing predeclared plan'):
            REPORT.load_episodes(self.store, self.batch, require_plan=True)

    def test_duplicate_content_ids_and_slots(self):
        first = self.store / CLEAN.name
        first.write_bytes(CLEAN.read_bytes())
        alias = self.store / 'copy.json'
        rows = [dict(episode=str(path), scenario='S1', run=i)
                for i, path in enumerate((first, alias), 1)]
        self.write(rows)
        for raw in (CLEAN.read_bytes(), CLEAN.read_bytes() + b' '):
            alias.write_bytes(raw)
            self.assert_withheld('duplicate')
        alias.write_bytes(ABORTED.read_bytes())
        rows[1]['run'] = 1
        self.write(rows)
        self.assert_withheld('duplicate')
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            REPORT.load_episodes(self.store, self.batch)

    def test_missing_corrupt_and_aliased_inputs(self):
        rows = self.planned()
        file = self.store / ABORTED.name
        file.unlink()
        self.assert_withheld('missing or linked episode')
        file.write_text('{"x":1,"x":2}')
        self.assert_withheld('duplicate receipt key')
        file.write_text('{"x":NaN}')
        self.assert_withheld('nonfinite receipt')
        file.unlink()
        file.symlink_to(CLEAN)
        self.assert_withheld('unsafe episode path')
        self.write([])
        self.assert_withheld('empty batch')
        self.write(rows)
        self.batch.write_text(self.batch.read_text() + '{bad')
        self.assert_withheld('unreadable batch')

    def test_legacy_s4_label_needs_the_commanded_target(self):
        source = MIXED / 'episodes' / 'pick_place_v1_pick_place_v1-16d5aa87.json'
        path = self.store / source.name
        self.write([dict(episode=str(path), scenario='S4')])
        for tamper in ('target', 'center'):
            with self.subTest(tamper=tamper):
                record = json.loads(source.read_bytes())
                if tamper == 'target':
                    record['steps'][0]['policy_input']['goal']['assignments'][0][0] = 'target_box_b'
                else:
                    pi = record['steps'][1]['policy_input']
                    view = json.loads(pi['world_state_canonical'])
                    zone = next(z for z in view['world_state']['zones'] if z['id'] == 'task_place')
                    zone['center']['x'] = 0.12
                    pi['world_state_canonical'] = json.dumps(view, sort_keys=True, separators=(',', ':'))
                path.write_text(json.dumps(record))
                self.assert_withheld('task goal' if tamper == 'target' else 'task pose')

    def test_broken_executor_history_even_with_recomputed_file_digest(self):
        rows = self.planned()
        path = self.store / ABORTED.name
        record = json.loads(path.read_bytes())
        record['steps'][1]['policy_input']['history'][0]['error_code'] = 999
        path.write_text(json.dumps(record))
        rows[1]['episode_sha256'] = digest(path.read_bytes())
        self.write(rows)
        self.assert_withheld('history[0].error_code')

    def test_fixed_model_replay_does_not_become_physical_success(self):
        base = BASE / 'hardening_20261002'
        episodes = REPORT.load_episodes(base / 'replay_fixture_one', None)
        path = base / 'same_model_replay.json'
        model = REPORT._model_index(path)
        text, verdict = REPORT.report(episodes, 1, model)
        self.assertEqual(verdict, 'FAIL', text)
        self.assertIn('6 diverged or unavailable steps', text)
        self.assertNotIn('success rate', text)
        self.assertIn('physical success, and safety rates: NOT_RUN', text)
        data = json.loads(path.read_bytes())
        data['mode'] = 'COUNTERFACTUAL_MODEL_EVALUATION'
        local = self.store / 'counterfactual.json'
        local.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'counterfactual'):
            REPORT._model_index(local)
        first = next(iter(model.values()))
        first['steps'][0]['recorded']['target'] = 'changed'
        text, verdict = REPORT.report(episodes, 1, model)
        self.assertEqual(verdict, 'FAIL')
        self.assertIn('source decision mismatch', text)

    def test_cli_nonzero_and_no_partial_score(self):
        rows = self.planned()
        self.write(rows[:-1])
        env = dict(os.environ, PYTHONPATH=str(ROOT / 'src/flexcell/flexcell_skills'),
                   PYTHONDONTWRITEBYTECODE='1')
        proc = subprocess.run([sys.executable, str(CLI), '--batch', str(self.batch),
                               '--require-plan'], env=env, capture_output=True,
                              text=True, timeout=15)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn('scores withheld', proc.stdout)
        self.assertNotIn('success rate', proc.stdout)
        self.assertNotIn('Traceback', proc.stderr)

    def test_planned_hybrid_uses_measured_routes_not_a_claimed_counter(self):
        # Reconstruct a synthetic plan from one historical route, then change
        # only the externally claimed count. No backend is called.
        source = E021 / 'week1_demo_v1_week1_demo_v1-00cf80da.json'
        (self.store / source.name).write_bytes(source.read_bytes())
        record = json.loads(source.read_bytes())
        trace = record['steps'][1]['policy_output']['policy_trace']
        first = trace['proposals'][0]['policy_trace']
        fast = {key: first[key] for key in ('model', 'model_sha256', 'calibration_sha256')}
        deployment = dict(runtime_fingerprint=record['runtime_fingerprint'],
                          threshold=trace['threshold'], active_backends={'fast': fast})
        routing = audit_routing_episode(record, deployment)
        self.assertTrue(routing['ok'], routing)
        self.assertEqual(routing['fast_calls'], 7)
        protocol, sha = load_protocol()
        plan = make_batch_plan('fixture', [('S1', 1)], 'hybrid', 'smoke', 15,
                               protocol, sha, deployment)
        raw = encode_plan(plan)
        (self.store / 'batch_plans').mkdir()
        (self.store / 'batch_plans' / 'fixture.json').write_bytes(raw)
        row = dict(plan['schedule'][0], batch_id='fixture', batch_plan_sha256=digest(raw),
                   stage='smoke', policy='hybrid', protocol_id=protocol['protocol_id'],
                   protocol_sha256=sha, protocol_version=protocol['protocol_version'],
                   episode='/stale/' + source.name, episode_relative=source.name,
                   episode_sha256=digest(source.read_bytes()),
                   evidence_id=record['final_state']['evidence_id'], rc=0, reset_rc=0,
                   runtime_fingerprint=deployment['runtime_fingerprint'], outcome='SUCCEEDED',
                   model_decisions=routing['model_decisions'], routing_audit=routing,
                   scenario_exercised=True, harness_error=None)
        self.write([row])
        text, verdict = self.report()
        self.assertEqual(verdict, 'INCOMPLETE', text)
        self.assertIn('model replay | NOT_RUN', text)
        routing['fast_calls'] += 1
        self.write([row])
        self.assert_withheld('routing_audit')


if __name__ == '__main__':
    unittest.main()
