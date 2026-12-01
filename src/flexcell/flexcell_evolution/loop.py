"""The closed loop: Observe -> Diagnose -> Propose -> Validate -> Execute ->
Verify -> Retain / Rollback.

The loop is deliberately boring. It has three properties that make its results
citable:

  1. A round only counts as a recovery when the INDEPENDENT verifier says the
     postcondition holds. A program that reports success does not end the loop.
  2. Every repair is a spec change recorded next to the episode it came from, so
     the rollout can be replayed.
  3. Rollback is always available: if the repaired program does not verify, or a
     regression task breaks, the spec returns to the last known-good one and the
     candidate skill is never promoted.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .diagnose import Diagnosis, diagnose
from .episode import Episode
from .propose import RepairProposal, propose
from .retain import SkillRecord, SkillStore


@dataclass
class Round:
    index: int
    proposal: Optional[Dict[str, Any]]
    episode: str
    independent_success: bool
    failure_stage: str
    failure_code: str
    diagnosis: Optional[Dict[str, Any]]
    note: str = ""


@dataclass
class EvolutionRecord:
    task_id: str
    task_text: str
    arm: str
    rounds: List[Round] = field(default_factory=list)
    recovered: bool = False
    rounds_used: int = 0
    final_spec: Dict[str, Any] = field(default_factory=dict)
    retained_skill: Optional[str] = None
    rolled_back: bool = False
    stop_reason: str = ""
    started_wall: float = field(default_factory=time.time)
    wall_s: float = 0.0

    def to_dict(self):
        payload = asdict(self)
        payload["rounds"] = [asdict(r) for r in self.rounds]
        return payload


Runner = Callable[..., Episode]
Author = Callable[..., str]
StaticGate = Callable[[str], Optional[str]]
Regression = Callable[[str, Dict[str, Any]], bool]


def evolve(
    *,
    task_id: str,
    task_text: str,
    world: Any,
    spec: Dict[str, Any],
    run: Runner,
    author: Author,
    store: Optional[SkillStore] = None,
    static_gate: Optional[StaticGate] = None,
    regression: Optional[Regression] = None,
    arm: str = "C",
    max_rounds: int = 3,
    evidence_dir: Optional[Path] = None,
    log: Callable[[str], None] = lambda message: None,
) -> EvolutionRecord:
    """Run one task, and repair it at most max_rounds times.

    run(source, spec=..., task_id=...) must return an Episode whose
    independent_success field was produced by the safety layer, not by the
    program.
    """
    started = time.time()
    record = EvolutionRecord(task_id=task_id, task_text=task_text, arm=arm)
    current_spec = dict(spec)
    last_good_spec = dict(spec)
    last_good_episode: Optional[Episode] = None
    template = ""
    program_key = task_id.replace("/", "_")

    for index in range(max_rounds + 1):
        source = author(task_text, world, current_spec)
        template = source
        static_error = static_gate(source) if static_gate else None
        if static_error:
            record.stop_reason = "static_gate: " + static_error
            record.rolled_back = index > 0
            break

        episode = run(source, spec=current_spec, task_id="%s-r%d" % (task_id, index))
        record.rounds.append(Round(
            index=index,
            proposal=None if index == 0 else record.rounds[-1].proposal if record.rounds else None,
            episode=episode.program_id,
            independent_success=episode.independent_success,
            failure_stage=episode.failure_stage,
            failure_code=episode.failure_code,
            diagnosis=None,
            note=episode.author_mode,
        ))
        log("round %d: outcome=%s independent=%s stage=%s code=%s"
            % (index, episode.outcome, episode.independent_success,
               episode.failure_stage, episode.failure_code))

        if evidence_dir is not None:
            Episode.write(episode, Path(evidence_dir))

        if episode.independent_success:
            record.recovered = index > 0
            record.rounds_used = index + 1
            record.final_spec = current_spec
            last_good_spec = current_spec
            last_good_episode = episode
            break

        diagnosis = diagnose(episode)
        record.rounds[-1].diagnosis = diagnosis.to_dict()
        evidence = ["episode:%s" % episode.program_id] + diagnosis.evidence
        log("  diagnosis: stage=%s cause=%s confidence=%s"
            % (diagnosis.stage, diagnosis.cause, diagnosis.confidence))

        if index == max_rounds:
            record.stop_reason = "max_rounds"
            break

        proposal = propose(diagnosis, current_spec, attempt=index + 1)
        if proposal is None:
            record.stop_reason = "no_repair_available:%s:%s" % (diagnosis.stage, diagnosis.cause)
            record.rolled_back = index > 0
            break

        if index > 0:
            record.rounds[-1].proposal = proposal.to_dict()
        candidate_spec = proposal.apply(current_spec)
        log("  propose: %s -> %s" % (proposal.strategy, candidate_spec))
        current_spec = candidate_spec

    # ---- retain / rollback ------------------------------------------------
    if last_good_episode is not None and store is not None:
        candidate = store.register_candidate(
            task_pattern=program_key,
            spec={k: v for k, v in last_good_spec.items() if not k.startswith("_")},
            program_template=template,
            origin_episode=last_good_episode.program_id,
            evidence=["episode:%s" % last_good_episode.program_id],
        )
        passed = True
        if regression is not None:
            try:
                passed = bool(regression(template, last_good_spec))
            except Exception as exc:  # a crashing regression is a failing one
                passed = False
                candidate.notes = ["regression raised: %r" % (exc,)]
        if passed and candidate.independent_verified:
            promoted = store.promote(candidate, regression_passed=True,
                                     evidence=["regression:pass"])
            record.retained_skill = promoted.skill_id
            log("  retained: %s" % promoted.skill_id)
        else:
            candidate.notes = ["held as candidate: independent_verified=%s regression=%s"
                               % (candidate.independent_verified, passed)]
            log("  candidate held, not promoted")
    elif last_good_episode is None:
        record.rolled_back = bool(record.rounds)

    record.wall_s = time.time() - started
    return record
