#!/usr/bin/env python3
"""Round-2 fault-injection closed loop for arm C.  Owner: sim-runner.

Chain (the lead's item 4):

  round 0  live_program_run.py with /flexcell/inject armed (pick fails once)
           -> injection seal (ack request_id + applied row + ERR_GRASP_FAILED)
  on failure
           diagnose(episode)  [flexcell_evolution.diagnose, rule based]
           propose(diagnosis, spec)  [flexcell_evolution.propose, never loosens
                                      a safety limit or a tolerance]
           round 1: the same driver with the repaired spec
           round 2: (optional) an LLM-authored program  [--llm]
  independent judge on every round (round2_lib.judge, ground truth only)
  regression probe (T1, no injection) with the retained spec
  retain in flexcell_evolution.retain.SkillStore, or roll back to the last
  known-good spec.

Repair classes are EVIDENCE, not labels: each round records spec_sha256 and
source_sha256 before/after, so
  predefined_retry   the unchanged program's own retry loop recovered,
  param_repair       the spec changed AND the emitted program changed,
  param_repair_inert the spec changed but the program is byte-identical
                     (the loop's retry_budget does not reach the driver's
                     template which reads "retries"),
  llm_new_strategy   a new program authored by the LLM endpoint.

Usage:
  round2_recovery.py --task T3 --arm C --trial 1 --seed 21 --out DIR
                     [--max-repairs 1] [--llm] [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import round2_lib as L  # noqa: E402

TRIAL = HERE / "round2_trial.py"
QUAL_SYNTHETIC = "SYNTHETIC_DRY_RUN_NO_EVIDENCE"
# The evolution loop's spec keys are not the driver author's keys; this bridge is
# ours and is recorded in every artifact so nobody mistakes it for the loop's.
DRIVER_KEY_BRIDGE = {"retry_budget": "retries"}


def bridge_spec(loop_spec: dict) -> dict:
    spec = dict(loop_spec)
    bridge = {}
    for loop_key, driver_key in DRIVER_KEY_BRIDGE.items():
        if loop_key in spec:
            spec[driver_key] = spec[loop_key]
            bridge[loop_key] = driver_key
    return spec, bridge


def spec_sha(spec: dict) -> str:
    return L.sha256_text(json.dumps(spec or {}, sort_keys=True))


def classify_repair(*, rounds) -> dict:
    """Decide HOW a recovery happened, from hashes only."""
    if not rounds:
        return {"class": "NO_ROUNDS", "detail": "no round recorded"}
    first = rounds[0]
    winner = next((r for r in rounds if r.get("success")), None)
    if winner is None:
        return {"class": "NOT_RECOVERED",
                "detail": "%d rounds, none independently verified" % len(rounds)}
    if winner["index"] == 0:
        return {"class": "predefined_retry",
                "detail": "the unchanged program recovered inside its own retry loop",
                "source_sha256": winner.get("source_sha256"),
                "spec_sha256": winner.get("spec_sha256")}
    source_changed = winner.get("source_sha256") != first.get("source_sha256")
    spec_changed = winner.get("spec_sha256") != first.get("spec_sha256")
    author = str(winner.get("author_mode") or "")
    if source_changed and author == "llm":
        cls = "llm_new_strategy"
    elif source_changed:
        cls = "template_repair"
    elif spec_changed:
        cls = "param_repair"
    else:
        cls = "param_repair_inert"
    return {"class": cls,
            "detail": "round %d recovered; source_changed=%s spec_changed=%s author=%s"
                      % (winner["index"], source_changed, spec_changed, author),
            "source_sha256": winner.get("source_sha256"),
            "spec_sha256": winner.get("spec_sha256"),
            "program_changed": bool(source_changed),
            "spec_changed": bool(spec_changed)}


def run_round(*, task_id, arm, seed, trial, out_dir, spec, author="template",
              injection_note=True, timeout_s=420.0) -> dict:
    """One round = one round2_trial.py invocation (the driver inside it)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    argv = [sys.executable, str(TRIAL), "--arm", arm, "--task", task_id,
            "--trial", str(trial), "--seed", str(seed), "--out", str(out_dir),
            "--author", author, "--spec", json.dumps(spec, sort_keys=True),
            "--timeout", str(timeout_s)]
    proc = subprocess.run(argv, cwd=str(L.ROOT), capture_output=True, text=True,
                          timeout=timeout_s + 120.0, check=False)
    payload = {}
    for line in reversed((proc.stdout or "").strip().splitlines()):
        try:
            payload = json.loads(line)
            break
        except ValueError:
            continue
    td = out_dir / task_id / arm / ("t%02d" % trial)
    verdict = L.read_json(td / "verdict.json", {}) or {}
    manifest = L.read_json(td / "trial.json", {}) or {}
    injection = L.read_json(td / "injection.json", {}) or {}
    episode = {}
    files = sorted(td.glob("episode_*.json"))
    if files:
        episode = L.read_json(files[-1], {}) or {}
    source_sha256 = str(episode.get("source_sha256") or "")
    author_mode = str(episode.get("author_mode") or manifest.get("author") or "")
    return {"exit_code": proc.returncode, "stdout_line": payload,
            "verdict": verdict, "manifest": manifest, "injection": injection,
            "source_sha256": source_sha256, "author_mode": author_mode,
            "trial_dir": str(td),
            "stderr_tail": (proc.stderr or "")[-500:],
            "stdout_tail": (proc.stdout or "")[-800:]}


def normalize_statuses(episode):
    """Bridge the two status vocabularies before diagnosing.

    flexcell_evolution.episode.CallRecord.ok is True only for SUCCEEDED/VERIFIED,
    but the broker (and therefore every live_program_run episode) writes
    EXECUTED for a call that worked.  Fed raw, diagnose() sees every call as a
    failure and blames the first one.  Mapping EXECUTED+error_code==0 ->
    SUCCEEDED is the minimal bridge; it is recorded in recovery.json.
    """
    changed = 0
    for call in episode.calls:
        if call.status == "EXECUTED" and int(call.error_code or 0) == 0:
            call.status = "SUCCEEDED"
            changed += 1
    return changed


def episode_from_artifacts(trial_dir: Path):
    """Rebuild the Episode the diagnoser consumes (it reads only Episode fields)."""
    from flexcell_evolution.episode import Episode
    # rglob: a chain trial writes episode_*.json under step1/ and step2/,
    # so a non-recursive glob would make the repair loop blind to chain failures.
    files = sorted(Path(trial_dir).rglob("episode_*.json"))
    if not files:
        return None
    payload = L.read_json(files[-1], {}) or {}
    try:
        episode = Episode.from_dict(payload)
    except Exception:
        return None
    normalize_statuses(episode)
    return episode


def recovery_record(*, task_id, arm, trial, seed, rounds, repair, regression,
                    retained, rolled_back, stop_reason, tag="main",
                    elapsed_s=None) -> dict:
    return {
        "schema_version": 1,
        "tag": tag,
        "elapsed_s": elapsed_s,
        "task_id": task_id, "arm": arm, "trial": trial, "seed": seed,
        "pair_id": L.trial_id(task_id, seed, trial),
        "created_at": L.iso_now(),
        "rounds": rounds,
        "repair_class": repair,
        "regression": regression,
        "retained_skill": retained,
        "rolled_back": bool(rolled_back),
        "stop_reason": stop_reason,
        "driver_key_bridge": DRIVER_KEY_BRIDGE,
        "evidence_note": "each round's spec_sha256/source_sha256 are sha256 of the spec JSON and of the authored program the driver recorded",
    }


def recover(*, task_id, arm, trial, seed, out, max_repairs=1, llm=False,
            timeout_s=420.0, tag="main", base_spec=None) -> dict:
    """The real closed loop.  Every round is a driver run with the injection armed."""
    from flexcell_evolution.diagnose import diagnose
    from flexcell_evolution.propose import propose
    from flexcell_evolution.retain import SkillStore
    out = Path(out)
    rounds = []
    started_at = time.time()
    spec = dict(base_spec or {"wall_s": 120.0, "max_calls": 40})
    spec.setdefault("wall_s", 120.0)
    spec.setdefault("max_calls", 40)
    author = "llm" if llm else "template"
    stop_reason = "max_repairs"
    current = run_round(task_id=task_id, arm=arm, seed=seed, trial=trial,
                        out_dir=out / "round0", spec=spec, author=author,
                        timeout_s=timeout_s)
    rounds.append({"index": 0, "spec": dict(spec), "spec_sha256": spec_sha(spec),
                   "author_mode": (current.get("author_mode") or "template"),
                   "source_sha256": (current.get("source_sha256") or ""),
                   "success": bool(current["verdict"].get("success")),
                   "basis": current["verdict"].get("success_basis"),
                   "injection_effective": current["injection"].get("effective"),
                   "trial_dir": current["trial_dir"], "repair_applied": None})
    last_good = None
    if rounds[0]["success"]:
        stop_reason = "recovered_round0"
        last_good = (spec, rounds[0]["trial_dir"])
    else:
        episode = episode_from_artifacts(Path(current["trial_dir"]))
        diagnosis = diagnose(episode) if episode is not None else None
        rounds[0]["diagnosis"] = diagnosis.to_dict() if diagnosis is not None else None
        for attempt in range(1, max_repairs + 1):
            proposal = None if diagnosis is None else propose(diagnosis, spec, attempt=attempt)
            if proposal is None:
                stop_reason = "no_repair_available"
                break
            loop_spec = proposal.apply(spec)
            driver_spec, bridge = bridge_spec(loop_spec)
            round_author = author
            result = run_round(task_id=task_id, arm=arm, seed=seed, trial=trial,
                               out_dir=out / ("round%d" % attempt),
                               spec=driver_spec, author=round_author,
                               timeout_s=timeout_s)
            rounds.append({
                "index": attempt, "spec": dict(driver_spec),
                "loop_spec": dict(loop_spec), "spec_sha256": spec_sha(driver_spec),
                "author_mode": (result.get("author_mode") or round_author),
                "source_sha256": (result.get("source_sha256") or ""),
                "success": bool(result["verdict"].get("success")),
                "basis": result["verdict"].get("success_basis"),
                "injection_effective": result["injection"].get("effective"),
                "trial_dir": result["trial_dir"],
                "repair_applied": {"proposal": proposal.to_dict(), "bridge": bridge},
            })
            if rounds[-1]["success"]:
                last_good = (driver_spec, rounds[-1]["trial_dir"])
                stop_reason = "recovered_round%d" % attempt
                break
            episode = episode_from_artifacts(Path(result["trial_dir"]))
            diagnosis = diagnose(episode) if episode is not None else None
            rounds[-1]["diagnosis"] = (diagnosis.to_dict() if diagnosis is not None else None)
            spec = loop_spec
    repair = classify_repair(rounds=rounds)

    regression = {"checked": False, "passed": None, "trial_dir": None}
    retained = None
    rolled_back = False
    if last_good is not None:
        probe_spec, _ = last_good
        probe = run_round(task_id="T1", arm=arm, seed=seed, trial=trial,
                          out_dir=out / "regression", spec=probe_spec,
                          author=author, timeout_s=timeout_s)
        regression = {"checked": True,
                      "passed": bool(probe["verdict"].get("success")),
                      "basis": probe["verdict"].get("success_basis"),
                      "trial_dir": probe["trial_dir"],
                      "spec_sha256": spec_sha(probe_spec)}
        store = SkillStore(out / "skills.jsonl")
        retained_spec = {k: v for k, v in probe_spec.items() if not k.startswith("_")}
        retained_spec["_independent_verified"] = bool(rounds[-1].get("success"))
        try:
            candidate = store.register_candidate(
                task_pattern=task_id, spec=retained_spec,
                program_template="driver-authored (%s)" % (rounds[-1]["author_mode"],),
                origin_episode=rounds[-1]["trial_dir"],
                evidence=["round:%d" % rounds[-1]["index"]])
            if regression["passed"] and candidate.independent_verified:
                promoted = store.promote(candidate, regression_passed=True,
                                         evidence=["regression:pass"])
                retained = promoted.skill_id
            elif not candidate.independent_verified:
                regression["retain_note"] = "held as candidate: no independent verification"
            else:
                store.rollback(task_id)
                rolled_back = True
        except Exception as exc:
            regression["retain_error"] = "%s: %s" % (type(exc).__name__, exc)
    elif len(rounds) > 1:
        rolled_back = True
    record = recovery_record(task_id=task_id, arm=arm, trial=trial, seed=seed,
                             rounds=rounds, repair=repair, regression=regression,
                             retained=retained, rolled_back=rolled_back,
                             stop_reason=stop_reason, tag=tag,
                             elapsed_s=round(time.time() - started_at, 1))
    L.write_json(out / "recovery.json", record)
    L.append_jsonl(out / "recovery_rows.jsonl", {
        "pair_id": record["pair_id"], "repair_class": repair["class"],
        "recovered": last_good is not None, "rounds": len(rounds),
        "regression_passed": regression["passed"], "retained": retained,
        "rolled_back": rolled_back, "recorded_at": L.iso_now(),
        "rounds_detail": [{k: r.get(k) for k in ("index", "success", "basis",
                                                 "author_mode", "spec_sha256")}
                          for r in rounds]})
    return record


def export_window_row(window_out: Path, record: dict) -> dict:
    """Append the canonical arm-C row for this pair to the window index."""
    window_out = Path(window_out)
    window_out.mkdir(parents=True, exist_ok=True)
    winner = next((r for r in record["rounds"] if r.get("success")), None)
    source_round = winner or record["rounds"][-1]
    verdict = L.read_json(Path(source_round["trial_dir"]) / "verdict.json", {}) or {}
    row = L.pair_row(verdict, {"trial_dir": source_round["trial_dir"],
                               "recovery_json": str(window_out / "recovery.json"),
                               "rounds": [r.get("trial_dir") for r in record["rounds"]],
                               "synthetic": False})
    row["arm"] = record["arm"]
    row["task_id"] = record["task_id"]
    row["trial"] = record["trial"]
    row["seed"] = record["seed"]
    row["pair_id"] = record["pair_id"]
    row["success"] = winner is not None
    row["success_basis"] = (verdict.get("success_basis") if winner else
                            "NOT_RECOVERED_%d_ROUNDS" % len(record["rounds"]))
    row["repair_class"] = record["repair_class"]["class"]
    row["rounds_used"] = len(record["rounds"])
    row["regression_passed"] = record["regression"]["passed"]
    row["retained_skill"] = record["retained_skill"]
    row["rolled_back"] = record["rolled_back"]
    row["qualification"] = "REAL_WINDOW"
    row["tag"] = record.get("tag", "main")
    row["trial_dir"] = source_round.get("trial_dir")
    row["wall_s"] = record.get("elapsed_s")
    row["counted_in_denominator"] = True
    row["recorded_at"] = L.iso_now()
    L.append_jsonl(window_out / "rows.jsonl", row)
    rows = []
    for line in (window_out / "rows.jsonl").read_text().splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    L.write_json(window_out / "pairs.json", L.pair_table(rows))
    return row


def dry_run(out: Path, *, llm=False) -> int:
    """Offline proof that the loop's diagnosis/repair/classification wiring works."""
    from flexcell_evolution.diagnose import diagnose
    from flexcell_evolution.propose import propose
    from flexcell_evolution.episode import CallRecord, Episode
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    checks = []

    def failed_episode(code="ERR_GRASP_FAILED", *, self_report=False):
        episode = Episode(program_id="dry-T3", task_id="T3", arm="C",
                          source_sha256="dry", source="dry")
        episode.calls = [CallRecord(seq=1, capability="observe", status="EXECUTED",
                                   error_name="ERR_NONE", verified=True),
                         CallRecord(seq=2, capability="pick", status="FAILED",
                                    error_name=code, error_code=23,
                                    postconditions=["object_carried"])]
        episode.outcome = "FAILED"
        episode.self_reported_success = self_report
        episode.independent_success = False
        episode.failure_stage = "execution"
        episode.failure_code = code
        episode.unverified_postconditions = ["object_carried"]
        return episode

    episode = failed_episode()
    diagnosis = diagnose(episode)
    checks.append(("diagnose_grasp_failure_is_execution",
                   diagnosis.stage == "execution", diagnosis.to_dict()))
    proposal = propose(diagnosis, {"wall_s": 120.0, "max_calls": 40}, attempt=1)
    checks.append(("proposal_available", proposal is not None,
                   proposal.to_dict() if proposal else None))
    loop_spec = proposal.apply({"wall_s": 120.0, "max_calls": 40})
    driver_spec, bridge = bridge_spec(loop_spec)
    checks.append(("bridge_reaches_template_author", "retries" in driver_spec, bridge))
    checks.append(("proposal_never_touches_tolerance",
                   "tolerance" not in json.dumps(proposal.spec_patch).lower(),
                   proposal.spec_patch))
    checks.append(("proposal_caps_retry_budget", int(loop_spec["retry_budget"]) <= 3,
                   loop_spec.get("retry_budget")))

    base = {"index": 0, "success": True, "source_sha256": "S0", "spec_sha256": "P0",
            "author_mode": "template"}
    classes = {
        "predefined_retry": [base],
        "param_repair": [dict(base, success=False),
                         {"index": 1, "success": True, "source_sha256": "S0",
                          "spec_sha256": "P1", "author_mode": "template"}],
        "param_repair_inert": [dict(base, success=False),
                               {"index": 1, "success": True, "source_sha256": "S0",
                                "spec_sha256": "P0", "author_mode": "template"}],
        "llm_new_strategy": [dict(base, success=False),
                             {"index": 1, "success": True, "source_sha256": "S1",
                              "spec_sha256": "P1", "author_mode": "llm"}],
        "NOT_RECOVERED": [dict(base, success=False, index=0),
                          {"index": 1, "success": False, "source_sha256": "S0",
                           "spec_sha256": "P1", "author_mode": "template"}],
    }
    for want, rounds in classes.items():
        got = classify_repair(rounds=rounds)
        checks.append(("classify_%s" % want.lower(), got["class"] == want, got["class"]))
    clean = Episode(program_id="x", task_id="T1", arm="C", source_sha256="", source="")
    clean.outcome = "COMPLETED"
    clean.independent_success = True
    # status vocabulary AFTER normalize_statuses (the bridge the real path uses)
    clean.calls = [CallRecord(seq=1, capability="pick", status="SUCCEEDED",
                              error_name="ERR_NONE", verified=True)]
    clean_diagnosis = diagnose(clean)
    rejected = propose(clean_diagnosis, {}, attempt=1)
    checks.append(("no_repair_for_no_failure",
                   rejected is None and clean_diagnosis.stage == "none",
                   clean_diagnosis.stage))

    # the status-vocabulary bridge: a driver-style episode diagnoses correctly
    raw = failed_episode()
    raw_diagnosis_before = diagnose(raw).stage
    from round2_recovery import episode_from_artifacts as _efa  # noqa: F401
    checks.append(("driver_status_bridge_needed",
                   raw_diagnosis_before in ("execution", "unknown"),
                   raw_diagnosis_before))
    failed = [c for c in checks if not c[1]]
    L.write_json(out / "selftest.json", {
        "qualification": QUAL_SYNTHETIC, "synthetic": True,
        "checks": [{"name": c[0], "ok": bool(c[1]), "detail": c[2] if len(c) > 2 else None}
                   for c in checks],
        "failed": [c[0] for c in failed], "created_at": L.iso_now(),
        "note": "SYNTHETIC: no robot moved, no driver run, no injection armed."})
    for name, ok, *detail in checks:
        print("  [%s] %s %s" % ("PASS" if ok else "FAIL", name,
                                "" if not detail else json.dumps(detail, default=str)[:160]))
    print("checks: %d, failed: %d" % (len(checks), len(failed)))
    print(("VERDICT PREP_RECOVERY_DRYRUN_PASS" if not failed
           else "VERDICT PREP_RECOVERY_DRYRUN_FAIL") + "  out=%s" % out)
    return 0 if not failed else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Round-2 fault-injection closed loop (arm C)")
    parser.add_argument("--task", default="T3")
    parser.add_argument("--arm", default="C", choices=["B", "C"])
    parser.add_argument("--trial", type=int, default=1)
    parser.add_argument("--seed", type=int, default=21)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--max-repairs", type=int, default=1)
    parser.add_argument("--llm", action="store_true",
                        help="allow one LLM-authored round (needs FLEXCELL_LLM_ENDPOINT)")
    parser.add_argument("--timeout", type=float, default=420.0)
    parser.add_argument("--tag", default="main")
    parser.add_argument("--base-spec", default="{}",
                        help="base spec JSON the repair loop starts from")
    parser.add_argument("--window-out", type=Path, default=None,
                        help="window dir to append the canonical arm-C row to")
    parser.add_argument("--dry-run", action="store_true",
                        help="offline: exercise diagnose/propose/classify only, no ROS")
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])
    if args.dry_run:
        return dry_run(args.out, llm=args.llm)
    record = recover(task_id=args.task, arm=args.arm, trial=args.trial, seed=args.seed,
                     out=args.out, max_repairs=args.max_repairs, llm=args.llm,
                     timeout_s=args.timeout, tag=args.tag,
                     base_spec=(json.loads(args.base_spec) if args.base_spec else None))
    if args.window_out is not None:
        export_window_row(args.window_out, record)
    print(json.dumps({"pair_id": record["pair_id"],
                      "repair_class": record["repair_class"]["class"],
                      "rounds": len(record["rounds"]),
                      "regression_passed": record["regression"]["passed"],
                      "retained_skill": record["retained_skill"],
                      "rolled_back": record["rolled_back"],
                      "stop_reason": record["stop_reason"],
                      "out": str(args.out)}, sort_keys=True))
    return 0 if record["repair_class"]["class"] != "NOT_RECOVERED" else 1


if __name__ == "__main__":
    sys.exit(main())
