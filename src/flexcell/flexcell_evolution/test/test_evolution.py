"""Unit tests for the evolution loop. No ROS, no simulator, no network."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from flexcell_evolution.diagnose import diagnose
from flexcell_evolution.episode import CallRecord, Episode, source_digest
from flexcell_evolution.loop import evolve
from flexcell_evolution.propose import MAX_CALLS, MAX_RETRY_BUDGET, propose
from flexcell_evolution.retain import SkillStore


def make_episode(outcome="FAILED", calls=None, **kwargs):
    episode = Episode(program_id="p1", task_id="t1", arm="C",
                      source_sha256=source_digest("x"), outcome=outcome)
    episode.calls = list(calls or [])
    for key, value in kwargs.items():
        setattr(episode, key, value)
    return episode


def call(seq=1, capability="pick", **kwargs):
    record = CallRecord(seq=seq, capability=capability, status="FAILED")
    for key, value in kwargs.items():
        setattr(record, key, value)
    return record


# ---------------------------------------------------------------- diagnosis
def test_diagnosis_grasp_failure_is_execution_stage():
    episode = make_episode(calls=[call(error_name="ERR_GRASP_FAILED", error_code=23)])
    result = diagnose(episode)
    assert result.stage == "execution"
    assert "reobserve_and_retry" in result.hints


def test_diagnosis_stale_world_is_perception_not_execution():
    episode = make_episode(calls=[call(capability="observe",
                                    error_name="ERR_WORLD_STATE_UNAVAILABLE", error_code=22)])
    assert diagnose(episode).stage == "perception"


def test_diagnosis_ik_failure_is_planning():
    episode = make_episode(calls=[call(capability="move_ee",
                                    error_name="ERR_IK_UNREACHABLE", error_code=10)])
    assert diagnose(episode).stage == "planning"


def test_diagnosis_safety_rejection_is_not_a_robot_failure():
    episode = make_episode(calls=[call(safety_code="REJECT_WORKSPACE", accepted=False,
                                    error_name="ERR_SAFETY_REJECTED")])
    result = diagnose(episode)
    assert result.stage == "safety"
    assert "do_not_loosen_safety" in result.hints


def test_diagnosis_self_report_without_measurement_is_verification_stage():
    episode = make_episode(calls=[CallRecord(seq=1, capability="pick", status="SUCCEEDED")],
                          self_reported_success=True, independent_success=False,
                          unverified_postconditions=["object_at_zone"])
    result = diagnose(episode)
    assert result.stage == "verification"
    assert result.cause == "SELF_REPORT_DISAGREES_WITH_MEASUREMENT"


def test_diagnosis_timeout_without_call_failure_is_budget():
    episode = make_episode(outcome="TIMEOUT", calls=[])
    assert diagnose(episode).stage == "unknown" or diagnose(episode).stage == "budget"


def test_success_diagnoses_to_none():
    episode = make_episode(outcome="COMPLETED", independent_success=True)
    assert diagnose(episode).stage == "none"


# ---------------------------------------------------------------- proposal
def test_safety_proposal_never_relaxes_a_limit():
    episode = make_episode(calls=[call(safety_code="REJECT_WORKSPACE")])
    diagnosis = diagnose(episode)
    proposal = propose(diagnosis, {}, attempt=1)
    assert proposal is not None
    assert proposal.spec_patch.get("never_loosen_safety") is True
    for forbidden in ("workspace_box", "tolerance_m", "max_world_age_s_upper",
                      "safety_limits", "verify_tolerance_m"):
        assert forbidden not in proposal.spec_patch


def test_retry_budget_is_capped():
    episode = make_episode(calls=[call(error_name="ERR_GRASP_FAILED")])
    diagnosis = diagnose(episode)
    proposal = propose(diagnosis, {"retry_budget": 3}, attempt=1)
    patched = proposal.apply({"retry_budget": 3})
    assert patched["retry_budget"] <= MAX_RETRY_BUDGET


def test_calls_budget_is_capped():
    diagnosis = diagnose(make_episode(calls=[call(error_name="ERR_GRASP_FAILED")]))
    proposal = propose(diagnosis, {}, attempt=1)
    patched = proposal.apply({"max_calls": 10 ** 6})
    assert patched["max_calls"] <= MAX_CALLS


def test_same_strategy_is_not_proposed_twice():
    diagnosis = diagnose(make_episode(calls=[call(error_name="ERR_GRASP_FAILED")]))
    first = propose(diagnosis, {}, attempt=1)
    again = propose(diagnosis, {"repair_history": [{"strategy": first.strategy}]}, attempt=2)
    assert again is None


def test_no_proposal_for_unrepairable_stage():
    episode = make_episode(outcome="REJECTED", failure_stage="authoring",
                           failure_code="PROGRAM_REJECTED")
    assert propose(diagnose(episode), {}, attempt=1) is None


# ---------------------------------------------------------------- retention
def test_promotion_requires_independent_verification(tmp_path):
    store = SkillStore(tmp_path / "skills.jsonl")
    candidate = store.register_candidate("pick_place_single", {"retry_budget": 2}, "src", "ep1", [])
    assert candidate.state == "CANDIDATE"
    try:
        store.promote(candidate, regression_passed=True, evidence=[])
    except ValueError as exc:
        assert "independent verification" in str(exc)
    else:
        raise AssertionError("promotion without independent verification must fail")


def test_promotion_requires_regression(tmp_path):
    store = SkillStore(tmp_path / "skills.jsonl")
    candidate = store.register_candidate("p", {"_independent_verified": True}, "src", "ep1", [])
    assert candidate.independent_verified is True
    try:
        store.promote(candidate, regression_passed=False, evidence=[])
    except ValueError as exc:
        assert "regression" in str(exc)
    else:
        raise AssertionError("promotion without regression must fail")


def test_rollback_returns_previous_version(tmp_path):
    store = SkillStore(tmp_path / "skills.jsonl")
    first = store.register_candidate("p", {"v": 1}, "src1", "ep1", [])
    _ = first
    second = store.register_candidate("p", {"v": 2}, "src2", "ep2", [])
    assert second.version == 2
    previous = store.rollback("p")
    assert previous is not None and previous.version == 1
    assert store.latest("p").state == "DEPRECATED"


# ---------------------------------------------------------------- loop
def fake_author(task_text, world, spec):
    return "PROGRAM spec=%s" % json.dumps(spec, sort_keys=True)


def test_loop_recovers_on_second_round(tmp_path):
    store = SkillStore(tmp_path / "skills.jsonl")
    seen = []

    def run(source, spec, task_id):
        seen.append(spec)
        episode = Episode(program_id=task_id, task_id="t1", arm="C",
                          source_sha256=source_digest(source))
        if len(seen) == 1:
            episode.outcome = "FAILED"
            episode.failure_stage = "execution"
            episode.failure_code = "ERR_GRASP_FAILED"
            episode.calls = [call(error_name="ERR_GRASP_FAILED", error_code=23)]
            episode.independent_success = False
        else:
            episode.outcome = "COMPLETED"
            episode.independent_success = True
            episode.calls = [CallRecord(seq=1, capability="pick", status="SUCCEEDED")]
        return episode

    record = evolve(task_id="t1", task_text="pick A", world={}, spec={"retry_budget": 1},
                    run=run, author=fake_author, store=store,
                    regression=lambda source, spec: True, max_rounds=2)
    assert record.recovered is True
    assert record.rounds_used == 2
    assert len(seen) == 2 and seen[1]["retry_budget"] >= 2


def test_loop_stops_when_no_repair_is_available(tmp_path):
    def run(source, spec, task_id):
        episode = Episode(program_id=task_id, task_id="t1", arm="C",
                          source_sha256=source_digest(source))
        episode.outcome = "REJECTED"
        episode.failure_stage = "authoring"
        episode.failure_code = "PROGRAM_REJECTED"
        return episode

    record = evolve(task_id="t1", task_text="bad", world={}, spec={},
                    run=run, author=fake_author, store=SkillStore(tmp_path / "s.jsonl"),
                    regression=lambda source, spec: True, max_rounds=3)
    assert record.recovered is False
    assert record.stop_reason.startswith("no_repair_available")
    assert record.retained_skill is None


def test_loop_does_not_promote_when_regression_fails(tmp_path):
    store = SkillStore(tmp_path / "skills.jsonl")

    def run(source, spec, task_id):
        episode = Episode(program_id=task_id, task_id="t1", arm="C",
                          source_sha256=source_digest(source))
        episode.independent_success = True
        episode.outcome = "COMPLETED"
        return episode

    record = evolve(task_id="t1", task_text="ok", world={}, spec={},
                    run=run, author=fake_author, store=store,
                    regression=lambda source, spec: False, max_rounds=1)
    assert record.retained_skill is None
    assert store.latest("t1") is not None
    assert store.latest("t1").state == "CANDIDATE"
