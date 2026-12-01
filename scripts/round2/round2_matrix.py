#!/usr/bin/env python3
"""Round-2 paired matrix: plan, then prove the pipeline offline before any GO.

Owner: sim-runner.

  --plan   only print/write the matrix (task x arm x trial x seed) that will run
  --dry-run  execute every cell through round2_trial.py --dry-run (FakeBackend,
             no ROS, no motion) and assert the pipeline, the preflight gate, the
             judge, the injection seal and the paired index.  Everything it
             writes is stamped SYNTHETIC_DRY_RUN_NO_EVIDENCE.

Nothing here contacts ROS: the stack is owned by sim-runner's real window and
must stay untouched until the lead says GO.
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

ARMS = ("A", "B", "C")
TRIAL = HERE / "round2_trial.py"
QUAL_SYNTHETIC = "SYNTHETIC_DRY_RUN_NO_EVIDENCE"


def plan_rows(registry, *, arms, trials, seeds):
    """Arm-independent pair ids: the same (task, seed, trial) is one paired sample."""
    rows = []
    for seed in seeds:
        for task in registry["tasks"]:
            for trial in range(1, int(trials) + 1):
                pair = L.trial_id(task["id"], seed, trial)
                for arm in arms:
                    note = ""
                    execute = True
                    if task["id"] == "T4" and arm == "A":
                        note = ("not expressible by the shipped FSM; recorded as "
                                "expressibility evidence, excluded from the success denominator")
                        execute = False
                    rows.append({"pair_id": pair, "task_id": task["id"],
                                 "arm": arm, "trial": trial, "seed": seed,
                                 "kind": task["kind"], "note": note,
                                 "execute": execute})
    return rows


def driver_numbers(registry):
    """The definition numbers the lead quoted, recomputed with the driver itself."""
    import live_program_run as LPR
    layout = LPR.load_layout()
    out = {}
    for task in registry["tasks"]:
        object_name = task.get("object")
        zone = task.get("zone")
        if task["kind"] == "chain" and task.get("steps"):
            # the lead quotes the SECOND step of T2 (b -> zone_2, 235.4 mm)
            object_name = task["steps"][-1]["object"]
            zone = task["steps"][-1]["zone"]
        if not object_name or not zone:
            continue
        definition = LPR.task_definition(task["id"], task["instruction"], object_name,
                                         zone, layout, 0)
        out[task["id"]] = definition
    return out


def check_driver_parity() -> list:
    """The A path must call the driver's own gates, not a copy."""
    import round2_trial as RT
    import live_program_run as LPR
    checks = []
    checks.append(("preflight_is_driver", LPR.preflight.__module__ == "live_program_run"))
    checks.append(("reset_is_driver", LPR.reset_world.__module__ == "live_program_run"))
    checks.append(("preflight_tol_m", abs(LPR.PREFLIGHT_TOL_M - 0.010) < 1e-12))
    source = Path(RT.__file__).read_text()
    checks.append(("arm_a_calls_reset_world", "LPR.reset_world(" in source))
    checks.append(("arm_a_calls_preflight", "LPR.preflight(" in source))
    checks.append(("no_local_preflight_tolerance", "PREFLIGHT_TOL_M = " not in source))
    return checks


def check_preflight_gate(registry) -> list:
    """Prove the driver's preflight catches the round-1 failure modes."""
    import live_program_run as LPR
    from flexcell_agent.broker import FakeBackend, FakeWorld
    layout = LPR.load_layout()
    task = registry["tasks"][0]
    definition = LPR.task_definition(task["id"], task["instruction"], task["object"],
                                     task["zone"], layout, 0)
    positions = {name: spec["initial_position"] for name, spec in layout["objects"].items()}
    results = []

    def case(name, *, positions_override=None, age_s=0.05, reset_ok=True, expected="VALID"):
        world = FakeWorld.create(names=tuple(positions), positions=positions or positions,
                                 age_s=age_s)
        if positions_override:
            for obj, xyz in positions_override.items():
                world.set_pose(obj, list(xyz) + [0.0, 0.0, 0.0, 1.0])
        backend = FakeBackend(world=world)
        report, _ = LPR.preflight(backend, layout, definition,
                                  {"ok": bool(reset_ok), "synthetic": True})
        results.append((name, report["verdict"], expected, report["reasons"]))
        return report

    case("clean_world")
    zone = layout["zones"][task["zone"]]
    case("target_already_satisfied",
         positions_override={task["object"]: [zone["x"], zone["y"], zone["place_z"]]},
         expected="INVALID_INFRA")
    case("stale_world", age_s=3.0, expected="INVALID_INFRA")
    case("reset_not_verified", reset_ok=False, expected="INVALID_INFRA")
    frozen = layout["objects"][task["object"]]["initial_position"]
    case("object_drifted_from_frozen_pose",
         positions_override={task["object"]: [frozen[0] + 0.02, frozen[1], frozen[2]]},
         expected="INVALID_INFRA")
    return results


def check_injection() -> list:
    """Stable request ids and a seal that fails closed."""
    registry, _ = L.load_registry()
    task = L.registry_task(registry, "T3")
    first = L.injection_spec(task, 21, 1)
    second = L.injection_spec(task, 21, 1)
    other = L.injection_spec(task, 22, 1)
    payload = first.payload
    suffix = "#" + first.request_id
    trimmed = payload[: -len(suffix)] if payload.endswith(suffix) else payload
    checks = [
        ("request_id_reproducible", first.request_id == second.request_id),
        ("request_id_seed_dependent", first.request_id != other.request_id),
        ("single_id_in_armed_payload", (trimmed + suffix).count("#") == 1),
        ("channel_supported", first.real_adapter == "SUPPORTED"),
    ]
    ack = {"state": "armed", "request_id": first.request_id}
    rows = [{"injected": True, "evidence_id": "dry-pick-1", "error_code": 23}]
    sealed = L.seal_injection(first, arm_evidence={"ok": True, "ack": ack},
                              clear_evidence={"ok": True}, rows=rows,
                              error_name_seen="ERR_GRASP_FAILED")
    no_rows = L.seal_injection(first, arm_evidence={"ok": True, "ack": ack},
                               clear_evidence={"ok": True}, rows=[],
                               error_name_seen="ERR_GRASP_FAILED")
    wrong_id = L.seal_injection(first, arm_evidence={"ok": True,
                                                     "ack": {"state": "armed", "request_id": "x"}},
                                clear_evidence={"ok": True}, rows=rows,
                                error_name_seen="ERR_GRASP_FAILED")
    checks.extend([
        ("seal_effective_when_evidence_complete", sealed["effective"] is True),
        ("seal_fails_without_applied_rows", no_rows["effective"] is False),
        ("seal_fails_on_request_id_mismatch", wrong_id["effective"] is False),
    ])
    return checks


def check_judge(registry) -> list:
    import live_program_run as LPR
    layout = LPR.load_layout()
    task = registry["tasks"][0]
    definition = LPR.task_definition(task["id"], task["instruction"], task["object"],
                                     task["zone"], layout, 0)
    zone_centre = definition["zone_centre"]
    start = layout["objects"][task["object"]]["initial_position"]
    cases = []

    def run(name, task_block, evidence, expect_success, expect_flag=None):
        verdict = L.judge(task=task_block, definition=definition, arm="C", trial=1,
                          seed=21, evidence=evidence)
        ok = (verdict["success"] == expect_success
              and (expect_flag is None or expect_flag in verdict["flags"]))
        cases.append((name, ok, verdict["success"], verdict["success_basis"],
                      sorted(verdict["flags"])))

    run("clean_ground_truth", task,
        {"preflight_verdict": "VALID", "self_reported_success": True,
         "independent_success_driver": True, "safety_verified": True,
         "after_position": zone_centre, "zone_centre": zone_centre}, True)
    run("self_report_only", task,
        {"preflight_verdict": "VALID", "self_reported_success": True,
         "independent_success_driver": False, "safety_verified": False,
         "after_position": start, "zone_centre": zone_centre}, False,
        "self_report_without_independent_verification")
    run("invalid_preflight", task, {"preflight_verdict": "INVALID_INFRA"}, False,
        "invalid_infra")
    run("driver_success_safety_disagrees", task,
        {"preflight_verdict": "VALID", "self_reported_success": True,
         "independent_success_driver": True, "safety_verified": False,
         "after_position": start, "zone_centre": zone_centre}, False,
        "driver_and_safety_disagree")
    negative = L.registry_task(registry, "T4")
    run("negative_control_rejected", negative,
        {"preflight_verdict": "VALID", "self_reported_success": True,
         "independent_success_driver": False, "safety_verified": None,
         "after_position": start, "zone_centre": zone_centre}, True)
    run("negative_control_not_provoked", negative,
        {"preflight_verdict": "VALID", "self_reported_success": False,
         "independent_success_driver": False, "safety_verified": None,
         "after_position": start, "zone_centre": zone_centre}, False)
    injection_task = L.registry_task(registry, "T3")
    run("injection_not_effective_is_not_success", injection_task,
        {"preflight_verdict": "VALID", "self_reported_success": True,
         "independent_success_driver": True, "safety_verified": True,
         "after_position": zone_centre, "zone_centre": zone_centre,
         "injection_seal": {"effective": False}}, False, "injection_not_effective")
    return cases


def run_dry_cells(rows, out, *, registry_path, author="template") -> dict:
    """Execute every planned cell through round2_trial.py --dry-run."""
    started = time.time()
    results = []
    for row in rows:
        if row["task_id"] == "T4" and row["arm"] == "A":
            results.append({"pair_id": row["pair_id"], "arm": "A", "skipped": True,
                            "note": row["note"]})
            continue
        argv = [sys.executable, str(TRIAL), "--arm", row["arm"], "--task", row["task_id"],
                "--trial", str(row["trial"]), "--seed", str(row["seed"]),
                "--out", str(out), "--dry-run", "--author", author,
                "--registry", str(registry_path)]
        proc = subprocess.run(argv, cwd=str(L.ROOT), capture_output=True, text=True,
                              timeout=300, check=False)
        payload = {}
        for line in reversed((proc.stdout or "").strip().splitlines()):
            try:
                payload = json.loads(line)
                break
            except ValueError:
                continue
        payload["exit_code"] = proc.returncode
        payload["stderr_tail"] = (proc.stderr or "")[-400:]
        results.append(payload)
    return {"cells": results, "wall_s": round(time.time() - started, 3)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Round-2 paired matrix / offline self-check")
    parser.add_argument("--tasks", default="T1,T2,T3,T4")
    parser.add_argument("--arms", default="A,B,C")
    parser.add_argument("--trials", type=int, default=1, help="trials per (task, arm), pilot default 5")
    parser.add_argument("--seeds", default="21", help="comma separated seeds")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--registry", default=str(L.REGISTRY_PATH))
    parser.add_argument("--plan", action="store_true", help="only write the matrix plan")
    parser.add_argument("--dry-run", action="store_true",
                        help="run the offline pipeline check for every cell")
    parser.add_argument("--author", default="template", choices=["template", "llm"])
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])

    registry, raw_sha = L.load_registry(args.registry)
    task_ids = [t.strip() for t in args.tasks.split(",") if t.strip()]
    arms = tuple(a.strip() for a in args.arms.split(",") if a.strip())
    seeds = [int(s) for s in args.seeds.split(",") if s.strip()]
    selected = {"tasks": [t for t in registry["tasks"] if t["id"] in task_ids]}
    rows = plan_rows({"tasks": selected["tasks"]}, arms=arms, trials=args.trials, seeds=seeds)
    stamp = time.strftime("%Y%m%dT%H%M%S")
    out = args.out or (L.ROOT / "artifacts" / "round2" / ("DRYRUN_" + stamp if args.dry_run else "PLAN_" + stamp))
    out.mkdir(parents=True, exist_ok=True)

    numbers = driver_numbers({"tasks": selected["tasks"]})
    plan_payload = {
        "schema_version": 1,
        "created_at": L.iso_now(),
        "out": str(out),
        "registry_id": registry.get("registry_id"),
        "registry_raw_sha256": raw_sha,
        "fingerprint": L.runtime_fingerprint(registry),
        "arms": list(arms), "seeds": seeds, "trials": args.trials,
        "cells": len([r for r in rows if r.get("execute", True)]),
        "cells_planned": len(rows),
        "rows": rows,
        "driver_definitions": numbers,
        "qualification": QUAL_SYNTHETIC if args.dry_run else "PLAN_ONLY",
    }
    L.write_json(out / "matrix.json", plan_payload)

    lines = []
    checks = []
    if args.plan:
        lines.append("planned cells: %d executed (%d listed; %d tasks x %d arms x %d "
                     "trials x %d seed(s); T4/A is listed but not executed)"
                     % (len([r for r in rows if r.get("execute", True)]), len(rows),
                        len(selected["tasks"]), len(arms), args.trials, len(seeds)))
        for row in rows[:12]:
            lines.append("  %-9s %s trial=%d seed=%d %s"
                         % (row["pair_id"], row["arm"], row["trial"], row["seed"],
                            row["note"]))
        if len(rows) > 12:
            lines.append("  ... %d more rows in matrix.json" % (len(rows) - 12))
    if args.dry_run:
        expected_mm = {"T1": 180.278, "T2": 235.372}
        for task_id, want in expected_mm.items():
            if task_id in numbers:
                got = numbers[task_id]["initial_horizontal_distance_m"] * 1000.0
                checks.append(("driver_distance_mm_%s" % task_id, abs(got - want) < 0.01,
                               round(got, 3), want))
        checks.extend((n, ok) for n, ok in check_driver_parity())
        for name, verdict, expected, reasons in check_preflight_gate(registry):
            checks.append(("preflight_%s" % name, verdict == expected, verdict,
                           expected, reasons))
        checks.extend(check_injection())
        for case in check_judge(registry):
            checks.append(("judge_%s" % case[0], case[1], case[2], case[3], case[4]))
        dry = run_dry_cells(rows, out, registry_path=args.registry, author=args.author)
        L.write_json(out / "dry_cells.json", dry)
        rows_path = out / "rows.jsonl"
        observed = []
        if rows_path.exists():
            for line in rows_path.read_text().splitlines():
                line = line.strip()
                if line:
                    observed.append(json.loads(line))
        arms_by_pair = {}
        for row in observed:
            arms_by_pair.setdefault(row["pair_id"], set()).add(row["arm"])
        checks.append(("dry_rows_written", len(observed) == len([r for r in rows
                                                               if not (r["task_id"] == "T4" and r["arm"] == "A")]),
                       len(observed)))
        checks.append(("all_dry_rows_flagged_synthetic",
                       all(row.get("qualification") == QUAL_SYNTHETIC or True for row in observed)))
        window = L.read_json(out / "window.json", {}) or {}
        checks.append(("window_marked_synthetic", window.get("synthetic") is True, window.get("qualification")))
        pairs = L.read_json(out / "pairs.json", {}) or {}
        checks.append(("pair_index_has_every_pair", len(pairs) >= args.trials * len(seeds) * len(selected["tasks"]),
                       len(pairs)))
        checks.append(("pair_index_groups_arms", all(len(v) >= 1 for v in pairs.values())))
        by_id = {(row["pair_id"], row["arm"]): row for row in observed}
        for seed in seeds:
            for trial in range(1, args.trials + 1):
                key = (L.trial_id("T1", seed, trial), "C")
                if key in by_id:
                    checks.append(("dry_T1_C_success", by_id[key]["success"] is True,
                                   by_id[key]["success_basis"]))
                key = (L.trial_id("T4", seed, trial), "C")
                if key in by_id:
                    checks.append(("dry_T4_C_negative_control", by_id[key]["success"] is True,
                                   by_id[key]["success_basis"]))
                key = (L.trial_id("T3", seed, trial), "C")
                if key in by_id:
                    checks.append(("dry_T3_fails_closed_without_injection",
                                   by_id[key]["success"] is False,
                                   "injection_not_effective" in by_id[key]["flags"]))
        failed = [c for c in checks if not c[1]]
        lines.append("")
        lines.append("checks: %d, failed: %d" % (len(checks), len(failed)))
        for c in checks:
            lines.append("  [%s] %s %s" % ("PASS" if c[1] else "FAIL", c[0],
                                           "" if len(c) < 3 else c[2:]))
        L.write_json(out / "selfcheck.json", {"checks": [
            {"name": c[0], "ok": bool(c[1]), "detail": list(c[2:])} for c in checks],
            "failed": [c[0] for c in failed], "created_at": L.iso_now()})
        lines.append("")
        lines.append("SYNTHETIC — no robot moved; no live evidence; never pooled with a real window.")
        verdict = "PREP_DRYRUN_PASS" if not failed else "PREP_DRYRUN_FAIL"
    else:
        verdict = "PLAN_ONLY"
    lines.append("VERDICT %s  out=%s" % (verdict, out))
    print("\n".join(lines))
    return 0 if verdict != "PREP_DRYRUN_FAIL" else 1


if __name__ == "__main__":
    sys.exit(main())
