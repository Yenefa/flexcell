"""Repair proposal: the only way the loop is allowed to change behaviour.

A proposal edits the TASK SPEC (what the program should try to do and how hard
it may try), never the safety configuration and never the verification
tolerance. Rebuilding the program from a changed spec keeps the repair
reproducible: the loop stores the spec, not a text patch.

Hard rules enforced here, not in the caller:
  * a safety rejection can only ever be repaired by retargeting inside the
    allowed workspace. There is no proposal that loosens a safety limit.
  * total retry budget may grow but never beyond MAX_RETRY_BUDGET.
  * wall-clock and call budgets may grow but never beyond their caps.
  * verification tolerance is never touched.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .diagnose import Diagnosis

MAX_RETRY_BUDGET = 3
MAX_CALLS = 60
MAX_WALL_S = 240.0

# Stages for which automatic repair is allowed at all. Anything else is
# reported, not "fixed".
REPAIRABLE = {"perception", "planning", "control", "execution", "verification",
              "communication", "budget", "safety"}


@dataclass
class RepairProposal:
    proposal_id: str
    stage: str
    strategy: str
    spec_patch: Dict[str, Any]
    rationale: str
    expected_effect: str
    risk: str
    validation: List[str] = field(default_factory=list)

    def apply(self, spec: Dict[str, Any]) -> Dict[str, Any]:
        merged = dict(spec)
        for key, value in self.spec_patch.items():
            if key == "retry_budget":
                merged[key] = min(max(int(merged.get(key, 1)), int(value)), MAX_RETRY_BUDGET)
            elif key == "max_calls":
                merged[key] = min(max(int(merged.get(key, 20)), int(value)), MAX_CALLS)
            elif key == "wall_s":
                merged[key] = min(max(float(merged.get(key, 60.0)), float(value)), MAX_WALL_S)
            else:
                merged[key] = value
        # Clamp the merged result, not just the keys this patch happens to set:
        # an oversized value already present in the spec must not survive a repair.
        merged["retry_budget"] = min(int(merged.get("retry_budget", 1)), MAX_RETRY_BUDGET)
        merged["max_calls"] = min(int(merged.get("max_calls", 20)), MAX_CALLS)
        merged["wall_s"] = min(float(merged.get("wall_s", 60.0)), MAX_WALL_S)
        merged.setdefault("repair_history", [])
        merged["repair_history"] = list(merged.get("repair_history", [])) + [
            {"proposal_id": self.proposal_id, "stage": self.stage, "strategy": self.strategy}]
        return merged

    def to_dict(self):
        return {
            "proposal_id": self.proposal_id,
            "stage": self.stage,
            "strategy": self.strategy,
            "spec_patch": self.spec_patch,
            "rationale": self.rationale,
            "expected_effect": self.expected_effect,
            "risk": self.risk,
            "validation": list(self.validation),
        }


_STRATEGY_BY_STAGE = {
    "perception": ("refresh_observation_policy",
                   {"observe_before_each_leg": True, "max_world_age_s": 0.5},
                   "the program acted on a sample it had not just taken",
                   "every motion is now preceded by a fresh ground-truth sample"),
    "planning": ("retarget_reachable_target",
                 {"allow_reachable_fallback": True, "fallback_tolerance_m": 0.08},
                 "the requested pose had no collision-free IK solution",
                 "the program may pick a reachable pose within tolerance"),
    "control": ("slow_motion_profile",
                {"motion_profile": "demo_slow", "retry_budget": 2},
                "the controller rejected or failed the trajectory",
                "a slower profile plus one extra attempt"),
    "execution": ("adjust_approach_and_retry",
                  {"retry_budget": 2, "approach_offset_m": 0.01, "observe_before_each_leg": True},
                  "motion ran but the physical result was wrong",
                  "re-observe, offset the approach, then retry within budget"),
    "verification": ("independent_recheck",
                     {"recheck_postconditions": True, "recheck_samples": 2},
                     "the self report and the measurement disagreed",
                     "the outcome is re-measured by the independent layer"),
    "communication": ("reconnect_and_retry",
                      {"retry_budget": 2, "reconnect_before_retry": True},
                      "the transport or the action server dropped the request",
                      "a reconnected retry inside the same budget"),
    "budget": ("split_task",
               {"split_legs": True, "max_calls": 40},
               "the declared budget was genuinely too small for the task",
               "the task is split into legs so each fits the budget"),
    "safety": ("retarget_inside_workspace",
               {"clamp_targets_to_workspace": True, "allow_reachable_fallback": True},
               "the request was outside the declared safe region",
               "the next attempt asks for a target that is inside the region"),
}


def propose(diagnosis: Diagnosis, spec: Dict[str, Any], *, attempt: int,
            proposer_id: str = "rule_v1") -> Optional[RepairProposal]:
    """Return a proposal, or None when this failure must not be auto-repaired."""
    if diagnosis.stage == "none":
        return None
    if diagnosis.stage not in REPAIRABLE:
        return None
    entry = _STRATEGY_BY_STAGE.get(diagnosis.stage)
    if entry is None:
        return None
    strategy, patch, rationale, effect = entry
    patch = dict(patch)
    # The template author reads 'retries'; the loop speaks 'retry_budget'. Carry
    # both so a parameter repair is not inert because of a naming mismatch.
    if "retry_budget" in patch:
        patch.setdefault("retries", int(patch["retry_budget"]))
    if diagnosis.stage == "safety":
        # A safety rejection is not a robot problem: never relax, only retarget.
        patch["never_loosen_safety"] = True
    history = spec.get("repair_history") or []
    if len(history) >= MAX_RETRY_BUDGET or attempt > MAX_RETRY_BUDGET:
        return None
    if any(h.get("strategy") == strategy for h in history):
        return None  # the same repair already failed once; do not loop on it

    risk = "low"
    if diagnosis.confidence == "low":
        risk = "medium"
    if diagnosis.stage in ("execution", "planning"):
        risk = "medium"

    return RepairProposal(
        proposal_id="%s-%s-a%d" % (proposer_id, diagnosis.stage, attempt),
        stage=diagnosis.stage,
        strategy=strategy,
        spec_patch=patch,
        rationale=rationale + " (cause=%s, confidence=%s)" % (diagnosis.cause, diagnosis.confidence),
        expected_effect=effect,
        risk=risk,
        validation=[
            "patch_stays_within_declared_caps",
            "no_safety_limit_changed",
            "no_verification_tolerance_changed",
            "program_passes_static_gate",
        ],
    )
