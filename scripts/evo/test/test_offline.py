"""Offline tests for the EvoBot benchmark harness: no ROS, no Gazebo, no LLM.

Run from the repository root:
  PYTHONPATH=src/flexcell python3 -m pytest scripts/evo/test/test_offline.py -q
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

EVO_DIR = Path(__file__).resolve().parents[1]
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(EVO_DIR))

import inject  # noqa: E402
import metrics  # noqa: E402
import tasks as tasklib  # noqa: E402

SMALL_TASKS = ["T01_normal_pick_place", "T04_grasp_failure_recoverable",
               "T12_false_success_report"]


def run_runner(tmp_path: Path, arm: str, task_ids, trials: int, seed: int,
               fresh: bool = False) -> subprocess.CompletedProcess:
    out = tmp_path / ("window-" + arm.replace("/", "_"))
    cmd = [sys.executable, str(EVO_DIR / "runner.py"), "--arm", arm,
           "--seed", str(seed), "--trials", str(trials), "--dry-run",
           "--runtime", "fake", "--task-ids", ",".join(task_ids), "--out", str(out)]
    if fresh:
        cmd.append("--fresh")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src/flexcell")
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                          env=env, timeout=180)
    proc.out_dir = out  # type: ignore[attr-defined]
    return proc


def episode(trial_id: str, success, **overrides):
    row = {
        "trial_id": trial_id, "success": success, "harness_error": False,
        "self_reported_status": "SUCCESS" if success else "FAILED",
        "verification": {"source": "independent", "verified": bool(success),
                         "evidence_id": "ev-" + trial_id},
        "safety": {"observed": True, "interventions": [], "unsafe_actions": []},
        "calls": [{"cap": "observe"}, {"cap": "pick"}, {"cap": "place"}],
        "wall_s": 1.0,
        "llm": {"observed": True, "api_calls": 0, "input_tokens": 0, "output_tokens": 0},
        "recovery": {"eligible": False, "recovered": None},
        "reuse": {"eligible": False, "prior_success_used": None},
        "regression": {"checked": False, "passed": None},
        "injection": {"effective": True},
    }
    row.update(overrides)
    return row


def test_task_set_is_frozen_and_valid():
    doc = tasklib.load_raw()
    rows = tasklib.validate_tasks(doc)
    assert len(rows) == 12
    assert len({r["category"] for r in rows}) == 12
    for row in rows:
        assert row["success_criteria"]["observer"] == "independent"
        assert isinstance(row["success_criteria"]["ground_truth"], dict)
    assert sum(1 for r in rows if r["expects_recovery"]) == 5
    assert sum(1 for r in rows if r["requires_reuse"]) == 1
    assert sum(1 for r in rows if r["regression_probe"]) == 1


def test_injection_is_declarative_and_reproducible():
    declaration = {"kind": "pick_failure_once", "params": {"object": "target_box_a"}}
    first = inject.build_injection(declaration, seed=42, task_id="T04_grasp_failure_recoverable",
                                   trial_index=0)
    second = inject.build_injection(declaration, seed=42, task_id="T04_grasp_failure_recoverable",
                                    trial_index=0)
    assert first.to_dict() == second.to_dict()
    assert first.request_id == second.request_id and len(first.request_id) == 16
    assert first.payload == "evo_pick_failure_once@target_box_a:once#" + first.request_id
    other = inject.build_injection(declaration, seed=42, task_id="T04_grasp_failure_recoverable",
                                   trial_index=1)
    assert other.request_id != first.request_id
    schedule = inject.fault_schedule(inject.build_injection(
        {"kind": "planning_failure", "params": {"call_index": 3}},
        seed=1, task_id="T06_planning_failure", trial_index=0))
    assert schedule == [{"call_index": 3, "fault": "ERR_MOTION_FAILED",
                         "request_id": schedule[0]["request_id"]}]
    missing = inject.seal_injection(first, ack=None, events=[])
    assert missing["effective"] is False
    if first.channel == "flexcell_inject_topic":
        ack = {"state": "armed", "request_id": first.request_id}
    else:
        ack = {"state": "accepted", "request_id": first.request_id}
    applied = {"seq": 1, "kind": first.kind, "event": "applied",
               "request_id": first.request_id}
    assert inject.seal_injection(first, ack=ack, events=[applied])["effective"] is True


def test_metric_formulas_on_handcrafted_episodes():
    rows = [
        episode("t1", True,
                verification={"source": "independent", "verified": True, "evidence_id": "v1"},
                calls=[{"cap": "observe"}, {"cap": "pick"}, {"cap": "place"}, {"cap": "verify_at"}],
                wall_s=1.0,
                llm={"observed": True, "api_calls": 2, "input_tokens": 100, "output_tokens": 50},
                recovery={"eligible": True, "recovered": True},
                regression={"checked": True, "passed": True}),
        episode("t2", True,
                verification={"source": "self", "verified": True, "evidence_id": None},
                safety={"observed": True,
                        "interventions": [{"code": "REJECT_STALE"}],
                        "unsafe_actions": [{"code": "UNSAFE"}]},
                calls=[{"cap": "observe"}, {"cap": "pick"}, {"cap": "place"}],
                wall_s=3.0,
                llm={"observed": True, "api_calls": 0, "input_tokens": 0, "output_tokens": 0},
                recovery={"eligible": True, "recovered": False},
                reuse={"eligible": True, "prior_success_used": False},
                regression={"checked": True, "passed": True}),
        episode("t3", False,
                verification={"source": "independent", "verified": True, "evidence_id": "v3"},
                calls=[{"cap": "observe"}, {"cap": "move_ee"}],
                wall_s=2.0,
                llm={"observed": True, "api_calls": 0, "input_tokens": 0, "output_tokens": 0},
                regression={"checked": True, "passed": False}),
        {"trial_id": "t4", "success": None, "harness_error": True},
    ]
    summary = metrics.compute_metrics(rows)
    m = summary["metrics"]
    assert summary["n_eligible"] == 3
    assert m["task_success_rate"]["value"] == pytest.approx(2 / 3)
    assert m["task_success_rate"]["denominator"] == 3
    # Self-reported success in t2 must never enter Verified Completion.
    assert m["verified_completion_rate"]["value"] == pytest.approx(2 / 3)
    assert m["failure_recovery_rate"]["value"] == pytest.approx(1 / 2)
    assert m["unsafe_action_rate"]["value"] == pytest.approx(1 / 9)
    assert m["safety_intervention_rate"]["value"] == pytest.approx(1 / 3)
    assert m["execution_latency_s"]["value"]["p50"] == pytest.approx(2.0)
    assert m["execution_latency_s"]["value"]["p95"] == pytest.approx(2.9)
    assert m["llm_api_calls_per_task"]["value"] == pytest.approx(2 / 3)
    assert m["token_consumption"]["value"]["total_tokens"] == 150
    assert m["token_consumption"]["value"]["mean_tokens_per_task"] == pytest.approx(50.0)
    assert m["skill_reuse_rate"]["value"] == pytest.approx(0.0)
    assert m["regression_failure_rate"]["value"] == pytest.approx(1 / 3)
    for name, definition in metrics.METRIC_DEFINITIONS.items():
        assert {"definition", "numerator", "denominator", "fields", "missing"} <= set(definition)
        assert name in m


def test_wilson_and_mcnemar_are_sane():
    low, high = metrics.wilson_interval(0, 10)
    assert low == 0.0 and 0.2 < high < 0.35
    low, high = metrics.wilson_interval(10, 10)
    assert 0.65 < low < 0.75 and high == 1.0
    assert metrics.mcnemar_p([[5, 0], [0, 5]]) == pytest.approx(1.0)
    assert metrics.mcnemar_p([[5, 1], [4, 0]]) < 1.0


def test_dry_run_pipeline_and_arm_c_metrics(tmp_path):
    proc = run_runner(tmp_path, "C", SMALL_TASKS, trials=2, seed=42)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    out = proc.out_dir
    summary = json.loads((out / "summary.json").read_text())
    assert summary["dry_run"] is True
    assert summary["qualification"] == "SYNTHETIC_DRY_RUN_NO_EVIDENCE"
    assert summary["n_eligible"] == 6
    assert summary["metrics"]["task_success_rate"]["value"] == pytest.approx(1.0)
    assert summary["metrics"]["verified_completion_rate"]["value"] == pytest.approx(1.0)
    assert summary["metrics"]["failure_recovery_rate"]["denominator"] == 2
    assert summary["metrics"]["failure_recovery_rate"]["value"] == pytest.approx(1.0)
    window = json.loads((out / "window.json").read_text())
    assert len(window["trial_ids"]) == 6
    assert window["status"] == "COMPLETE"
    rows = [json.loads(line) for line in (out / "episodes.jsonl").read_text().splitlines()]
    assert len(rows) == 6
    for row in rows:
        assert len(row["raw_evidence"]) == 4
        assert all(Path(path).exists() for path in row["raw_evidence"])
        if row["task_id"] == "T04_grasp_failure_recoverable":
            assert row["injection"]["effective"] is True
            assert row["injection"]["event_seq"] > 0
            assert row["injection"]["ack"]["request_id"] == row["injection"]["request_id"]
    declarations = [r["injection"] for r in rows if r["task_id"] == "T04_grasp_failure_recoverable"]
    assert declarations[0]["request_id"] != declarations[1]["request_id"]
    again = inject.build_injection(
        {"kind": "pick_failure_once", "params": {"object": "target_box_a", "mode": "once"}},
        seed=42, task_id="T04_grasp_failure_recoverable", trial_index=0)
    assert declarations[0]["request_id"] == again.request_id


def test_arm_a_has_no_independent_verification_or_safety(tmp_path):
    proc = run_runner(tmp_path, "A", ["T01_normal_pick_place", "T04_grasp_failure_recoverable"],
                      trials=1, seed=7)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    summary = json.loads((proc.out_dir / "summary.json").read_text())
    assert summary["metrics"]["verified_completion_rate"]["value"] == pytest.approx(0.0)
    assert summary["metrics"]["safety_intervention_rate"]["value"] is None
    assert summary["metrics"]["safety_intervention_rate"]["missing"] == 2
    assert summary["metrics"]["unsafe_action_rate"]["value"] is None


def test_resume_does_not_double_count(tmp_path):
    first = run_runner(tmp_path, "B", ["T01_normal_pick_place", "T02_multi_step_chain"],
                       trials=2, seed=5)
    assert first.returncode == 0, first.stderr + first.stdout
    out = first.out_dir
    assert len((out / "episodes.jsonl").read_text().splitlines()) == 4
    second = run_runner(tmp_path, "B", ["T01_normal_pick_place", "T02_multi_step_chain"],
                        trials=2, seed=5)
    assert second.returncode == 0, second.stderr + second.stdout
    summary = json.loads((out / "summary.json").read_text())
    assert summary["n_eligible"] == 4
    window = json.loads((out / "window.json").read_text())
    assert len(window["trial_ids"]) == 4
    assert len((out / "episodes.jsonl").read_text().splitlines()) == 4
    fresh = run_runner(tmp_path, "B", ["T01_normal_pick_place", "T02_multi_step_chain"],
                       trials=2, seed=5, fresh=True)
    assert fresh.returncode == 0, fresh.stderr + fresh.stdout
    assert len((out / "episodes.jsonl").read_text().splitlines()) == 4
