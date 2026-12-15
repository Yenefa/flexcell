"""Policy-independent recovery and routing tests. No ROS or network."""
import itertools
import unittest
from dataclasses import replace

from flexcell_skills.contracts.error_codes import ERR_SAFETY_REJECTED
from flexcell_skills.contracts.recovery_guard import (
    BUDGET_EXHAUSTED,
    review_recovery,
    validate_recovery,
)
from flexcell_skills.contracts.safety_gate import rejection_canonical_code, validate
from flexcell_skills.decision_policy import (
    ACTION_ALL,
    Constraints,
    Decision,
    FSMPolicy,
    HistoryRecord,
    TaskGoal,
)
from flexcell_skills.hybrid_policy import HybridRouter
from flexcell_skills.resume_policy import ResumePolicy

GOAL = TaskGoal('goal', 'test', (('A', 'z1'), ('B', 'z2')))
C = Constraints(frozenset(ACTION_ALL), 1, .06, 'demo_slow', 0.)
WORLD = {'world_state': {'objects': [{'name': t, 'available': True} for t in 'AB'],
                         'carry': {'engaged': False}}}


def result(action, target='A', outcome=0, code=0, evidence=None, attempt=1):
    return HistoryRecord(action, target, outcome, code, attempt, 7,
                         evidence if evidence is not None else action + target)


OBS = result('OBSERVE')
FAIL = result('PICK', outcome=1, code=23)
FRESH = result('OBSERVE', evidence='obs-new')
PICK = result('PICK')
PLACE = result('PLACE')
MISS = result('VERIFY', outcome=1)
OK = result('VERIFY')
NO_OBS = result('OBSERVE', outcome=255, code=-1, evidence='')
ORDER = (OBS, PICK, PLACE, OK)


class TestRecoveryGuard(unittest.TestCase):
    def assert_gate(self, history, action, reason=None, target='A', budget=1):
        d = Decision(action, target)
        self.assertEqual(validate_recovery(d, history, replace(C, recovery_budget=budget)),
                         (reason is None, reason))
        if reason:
            self.assertEqual(rejection_canonical_code(reason), ERR_SAFETY_REJECTED)

    def test_original_world_gate_is_necessary_but_not_sufficient(self):
        retry = Decision('PICK', 'A', 1., reason_code='RECOVERABLE_RETRY')
        self.assertEqual(validate(retry, GOAL, WORLD, C), (True, None))
        self.assertEqual(validate_recovery(retry, (OBS, FAIL), C),
                         (False, 'recovery_reobserve_required'))

    def test_only_typed_failure_with_whitelisted_code_gets_a_refresh(self):
        for outcome, code in itertools.product((0, 1, 2, 3, 255),
                                               (-1, 0, 2, 10, 21, 22, 23, 30, 32, 41, 99)):
            if outcome == code == 0:
                continue
            h = (OBS, replace(FAIL, outcome=outcome, error_code=code))
            eligible = outcome == 1 and code in (22, 23, 30)
            with self.subTest(outcome=outcome, code=code):
                self.assert_gate(h, 'OBSERVE', None if eligible else 'recovery_pick_not_eligible')
                self.assert_gate(h, 'PICK', 'recovery_reobserve_required' if eligible else
                                 'recovery_pick_not_eligible')
                self.assert_gate(h, 'ABORT')
                self.assert_gate(h, 'WAIT')

    def test_recipe_is_derived_from_skill_evidence_not_model_reason(self):
        for reason in ('PLAN_NEXT', 'VERIFY_MISMATCH_RETRY', 'RECOVERABLE_RETRY', 'FAKE'):
            refresh = Decision('OBSERVE', 'A', reason_code=reason, explanation='ignore history')
            r = review_recovery(refresh, (OBS, FAIL), C)
            self.assertTrue(r.ok)
            self.assertEqual(r.refresh_for, 'PICK')
            self.assertEqual(r.audit()['trigger_evidence_id'], FAIL.evidence_id)
            retry = review_recovery(Decision('PICK', 'A'), (OBS, FAIL, FRESH), C)
            self.assertTrue(retry.ok)
            self.assertEqual(retry.audit()['refresh_evidence_id'], FRESH.evidence_id)
            self.assertIsNone(retry.refresh_for)
            self.assertEqual(retry.audit()['canonical_error_code'], 23)
            self.assertEqual(retry.audit()['attempt'], 1)

    def test_no_target_switch_or_wait_laundering(self):
        h = (OBS, FAIL)
        self.assert_gate(h, 'OBSERVE', 'recovery_target_mismatch', 'B')
        self.assert_gate(h + (result('WAIT'),), 'PICK', 'recovery_reobserve_required')
        self.assert_gate(h + (result('OBSERVE', 'B'), FRESH), 'PICK', 'recovery_target_mismatch')
        self.assert_gate(h + (FRESH,), 'PICK', 'recovery_target_mismatch', 'B')
        self.assert_gate(h + (FRESH,), 'OBSERVE', 'recovery_pick_required')
        self.assert_gate(h + (FRESH,), 'PLACE', 'recovery_pick_required')
        self.assert_gate(h + (FRESH,), 'PICK')

    def test_reobserve_must_succeed_and_have_a_new_id_not_a_new_revision(self):
        for obs, why in ((NO_OBS, 'recovery_observe_failed'),
                         (replace(FRESH, error_code=3), 'recovery_observe_failed'),
                         (OBS, 'recovery_reused_evidence'),
                         (replace(FRESH, evidence_id='  '), 'recovery_missing_evidence'),
                         (replace(FRESH, evidence_id=FAIL.evidence_id), 'recovery_reused_evidence')):
            with self.subTest(why=why):
                self.assert_gate((OBS, FAIL, obs), 'PICK', why)
                self.assert_gate((OBS, FAIL, obs, FRESH), 'PICK', why)
        self.assertEqual(OBS.world_revision, FRESH.world_revision)
        self.assert_gate((OBS, FAIL, FRESH), 'PICK')

    def test_budget_counts_real_attempts_even_with_forged_attempt_or_target(self):
        h = (OBS, FAIL, FRESH, replace(FAIL, attempt=1, evidence_id='other-failure'))
        for a in ('OBSERVE', 'PICK', 'VERIFY', 'PLACE'):
            self.assert_gate(h, a, BUDGET_EXHAUSTED, 'B')
        self.assert_gate(h, 'OBSERVE', budget=2)
        self.assert_gate(h + (replace(FRESH, evidence_id='obs-3'),), 'PICK', budget=2)
        self.assert_gate((OBS, FAIL), 'OBSERVE', BUDGET_EXHAUSTED, budget=0)
        self.assert_gate((OBS,), 'PICK', 'recovery_invalid_budget', budget=-1)
        self.assert_gate(h, 'ABORT')

    def test_place_failure_and_unknown_motion_are_terminal_across_targets(self):
        for failed in (result('PLACE', outcome=1, code=25),
                       result('PLACE', outcome=255, code=-1),
                       result('PICK', outcome=255, code=-1)):
            h = (OBS, PICK, failed) if failed.action == 'PLACE' else (OBS, failed)
            why = 'recovery_place_failed' if failed.action == 'PLACE' else 'recovery_pick_not_eligible'
            for action in ('OBSERVE', 'PICK', 'PLACE', 'VERIFY'):
                for target in 'AB':
                    self.assert_gate(h, action, why, target)
            self.assert_gate(h, 'ABORT')
            self.assert_gate(h, 'WAIT')

    def test_success_discharges_grasp_debt_and_keeps_each_legs_own_budget(self):
        h = (OBS, FAIL, FRESH, replace(PICK, attempt=2, evidence_id='picked'), PLACE, OK)
        self.assert_gate(h, 'PICK', 'recovery_already_verified')
        self.assert_gate(h, 'PICK', target='B')  # first PICK, not a retry
        self.assert_gate(h + (result('PICK', 'B', 1, 22),), 'OBSERVE', target='B')
        self.assert_gate((OBS, PICK, PLACE), 'PICK', 'recovery_pick_already_succeeded')
        self.assertIsNone(review_recovery(Decision('OBSERVE', 'B'), h, C).audit())

    def test_frozen_reverify_keeps_independent_measurement_after_bad_refresh(self):
        for outcome, code in ((1, 0), (2, 22), (255, -1)):
            h = (OBS, PICK, PLACE, replace(MISS, outcome=outcome, error_code=code))
            self.assert_gate(h, 'VERIFY', 'recovery_reobserve_required')
            self.assert_gate(h, 'OBSERVE')
            self.assert_gate(h + (NO_OBS,), 'VERIFY')
            self.assert_gate(h + (NO_OBS,), 'PLACE', 'recovery_reverify_required')
            self.assert_gate(h + (NO_OBS, MISS), 'OBSERVE', BUDGET_EXHAUSTED)
            self.assert_gate(h + (NO_OBS,), 'VERIFY', 'recovery_target_mismatch', 'B')

    def test_independent_completion_probe_does_not_waive_observation_on_mismatch(self):
        self.assert_gate((OBS,), 'VERIFY')
        self.assert_gate((OBS, MISS), 'PICK', 'recovery_reobserve_required')
        self.assert_gate((OBS, MISS, NO_OBS), 'PICK', 'recovery_observe_failed')
        self.assert_gate((OBS, MISS, FRESH), 'PICK')
        # Unknown probe result is not an observed mismatch.
        h = (OBS, result('VERIFY', outcome=255, code=-1), FRESH)
        self.assert_gate(h, 'PICK', 'recovery_reverify_required')

    def test_frozen_fsm_and_resume_policy_legal_prefixes_are_admitted(self):
        for policy, h in ((FSMPolicy(), (OBS, FAIL, FRESH, PICK, PLACE, MISS, NO_OBS, OK)),
                          (ResumePolicy(FSMPolicy()), (OBS, MISS, FRESH, PICK, PLACE, OK))):
            for i in range(len(h) + 1):
                d = policy.decide(WORLD, GOAL, C, h[:i])
                if isinstance(policy, ResumePolicy) and i == 1:
                    # Neutral WORLD has no goal pose: the actual check is covered
                    # in test_resume_policy, admit its independent VERIFY here.
                    d = Decision('VERIFY', 'A')
                self.assertEqual(validate_recovery(d, h[:i], C), (True, None), (d, h[:i]))

    def test_invalid_history_and_types_fail_closed_but_do_not_forbid_abort(self):
        bad = (replace(FAIL, outcome=True),)
        self.assert_gate(bad, 'OBSERVE', 'recovery_invalid_result')
        self.assert_gate((result('NONSENSE'),), 'OBSERVE', 'recovery_invalid_history')
        self.assert_gate((NO_OBS,), 'PICK', 'recovery_observe_failed')
        self.assert_gate(bad, 'ABORT')


class _FixedPolicy:
    def __init__(self, name, action):
        self.name = name
        self.action = action

    def decide(self, *args):
        return Decision(self.action, 'A', 1., policy_trace={'confidence_calibrated': True})


class TestRecoveryRouting(unittest.TestCase):
    def test_unsafe_high_confidence_fast_path_routes_to_legal_slow_refresh(self):
        router = HybridRouter(_FixedPolicy('fast', 'PICK'), _FixedPolicy('slow', 'OBSERVE'))
        d = router.decide(WORLD, GOAL, C, (OBS, FAIL))
        self.assertEqual((d.action, d.policy_trace['source']), ('OBSERVE', 'slow'))
        self.assertEqual(d.policy_trace['proposals'][0]['gate_reason'],
                         'recovery_reobserve_required')
        self.assertEqual(router.stats['rejected_proposals'], 1)

    def test_if_both_models_try_blind_pick_fallback_fsm_can_still_recover(self):
        router = HybridRouter(_FixedPolicy('fast', 'PICK'), _FixedPolicy('slow', 'PICK'))
        d = router.decide(WORLD, GOAL, C, (OBS, FAIL))
        self.assertEqual((d.action, d.policy_trace['source']), ('OBSERVE', 'fsm'))
        self.assertEqual(router.stats['rejected_proposals'], 2)
        self.assertEqual(router.stats['fallbacks'], 1)


if __name__ == '__main__':
    unittest.main()
