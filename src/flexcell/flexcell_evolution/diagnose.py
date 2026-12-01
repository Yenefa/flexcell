"""Failure diagnosis: turn one Episode into a stage + cause + repair hints.

The diagnoser is deterministic and evidence-based. It never reads free text and
never guesses: every Diagnosis carries the CallRecords that produced it, so a
reviewer can recompute the verdict by hand.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Tuple

from .episode import CallRecord, Episode, STAGES

# Substring -> stage. Longest/most specific first; the first match wins.
CODE_STAGE = (
    ("ERR_WORLD_STATE_UNAVAILABLE", "perception"),
    ("ERR_STALE_WORLD", "perception"),
    ("ERR_OBJECT_UNKNOWN", "perception"),
    ("ERR_FRESHNESS", "perception"),
    ("ERR_IK_UNREACHABLE", "planning"),
    ("ERR_NO_COLLISION_FREE_PLAN", "planning"),
    ("ERR_PLANNING_TIMEOUT", "planning"),
    ("ERR_GOAL_STATE_INVALID", "planning"),
    ("ERR_CONTROLLER_REJECTED", "control"),
    ("ERR_EXECUTION_FAILED", "control"),
    ("ERR_EXECUTION_TIMEOUT", "control"),
    ("ERR_GRASP_FAILED", "execution"),
    ("ERR_PLACE_FAILED", "execution"),
    ("ERR_NOT_CARRIED", "execution"),
    ("ERR_MOTION_FAILED", "execution"),
    ("ERR_POSE_NOT_REACHED", "execution"),
    ("ERR_RECOVERY_EXHAUSTED", "budget"),
    ("ERR_RESOURCE_BUSY", "communication"),
    ("ERR_INVALID_GOAL", "authoring"),
)


@dataclass
class Diagnosis:
    stage: str
    cause: str
    confidence: str                      # "high" | "medium" | "low"
    evidence: List[str] = field(default_factory=list)
    hints: Tuple[str, ...] = ()
    untrusted: bool = False              # True when the stage is only inferred

    def to_dict(self):
        return {
            "stage": self.stage,
            "cause": self.cause,
            "confidence": self.confidence,
            "evidence": list(self.evidence),
            "hints": list(self.hints),
            "untrusted": self.untrusted,
        }


def _stage_for_code(code: str) -> str:
    for needle, stage in CODE_STAGE:
        if needle in code:
            return stage
    return "unknown"


def _failures(episode: Episode) -> List[CallRecord]:
    return [c for c in episode.calls if not c.ok]


def diagnose(episode: Episode) -> Diagnosis:
    """Classify why the episode did not verified-complete.

    Order of evidence matters: a safety rejection is not a robot failure, and a
    false postcondition (verification stage) is a different repair from a grasp
    that physically failed (execution stage). Confusing the two is what makes a
    recovery loop "fix" the wrong thing.
    """
    evidence: List[str] = []
    failures = _failures(episode)

    if episode.outcome == "REJECTED" or episode.failure_stage == "authoring":
        return Diagnosis("authoring", episode.failure_code or "PROGRAM_REJECTED", "high",
                         ["outcome=%s failure=%s" % (episode.outcome, episode.failure_code)],
                         ("fix_program",))

    rejected = episode.rejected_calls
    if rejected:
        first = rejected[0]
        for call in rejected:
            evidence.append("call#%d %s safety=%s failed_checks=%s"
                            % (call.seq, call.capability, call.safety_code,
                               ",".join(call.checks_failed) or "none"))
        return Diagnosis("safety", first.safety_code or "SAFETY_REJECTED", "high", evidence,
                         ("retarget_within_workspace", "do_not_loosen_safety"))

    if not failures and episode.outcome == "TIMEOUT":
        return Diagnosis("budget", "WALL_OR_CALL_BUDGET_EXHAUSTED", "high",
                         ["outcome=TIMEOUT with no failed capability call"],
                         ("raise_budget", "split_task"))

    if not failures:
        if episode.independent_success:
            return Diagnosis("none", "NO_FAILURE", "high", ["independent_success=True"], ())
        missing = episode.unverified_postconditions or ["<no calls>"]
        for name in missing:
            evidence.append("postcondition not verified: %s" % name)
        if episode.self_reported_success and not episode.independent_success:
            evidence.append("self_report=True but independent_success=False")
            return Diagnosis("verification", "SELF_REPORT_DISAGREES_WITH_MEASUREMENT",
                             "high", evidence, ("add_independent_recheck",))
        return Diagnosis("verification", "POSTCONDITION_UNMET", "medium", evidence,
                         ("add_independent_recheck",))

    stage_counts = {}
    for call in failures:
        code = call.error_name or ("%d" % call.error_code)
        stage = _stage_for_code(code)
        if stage == "unknown" and call.status == "TIMEOUT":
            stage = "communication"
        if stage == "unknown" and call.status == "ERROR":
            stage = "communication"
        stage_counts[stage] = stage_counts.get(stage, 0) + 1
        evidence.append("call#%d %s -> %s (%s) status=%s"
                        % (call.seq, call.capability, code, stage, call.status))

    first = failures[0]
    code = first.error_name or str(first.error_code)
    stage = _stage_for_code(code)
    if stage == "unknown":
        stage = "communication" if first.status in ("TIMEOUT", "ERROR") else "execution"
        untrusted = True
    else:
        untrusted = False

    if episode.outcome == "TIMEOUT" and stage not in ("communication",):
        evidence.append("program hit its wall-clock or iteration budget")
        stage = "budget"

    hints: Tuple[str, ...]
    if stage == "perception":
        hints = ("refresh_before_act", "reobserve_and_retry")
    elif stage == "planning":
        hints = ("retarget_reachable_pose", "reduce_reach_or_height")
    elif stage == "control":
        hints = ("retry_once_same_goal", "slow_down_profile")
    elif stage == "execution":
        hints = ("adjust_approach", "reobserve_and_retry", "retarget_reachable_pose")
    elif stage == "verification":
        hints = ("add_independent_recheck", "widen_sample")
    elif stage == "communication":
        hints = ("reconnect_and_retry",)
    elif stage == "budget":
        hints = ("raise_budget", "split_task")
    else:
        hints = ("manual_review",)

    confidence = "high" if not untrusted else "low"
    if len(stage_counts) > 1:
        confidence = "medium" if confidence == "high" else "low"
        evidence.append("mixed stages: %s" % stage_counts)

    return Diagnosis(stage, code, confidence, evidence, hints, untrusted)
