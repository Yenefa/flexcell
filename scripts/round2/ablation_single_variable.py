#!/usr/bin/env python3
"""Single-variable ablation on T3 (one-shot grasp failure). Owner: sim-runner.

Fixed on purpose: seed=21, task T3 (target_box_a -> zone_1, /flexcell/inject
scenario:once), author=template (the LLM is excluded so generation is not a
variable), the same stack, geometry and judgement (driver preflight +
SafetyLayer.verify + round2_lib.judge).

Varied: the retry budget and whether a repair loop may change it.

  no_retry          retries=1, no evolution            -> gives up after 1 pick
  predefined_retry  retries=2 chosen up front, no evo  -> survives the injected fault
  evolution_repair  retries=1, then flexcell_evolution.loop diagnoses the failure
                    and patches retries to 2           -> same FINAL program as (b)

IMPORTANT: (b) and (c) end with byte-identical programs by design (the template
only reads spec["retries"], and propose() patches retry_budget+retries to 2).
A rate difference between them therefore cannot be a program-quality effect;
if the rates match the machine verdict is EVOLUTION_ADVANTAGE_NOT_DEMONSTRATED.
No cross-task wall-clock comparison is made or reported.

Usage:
  ablation_single_variable.py --plan
  ablation_single_variable.py --dry-run --out artifacts/round2/ABLATION_DRYRUN
  ablation_single_variable.py --out artifacts/round2/ABLATION_W1          # real, needs GO
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import round2_lib as L  # noqa: E402
import round2_trial as RT  # noqa: E402

CONDITIONS = {
    "no_retry": {"retries": 1, "evolution": False,
                 "why": "spec retries=1 from the start; a failed pick ends the trial"},
    "predefined_retry": {"retries": 2, "evolution": False,
                         "why": "spec retries=2 from the start; the extra attempt is chosen before any failure"},
    "evolution_repair": {"retries": 1, "evolution": True,
                         "why": "spec retries=1; the flexcell_evolution.loop diagnoses the failure and patches retries to 2"},
}
BASE_SPEC = {"wall_s": 120.0, "max_calls": 40}


def condition_spec(condition) -> dict:
    spec = dict(BASE_SPEC)
    spec["retries"] = int(CONDITIONS[condition]["retries"])
    return spec


def spec_diff(before, after) -> dict:
    keys = sorted(set(before) | set(after))
    return {k: {"before": before.get(k), "after": after.get(k)}
            for k in keys if before.get(k) != after.get(k)}


class Ablation:
    def __init__(self, *, out, task, seed, trials, dry_run, timeout_s):
        self.out = Path(out)
        self.out.mkdir(parents=True, exist_ok=True)
        self.task = task
        self.seed = int(seed)
        self.trials = int(trials)
        self.dry_run = bool(dry_run)
        self.timeout_s = float(timeout_s)
        self.rows_path = self.out / "ablation_trials.jsonl"
        self.rows = []

    # ---------------------------------------------------------------- helpers
    def _spec_sha(self, spec) -> str:
        return L.sha256_text(json.dumps(spec or {}, sort_keys=True))

    def _write_row(self, row) -> None:
        row["recorded_at"] = L.iso_now()
        self.rows.append(row)
        L.append_jsonl(self.rows_path, row)

    def _injection(self, trial):
        return L.injection_spec(self.task, self.seed, trial)

    # ------------------------------------------------------------ real driver
    def _driver_round(self, spec, *, condition, trial, round_index=0):
        """One driver subprocess with the injection armed around it (real mode)."""
        from flexcell_evolution.episode import Episode
        LPR = RT.import_driver()
        td = self.out / condition / ("t%02d" % trial) / ("round%d" % round_index)
        td.mkdir(parents=True, exist_ok=True)
        definition = LPR.task_definition(self.task["id"], self.task["instruction"],
                                         self.task["object"], self.task["zone"],
                                         RT.layout_dict(), self.seed)
        L.write_json(td / "task_definition.json", definition)
        injection = self._injection(trial)
        offset = L.pick_log_offset()
        armed = cleared = None
        argv = [sys.executable, str(L.DRIVER_PATH),
                "--task-id", self.task["id"], "--instruction", self.task["instruction"],
                "--object", self.task["object"], "--zone", self.task["zone"],
                "--arm", "C", "--author", "template", "--seed", str(self.seed),
                "--out", str(td), "--spec", json.dumps(spec, sort_keys=True)]
        try:
            armed = L.arm_injection(injection)
            proc = RT.run_subprocess(argv, cwd=L.ROOT, timeout_s=self.timeout_s,
                                     log_prefix=td / "raw" / "driver")
        finally:
            try:
                cleared = L.clear_injection(injection)
            except Exception as exc:  # a failed clear must not hide the trial
                cleared = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
        rows = L.applied_rows(offset)
        seal = L.seal_injection(injection, arm_evidence=armed, clear_evidence=cleared,
                                rows=rows, error_name_seen="ERR_GRASP_FAILED" if rows else None)
        L.write_json(td / "injection.json", seal)
        summary = L.read_json(td / "summary.json", {}) or {}
        files = sorted(td.glob("episode_*.json"))
        episode = None
        if files:
            try:
                episode = Episode.from_dict(L.read_json(files[-1], {}) or {})
            except Exception:
                episode = None
        if episode is None:
            episode = Episode(program_id="%s-C-r%d" % (self.task["id"], round_index),
                              task_id=self.task["id"], arm="C", source_sha256="")
            episode.outcome = "FAILED"
            episode.failure_stage = "infra"
            episode.failure_code = "NO_EPISODE"
        return {
            "episode": episode, "summary": summary, "injection": seal,
            "dir": str(td), "program_sha256": str(summary.get("program_sha256")
                                                 or episode.source_sha256 or ""),
            "returncode": int(proc.get("returncode")), "wall_s": proc.get("wall_s"),
        }

    def _evolve(self, *, condition, trial):
        """Let flexcell_evolution.loop repair the spec (real mode)."""
        from flexcell_evolution.loop import evolve
        LPR = RT.import_driver()
        layout = RT.layout_dict()
        start_spec = condition_spec(condition)
        cfg = {"spec": dict(start_spec), "rounds": []}

        def author(task_text, world, spec):
            # The driver authors internally; this callable only satisfies the loop
            # signature and its return value is never executed. Recorded as a shim.
            return ""

        def run(source, spec=None, task_id=None):
            spec = dict(spec or start_spec)
            result = self._driver_round(spec, condition=condition, trial=trial,
                                        round_index=len(cfg["rounds"]))
            cfg["rounds"].append({"spec": spec, "episode": result["summary"],
                                  "injection_effective": result["injection"].get("effective"),
                                  "dir": result["dir"],
                                  "program_sha256": result["program_sha256"]})
            return result["episode"]

        record = evolve(task_id=self.task["id"], task_text=self.task["instruction"],
                        world=None, spec=start_spec, run=run, author=author,
                        arm="C", max_rounds=1, evidence_dir=self.out / condition / ("t%02d" % trial))
        return record, cfg

    # ------------------------------------------------------------- dry-run core
    def _fake_backend(self):
        from flexcell_agent.broker import FakeBackend, FakeWorld
        layout = RT.layout_dict()
        positions = {name: spec["initial_position"]
                     for name, spec in layout["objects"].items()}
        world = FakeWorld.create(names=tuple(positions), positions=positions, age_s=0.05)
        backend = FakeBackend(world=world, script={"pick": ["grasp_fail"]})
        RT.DryFakeBackend.install(backend)
        return backend

    def _fake_round(self, backend, spec, *, round_index=0):
        """Author from spec and run one episode offline against the faulted FakeBackend."""
        from flexcell_safety.layer import SafetyLayer
        from flexcell_agent.broker import Broker
        LPR = RT.import_driver()
        layout = RT.layout_dict()
        world = backend.snapshot()
        author_spec = dict(spec)
        author_spec.setdefault("object", self.task["object"])
        author_spec.setdefault("zone", self.task["zone"])
        source, provenance = LPR.author_program("template", self.task["instruction"],
                                                world, author_spec, layout)
        broker = Broker(safety=SafetyLayer.from_file(L.LAYOUT_PATH), backend=backend,
                        program_id="ablation-%d" % round_index)
        episode, calls, result = RT._assemble_episode(
            LPR=LPR, task_id=self.task["id"], arm="C", source=source, broker=broker,
            timeout_s=30.0, program_id="ablation-r%d" % round_index)
        return episode, author_spec, provenance

    def _dry_trial(self, condition, trial):
        from flexcell_evolution.loop import evolve
        start_spec = condition_spec(condition)
        backend = self._fake_backend()
        rounds = []
        repair = {"attempted": False, "applied": None, "rounds_used": 1,
                  "stop_reason": "", "recovered": False}
        if not CONDITIONS[condition]["evolution"]:
            episode, author_spec, provenance = self._fake_round(backend, start_spec)
            rounds.append({"round": 0, "spec": dict(start_spec),
                           "program_sha256": L.sha256_text(str(episode.source or "")),
                           "outcome": episode.outcome,
                           "independent_success": bool(episode.independent_success)})
            final_spec = dict(start_spec)
            final_episode = episode
        else:
            state = {"rounds": []}

            def run(source, spec=None, task_id=None):
                spec = dict(spec or start_spec)
                episode, author_spec, provenance = self._fake_round(
                    backend, spec, round_index=len(state["rounds"]))
                state["rounds"].append({"round": len(state["rounds"]), "spec": spec,
                                        "program_sha256": L.sha256_text(str(episode.source or "")),
                                        "outcome": episode.outcome,
                                        "independent_success": bool(episode.independent_success)})
                state["last_source"] = str(episode.source or "")
                return episode

            def author(task_text, world, spec):
                return state.get("last_source", "")

            record = evolve(task_id=self.task["id"], task_text=self.task["instruction"],
                            world=None, spec=start_spec, run=run, author=author,
                            arm="C", max_rounds=1)
            rounds = state["rounds"]
            final_spec = dict(record.final_spec or start_spec)
            final_episode = None
            repair.update({
                "attempted": len(rounds) > 1,
                "applied": bool(len(rounds) > 1),
                "rounds_used": len(rounds) or 1,
                "recovered": bool(record.recovered),
                "stop_reason": record.stop_reason or "",
                "proposals": [r.proposal for r in record.rounds if r.proposal],
                "diagnoses": [r.diagnosis for r in record.rounds if r.diagnosis],
            })
            final_episode = None
        success = bool(rounds and rounds[-1]["independent_success"])
        return {
            "condition": condition, "trial": trial, "seed": self.seed,
            "dry_run": True, "qualification": "SYNTHETIC_DRY_RUN_NO_EVIDENCE",
            "spec_initial": dict(start_spec), "spec_final": dict(final_spec),
            "spec_diff": spec_diff(start_spec, final_spec),
            "program_sha256_initial": rounds[0]["program_sha256"] if rounds else "",
            "program_sha256_final": rounds[-1]["program_sha256"] if rounds else "",
            "program_unchanged": (len({r["program_sha256"] for r in rounds}) <= 1),
            "rounds": rounds, "repair": repair,
            "outcome": rounds[-1]["outcome"] if rounds else "NO_ROUND",
            "independent_success": success,
            "injection": {"kind": "pick_failure_once", "dry_run": True,
                          "effective": bool(rounds and rounds[0]["outcome"] != "COMPLETED")},
        }

    # -------------------------------------------------------------- real trial
    def _real_trial(self, condition, trial):
        start_spec = condition_spec(condition)
        if not CONDITIONS[condition]["evolution"]:
            result = self._driver_round(start_spec, condition=condition, trial=trial)
            final_spec = dict(start_spec)
            repair = {"attempted": False, "applied": None, "rounds_used": 1,
                      "recovered": None, "stop_reason": ""}
            rounds = [{"round": 0, "spec": dict(start_spec),
                       "program_sha256": result["program_sha256"],
                       "outcome": result["summary"].get("outcome"),
                       "independent_success": bool(result["summary"].get("independent_success"))}]
            episode = result["episode"]
            seal = result["injection"]
        else:
            record, cfg = self._evolve(condition=condition, trial=trial)
            rounds = []
            for index, item in enumerate(cfg["rounds"]):
                rounds.append({"round": index, "spec": item["spec"],
                               "program_sha256": item["program_sha256"],
                               "outcome": (item["episode"] or {}).get("outcome"),
                               "independent_success": bool((item["episode"] or {}).get(
                                                           "independent_success"))})
            final_spec = dict(record.final_spec or start_spec)
            repair = {"attempted": len(record.rounds) > 1,
                      "applied": bool(len(record.rounds) > 1),
                      "rounds_used": len(record.rounds) or 1,
                      "recovered": bool(record.recovered),
                      "stop_reason": record.stop_reason or "",
                      "proposals": [r.proposal for r in record.rounds if r.proposal],
                      "diagnoses": [r.diagnosis for r in record.rounds if r.diagnosis]}
            seal = {}
            episode = None
        success = bool(rounds and rounds[-1]["independent_success"])
        return {
            "condition": condition, "trial": trial, "seed": self.seed,
            "dry_run": False, "qualification": "REAL_WINDOW",
            "spec_initial": dict(start_spec), "spec_final": dict(final_spec),
            "spec_diff": spec_diff(start_spec, final_spec),
            "program_sha256_initial": rounds[0]["program_sha256"] if rounds else "",
            "program_sha256_final": rounds[-1]["program_sha256"] if rounds else "",
            "program_unchanged": (len({r["program_sha256"] for r in rounds}) <= 1),
            "rounds": rounds, "repair": repair,
            "outcome": rounds[-1]["outcome"] if rounds else "NO_ROUND",
            "independent_success": success,
            "injection": seal,
            "episode_dir": (result["dir"] if not CONDITIONS[condition]["evolution"] else ""),
        }

    def run(self):
        started = time.time()
        for condition in CONDITIONS:
            for trial in range(1, self.trials + 1):
                row = (self._dry_trial(condition, trial) if self.dry_run
                       else self._real_trial(condition, trial))
                row["wall_s"] = None
                self._write_row(row)
                print("%-18s t%d outcome=%-10s indep=%s repair=%s spec_final=%s"
                      % (condition, trial, row["outcome"], row["independent_success"],
                         row["repair"].get("applied"), json.dumps(row["spec_final"], sort_keys=True)))
        verdict = self.summarize(time.time() - started)
        print(json.dumps(verdict, indent=2, sort_keys=True))
        return 0

    def summarize(self, elapsed) -> dict:
        by = {}
        for condition in CONDITIONS:
            rows = [r for r in self.rows if r["condition"] == condition]
            by[condition] = {
                "n": len(rows),
                "success": sum(1 for r in rows if r["independent_success"]),
                "repaired": sum(1 for r in rows if r["repair"].get("applied")),
                "final_specs": sorted({json.dumps(r["spec_final"], sort_keys=True) for r in rows}),
                "final_programs": sorted({r["program_sha256_final"] for r in rows if r["program_sha256_final"]}),
            }
        same_program = False
        if by["predefined_retry"]["final_programs"] and by["evolution_repair"]["final_programs"]:
            same_program = (len(by["predefined_retry"]["final_programs"]) == 1
                            and by["predefined_retry"]["final_programs"] == by["evolution_repair"]["final_programs"])
        b = by["predefined_retry"]["success"]
        c = by["evolution_repair"]["success"]
        if b == c:
            advantage = "EVOLUTION_ADVANTAGE_NOT_DEMONSTRATED"
        elif c > b:
            advantage = "EVOLUTION_ADVANTAGE_OBSERVED"
        else:
            advantage = "EVOLUTION_DISADVANTAGE_OBSERVED"
        result = {
            "schema_version": 1,
            "dry_run": self.dry_run,
            "qualification": ("SYNTHETIC_DRY_RUN_NO_EVIDENCE" if self.dry_run else "REAL_WINDOW"),
            "task": self.task["id"], "seed": self.seed, "trials_per_condition": self.trials,
            "author": "template (LLM excluded by design)",
            "injection": {"kind": "pick_failure_once", "channel": "flexcell_inject_topic"},
            "conditions": by,
            "predefined_and_evolution_final_program_identical": bool(same_program),
            "verdict": advantage,
            "elapsed_s": round(elapsed, 1),
            "note": ("(b) and (c) end with the same program; a matched rate means the loop bought no advantage, "
                     "not that the loop is broken. No cross-task wall-clock comparison is made."),
        }
        L.write_json(self.out / ("ablation_summary_dry.json" if self.dry_run
                                 else "ablation_summary.json"), result)
        return result


def plan(trials: int) -> int:
    registry, raw_sha = L.load_registry()
    task = L.registry_task(registry, "T3")
    print("single-variable ablation plan (author=template, seed=21, T3, once-injection)")
    print("registry=%s sha=%s" % (registry.get("registry_id"), raw_sha[:12]))
    print()
    print("| condition | retries@start | evolution | trials | spec |")
    print("| --- | --- | --- | --- | --- |")
    for condition, entry in CONDITIONS.items():
        print("| %s | %d | %s | %d | %s |"
              % (condition, entry["retries"], entry["evolution"], trials,
                 json.dumps(condition_spec(condition), sort_keys=True)))
    print()
    total = 0
    for condition, entry in CONDITIONS.items():
        per_trial = 34.0 if condition == "no_retry" else (40.0 if condition == "predefined_retry" else 78.0)
        subtotal = per_trial * trials
        total += subtotal
        print("  %-18s %d trials x ~%.0fs = ~%.1f min" % (condition, trials, per_trial, subtotal / 60.0))
    print("  TOTAL ~%.1f min (reset ~21 s per driver run dominates; +-30%%)" % (total / 60.0))
    print()
    print("cells: %d" % (len(CONDITIONS) * trials))
    print("driver command template:")
    print("  python3 scripts/evo_lead/live_program_run.py --task-id T3 \\")
    print("    --instruction \"%s\" --object %s --zone %s \\"
          % (task["instruction"], task["object"], task["zone"]))
    print("    --arm C --author template --seed 21 --out <cell> --spec <spec>")
    print()
    print("injection request ids (sealed by round2_lib, one per trial):")
    for trial in range(1, trials + 1):
        spec_ = L.injection_spec(task, 21, trial)
        print("  trial %d: %s  payload=%s" % (trial, spec_.request_id, spec_.payload))
    print()
    print("real command: python3 scripts/round2/ablation_single_variable.py --out artifacts/round2/ABLATION_W1")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Single-variable T3 ablation (retry budget)")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--seed", type=int, default=21)
    parser.add_argument("--trials", type=int, default=5)
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--dry-run", action="store_true",
                        help="offline: FakeBackend whose first pick fails; nothing moves")
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])
    if args.plan:
        return plan(args.trials)
    if args.out is None:
        parser.error("--out is required unless --plan")
    registry, _ = L.load_registry()
    task = L.registry_task(registry, "T3")
    runner = Ablation(out=args.out, task=task, seed=args.seed, trials=args.trials,
                      dry_run=args.dry_run, timeout_s=args.timeout)
    return runner.run()


if __name__ == "__main__":
    sys.exit(main())
