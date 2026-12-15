"""Runtime authorization for recovery, independent of who proposed the action.

The model's reason code cannot arm, skip, or spend a retry. Rebuild a bounded
ledger from the executor's actual skill history (at most 64 steps). It records
only outstanding obligations, not a replacement task policy: assignment order
and a first at-goal VERIFY remain choices for the policy.

OBSERVE revisions track motion, not observations. A stationary object can have
the same revision as before a failed grasp. A successful post-failure refresh
needs its own evidence id, not a higher revision. This checks provenance within
one task; it is not a proof of sensor age or a physical stop.
"""

from collections import Counter
from dataclasses import dataclass

from flexcell_skills.contracts.error_codes import canonicalize
from flexcell_skills.contracts.recovery import (
    RECIPE_PICK,
    RECIPE_VERIFY,
    recovery_eligible,
)
from flexcell_skills.decision_policy import HistoryRecord

BUDGET_EXHAUSTED = 'recovery_budget_exhausted'
_NO_DISPATCH = ('ABORT', 'WAIT')


@dataclass(frozen=True)
class RecoveryReview:
    reason: str | None
    failure: HistoryRecord | None
    observation: HistoryRecord | None
    attempts: int
    budget: int
    probe: bool

    @property
    def ok(self):
        return self.reason is None

    @property
    def refresh_for(self):
        """The refresh actually due now, not the policy's explanation."""
        if self.failure is None or self.observation is not None:
            return None
        return self.failure.action

    def audit(self):
        """The cause survives the intervening observation in the decision log."""
        h = self.failure
        if h is None:
            return None
        recipe = {'PICK': RECIPE_PICK, 'VERIFY': RECIPE_VERIFY}.get(h.action)
        eligible = (h.action != 'PICK' or h.outcome == 1) and recovery_eligible(
            h.action, h.error_code, h.outcome)
        if not eligible:
            recipe = 'ABORT'
        elif self.attempts > self.budget:
            recipe = 'BUDGET_EXHAUSTED'
        return {
            'recipe': recipe,
            'eligible': eligible,
            'error_code': h.error_code,
            'canonical_error_code': canonicalize(h.action, h.error_code, h.outcome)[0],
            'attempt': self.attempts,
            'budget_cap': self.budget,
            'target': h.target,
            'trigger': h.action,
            'trigger_evidence_id': h.evidence_id,
            'refresh_evidence_id': self.observation.evidence_id if self.observation else None,
            'resume_probe': self.probe,
        }


class _Ledger:
    def __init__(self, budget):
        self.budget = budget
        self.count = Counter()
        self.verified = set()
        self.picked = set()
        self.seen = set()
        self.failure = self.observation = self.block = self.refresh_error = None
        self.attempts = 0
        self.probe = False

    def refusal(self, action, target):
        if action in _NO_DISPATCH:
            return None
        if self.block:
            return self.block
        if type(self.budget) is not int or self.budget < 0:
            return 'recovery_invalid_budget'
        if target in self.verified and action != 'OBSERVE':
            return 'recovery_already_verified'
        if action in ('PICK', 'VERIFY') and self.count[action, target] > self.budget:
            return BUDGET_EXHAUSTED
        if action == 'PICK' and target in self.picked:
            return 'recovery_pick_already_succeeded'
        h = self.failure
        if h is None:
            return None
        if h.target != target:
            return 'recovery_target_mismatch'
        if self.observation is None:
            return None if action == 'OBSERVE' else 'recovery_reobserve_required'
        if h.action == 'VERIFY' and action == 'VERIFY':
            # The verifier re-measures independently. Even if the refresh
            # failed, re-verification (but not a new motion) remains allowed.
            return None
        if h.action == 'VERIFY' and not self.probe:
            return 'recovery_reverify_required'
        if action != 'PICK':
            return 'recovery_pick_required'
        # A failed at-goal probe (ResumePolicy) can return to a first PICK,
        # but only with the same proof as a post-failure PICK retry.
        return self.refresh_error

    def consume(self, h):
        """Consume a record already admitted by refusal()."""
        if h.action == 'WAIT':  # executor WAIT normally adds no HistoryRecord
            return
        if h.action not in ('OBSERVE', 'PICK', 'PLACE', 'VERIFY'):
            self.block = 'recovery_invalid_history'
            return
        if type(h.outcome) is not int or type(h.error_code) is not int:
            self.block = 'recovery_invalid_result'
            return
        self.count[h.action, h.target] += 1
        ok = h.outcome == 0 and h.error_code == 0
        if h.action == 'OBSERVE' and self.failure is not None:
            self.observation = h
            self.refresh_error = None
            if not ok:
                self.refresh_error = 'recovery_observe_failed'
            elif not isinstance(h.evidence_id, str) or not h.evidence_id.strip():
                self.refresh_error = 'recovery_missing_evidence'
            elif h.evidence_id in self.seen:
                self.refresh_error = 'recovery_reused_evidence'
            if self.failure.action == 'PICK':
                self.block = self.refresh_error
        else:
            self.failure = self.observation = None
            self.probe = False
            self.attempts = 0
            if ok:
                if h.action == 'VERIFY':
                    self.verified.add(h.target)
                elif h.action == 'PICK':
                    self.picked.add(h.target)
            else:
                self.failure = h
                self.attempts = self.count[h.action, h.target]
                self.probe = (h.action == 'VERIFY' and h.target not in self.picked
                              and h.outcome == 1 and h.error_code == 0)
                if h.action == 'PICK' and (
                        h.outcome != 1 or not recovery_eligible('PICK', h.error_code, h.outcome)):
                    self.block = 'recovery_pick_not_eligible'
                elif h.action == 'PLACE':
                    self.block = 'recovery_place_failed'
                elif h.action == 'OBSERVE':
                    self.block = 'recovery_observe_failed'
                elif h.outcome == 0:
                    self.block = 'recovery_invalid_result'
                elif self.attempts > self.budget:
                    self.block = BUDGET_EXHAUSTED
        if isinstance(h.evidence_id, str):
            self.seen.add(h.evidence_id)


def review_recovery(decision, history, constraints):
    """Check each prefix so an intervening action cannot launder a failure."""
    ledger = _Ledger(constraints.recovery_budget)
    for record in history:
        reason = ledger.refusal(record.action, record.target)
        if reason:
            ledger.block = reason
            break
        ledger.consume(record)
    reason = ledger.refusal(decision.action, decision.target)
    return RecoveryReview(reason, ledger.failure, ledger.observation, ledger.attempts,
                          ledger.budget, ledger.probe)


def validate_recovery(decision, history, constraints):
    """Pure gate, complementary to safety_gate.validate and destination_clear."""
    review = review_recovery(decision, history, constraints)
    return review.ok, review.reason
