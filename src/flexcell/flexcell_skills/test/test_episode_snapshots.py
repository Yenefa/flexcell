"""Test the live recorder without ROS, a policy backend, or a simulator."""

import os
import unittest
from unittest.mock import patch

from flexcell_skills.contracts.episode import EpisodeRecorder, serialize_episode
from flexcell_skills.decision_policy import (
    ACTION_ALL, Constraints, Decision, HistoryRecord, TaskGoal)


class TestRecorderSnapshots(unittest.TestCase):
    def setUp(self):
        self.rec = EpisodeRecorder('scene', 'run', 'fsm', '1.0')
        self.goal = TaskGoal('run', 'scene', (('a', 'zone'),))
        self.limits = Constraints(frozenset(ACTION_ALL), 1, 0.06, 'demo_slow', 0.0)

    def begin(self, world=None, history=()):
        self.rec.begin_step(world, self.goal, self.limits, history)

    def observe(self):
        self.begin()
        self.rec.record_decision(Decision('OBSERVE', 'a'), 1.0)
        self.rec.record_executor_result(0, 0, evidence_id='e1')

    def test_early_snapshot_does_not_drop_later_steps_or_terminal(self):
        self.observe()
        early = self.rec.to_dict(protocol={'id': 'test'})
        raw = serialize_episode(early)
        world = '{"WorldStateSchemaVersion":2}'
        self.begin(world, (HistoryRecord('OBSERVE', 'a', 0, 0, 1, 7, 'e1'),))
        self.rec.record_decision(Decision('PICK', 'a'), 2.0)
        self.rec.record_executor_result(1, 23, evidence_id='e2')
        final = self.rec.to_dict(final_state={'outcome': '1'})
        self.assertEqual(serialize_episode(early), raw)
        self.assertIsNone(early['initial_world_state'])
        self.assertEqual(final['initial_world_state'], world)
        self.assertEqual([s['seq'] for s in final['steps']], [1, 2])
        self.assertEqual(final['final_state'], {'outcome': '1'})
        self.assertEqual(final['benchmark_protocol'], {'id': 'test'})
        self.assertNotIn('incomplete_step', final)
        self.assertEqual(serialize_episode(self.rec.to_dict()), serialize_episode(final))

    def test_elapsed_time_freezes_only_on_identical_snapshot(self):
        with patch('flexcell_skills.contracts.episode.time.time',
                   side_effect=[100., 101., 102.]):
            self.assertEqual(self.rec.to_dict()['timestamps']['end'], 100.)
            # Admission may have failed before the first decision.
            state = {'outcome': '1', 'error_code': 33, 'zone_error': float('nan')}
            filled = self.rec.to_dict(final_state=state)
            self.assertEqual(filled['timestamps']['end'], 101.)
            self.assertIsNone(filled['final_state']['zone_error'])
            self.assertEqual(filled, self.rec.to_dict(final_state=state))
            self.assertEqual(self.rec.to_dict(injection_schedule=[{'index': 1}])
                             ['timestamps']['end'], 102.)

    def test_routing_and_nested_values_are_detached(self):
        route = {'source': 'jev', 'attempts': [{'tokens': 42}]}
        self.begin()
        self.rec.record_decision(Decision('OBSERVE', 'a', policy_trace=route), 1.0)
        route['attempts'][0]['tokens'] = 99
        post = {'measured': [1.0]}
        self.rec.record_executor_result(0, 0, post_condition=post)
        post['measured'].append(2.0)
        terminal = {'safety': {'rejected': 0}}
        snapshot = self.rec.to_dict(final_state=terminal)
        terminal['safety']['rejected'] = 2
        step = snapshot['steps'][0]
        self.assertEqual(step['policy_output']['policy_trace']['attempts'][0]['tokens'], 42)
        self.assertEqual(step['executor_result']['post_condition'], {'measured': [1.0]})
        snapshot['final_state'].clear()
        step['executor_result']['evidence_id'] = 'mutated by caller'
        later = self.rec.to_dict()
        self.assertEqual(later['final_state']['safety']['rejected'], 0)
        self.assertEqual(later['steps'][0]['executor_result']['evidence_id'], '')

    def test_interruption_preserves_proposal_without_fabricating_dispatch(self):
        for has_proposal in (False, True):
            with self.subTest(proposal=has_proposal):
                self.rec = EpisodeRecorder('scene', 'run', 'fsm', '1.0')
                self.observe()
                self.begin()
                if has_proposal:
                    self.rec.record_decision(Decision('PICK', 'a'), 0.2)
                self.rec.drop_pending()
                self.rec.drop_pending()
                saved = self.rec.to_dict(final_state={'outcome': '1'})
                self.assertEqual(len(saved['steps']), 1)
                self.assertEqual(saved['incomplete_step']['seq'], 2)
                self.assertEqual(bool(saved['incomplete_step']['policy_output']), has_proposal)
                self.assertIsNone(saved['incomplete_step']['executor_result'])
                with self.assertRaises(RuntimeError):
                    self.begin()

    def test_provisional_incomplete_marker_disappears_when_result_arrives(self):
        self.begin()
        before = self.rec.to_dict()
        self.rec.record_decision(Decision('OBSERVE', 'a'), 0.2)
        middle = self.rec.to_dict()
        self.rec.record_executor_result(0, 0)
        self.assertIsNone(before['incomplete_step']['policy_output'])
        self.assertEqual(middle['incomplete_step']['policy_output']['action'], 'OBSERVE')
        self.assertNotIn('incomplete_step', self.rec.to_dict())

    def test_invalid_call_order_cannot_rewrite_previous_decision(self):
        self.begin()
        with self.assertRaises(RuntimeError):
            self.begin()
        with self.assertRaises(RuntimeError):
            self.rec.record_executor_result(0, 0)
        with self.assertRaises(ValueError):
            self.rec.record_decision(Decision('PICK', 'a'), -0.1)
        self.rec.record_decision(Decision('OBSERVE', 'a'), 0.1)
        with self.assertRaises(RuntimeError):
            self.rec.record_decision(Decision('PLACE', 'a'), 0.2)
        self.rec.record_executor_result(0, 0)
        self.assertEqual(self.rec.to_dict()['steps'][0]['policy_output']['action'], 'OBSERVE')

    def test_fingerprint_is_bound_when_run_starts(self):
        with patch.dict(os.environ, {'FLEXCELL_RUNTIME_FINGERPRINT': 'deployed'}):
            rec = EpisodeRecorder('scene', 'run', 'fsm', '1.0')
            os.environ['FLEXCELL_RUNTIME_FINGERPRINT'] = 'later'
            self.assertEqual(rec.to_dict()['runtime_fingerprint'], 'deployed')


if __name__ == '__main__':
    unittest.main()
