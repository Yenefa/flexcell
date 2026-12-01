#!/usr/bin/env python3
"""Run one task through the evolution loop against the live workcell.

Difference from live_program_run.py: several attempts, each one diagnosed from
the previous attempt evidence, with the repaired spec and the retained skill
written to disk. The independent safety layer still decides every motion and
every postcondition; this script only orchestrates.
"""

import argparse
import json
import math
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src" / "flexcell"))
sys.path.insert(0, str(ROOT / "scripts" / "evo_lead"))

from flexcell_evolution.episode import CallRecord, Episode, source_digest  # noqa: E402
from flexcell_evolution.loop import evolve  # noqa: E402
from flexcell_evolution.retain import SkillStore  # noqa: E402
from live_program_run import (  # noqa: E402
    LAYOUT_PATH, author_program, field, load_layout, preflight, reset_world,
    task_definition, to_call_record)

CLIENT = ROOT / "src" / "flexcell" / "flexcell_skills" / "test" / "w1_client.py"


def inject(payload, request_id="", expect="", timeout_s=12.0):
    cmd = [sys.executable, str(CLIENT), "--action", "inject", "--inject", payload,
           "--expect-inject-state", expect or ("armed" if payload else "cleared"),
           "--inject-request-id", request_id]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s + 20)
    line = [ln for ln in proc.stdout.splitlines() if ln.startswith("INJECT ")]
    snapshot = None
    if line:
        tail = line[-1].split("observed=", 1)[-1].strip()
        try:
            snapshot = json.loads(tail) if tail and tail != "None" else None
        except ValueError:
            snapshot = None
    return {
        "payload": payload,
        "request_id": request_id,
        "expect": expect,
        "ok": proc.returncode == 0 and snapshot is not None,
        "returncode": proc.returncode,
        "snapshot": snapshot,
        "stdout_tail": proc.stdout[-500:],
        "stderr_tail": proc.stderr[-300:],
    }



def read_inject_status(timeout_s=5.0):
    """Read the latched /flexcell/inject_status snapshot without changing it."""
    import rclpy
    from rclpy.node import Node
    from rclpy.qos import (QoSDurabilityPolicy, QoSProfile,
                           QoSReliabilityPolicy)
    from std_msgs.msg import String
    node = Node('r2_inject_status_reader')
    seen = []
    qos = QoSProfile(depth=5)
    qos.reliability = QoSReliabilityPolicy.RELIABLE
    qos.durability = QoSDurabilityPolicy.TRANSIENT_LOCAL
    node.create_subscription(String, '/flexcell/inject_status',
                             lambda msg: seen.append(msg.data), qos)
    end = time.monotonic() + timeout_s
    last = None
    # A TRANSIENT_LOCAL publisher with depth 5 replays its recent history, so the
    # first sample a late joiner sees can be the older 'armed' state. Drain the
    # window and keep the newest sample instead of stopping at the first one.
    while time.monotonic() < end:
        rclpy.spin_once(node, timeout_sec=0.2)
        if seen:
            try:
                last = json.loads(seen[-1])
            except ValueError:
                last = {"raw": seen[-1]}
            if last.get("state") in ("applied", "cleared"):
                break
    node.destroy_node()
    return last

def convert(result, program_id, task_id, arm, source, provenance, out_dir, round_index, preflight_report):
    episode = Episode(program_id=program_id, task_id=task_id, arm=arm,
                      source_sha256=source_digest(source), source=source)
    calls = [to_call_record(i + 1, c) for i, c in enumerate(field(result, "calls", []) or [])]
    episode.calls = calls
    episode.outcome = str(field(result, "outcome", "FAILED"))
    episode.state = dict(field(result, "state", {}) or {})
    episode.state["preflight"] = preflight_report["verdict"]
    episode.state["author"] = provenance
    episode.author_mode = str(provenance.get("mode", "template"))
    episode.llm_calls = int(provenance.get("llm_calls", 0) or 0)
    episode.tokens = int(provenance.get("tokens", 0) or 0)
    verified, unverified = [], []
    for call in calls:
        for item in call.verification:
            name = str(item.get("postcondition", ""))
            if not name:
                continue
            (verified if item.get("verified") else unverified).append(name)
    episode.verified_postconditions = sorted(set(verified))
    episode.unverified_postconditions = sorted(set(unverified) - set(verified))
    motion = [c for c in calls if c.capability in ("pick", "place", "move_ee")]
    episode.self_reported_success = episode.outcome == "COMPLETED"
    last_motion = motion[-1] if motion else None
    episode.independent_success = bool(
        episode.self_reported_success and last_motion is not None
        and last_motion.verified
        and "object_at_zone" in episode.verified_postconditions
        and "object_at_zone" not in episode.unverified_postconditions)
    episode.state["retry_used"] = any(not c.verified for c in motion[:-1])
    failure = field(result, "failure", None)
    if failure is not None and not episode.independent_success:
        episode.failure_stage = str(field(failure, "stage", "unknown"))
        episode.failure_code = str(field(failure, "code", ""))
        episode.failure_detail = str(field(failure, "detail", ""))
    if (not episode.independent_success and
            episode.failure_code in ("", "ERR_PROGRAM_EXCEPTION")):
        # A program-level exception hides the typed skill failure that caused it.
        # The diagnosis stage is the evidence-based classification, so use it.
        from flexcell_evolution.diagnose import diagnose
        diagnosis = diagnose(episode)
        if diagnosis.stage not in ("none", "unknown"):
            episode.failure_stage = diagnosis.stage
            episode.failure_code = diagnosis.cause
    if not episode.independent_success and episode.failure_stage == "unknown":
        bad = [c for c in calls if not c.ok]
        if bad:
            episode.failure_code = bad[0].error_name or str(bad[0].error_code)
            episode.failure_stage = ("safety" if bad[0].safety_code not in ("", "OK") else "execution")
    episode.evidence_dir = str(out_dir)
    Episode.write(episode, Path(out_dir) / ("round-%d" % round_index))
    return episode


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--instruction", required=True)
    parser.add_argument("--object", required=True)
    parser.add_argument("--zone", required=True)
    parser.add_argument("--arm", default="C", choices=["B", "C"])
    parser.add_argument("--author", default="template", choices=["template", "llm"])
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--inject-mode", default="none", choices=["none", "once"])
    parser.add_argument("--spec", default="{}")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--store", type=Path, default=ROOT / "artifacts" / "round2" / "skills.jsonl")
    args = parser.parse_args()

    spec = json.loads(args.spec)
    spec.setdefault("retries", 1)  # the initial program gets a single attempt
    args.out.mkdir(parents=True, exist_ok=True)
    layout = load_layout()
    definition = task_definition(args.task_id, args.instruction, args.object, args.zone, layout, args.seed)
    (args.out / "task_definition.json").write_text(json.dumps(definition, indent=2, sort_keys=True))

    from flexcell_safety.layer import SafetyLayer
    from flexcell_agent.ros_backend import RosBackend
    from flexcell_agent.broker import Broker
    from flexcell_agent.runtime import RunLimits, run_program
    from flexcell_agent import sandbox
    import rclpy

    rclpy.init()
    backend = None
    rounds = []
    try:
        safety = SafetyLayer.from_file(str(LAYOUT_PATH))
        backend = RosBackend(world_ttl_s=0.0)
        reset_report = reset_world(layout)
        report, world = preflight(backend, layout, definition, reset_report)
        (args.out / "preflight.json").write_text(json.dumps(report, indent=2, sort_keys=True))
        if report["verdict"] != "VALID":
            print(json.dumps({"outcome": "INVALID_INFRA", "reasons": report["reasons"]}, indent=2))
            return 2

        injection = {"armed": None, "after": None}
        if args.inject_mode == "once":
            injection["armed"] = inject("round2_recovery:once", request_id="r2-%s" % args.task_id, expect="armed")
            if not injection["armed"]["ok"]:
                (args.out / "injection.json").write_text(json.dumps(injection, indent=2))
                print(json.dumps({"outcome": "INVALID_INFRA", "reason": "injection_not_armed"}, indent=2))
                return 2

        def author_fn(task_text, _world, author_spec):
            author_spec = dict(author_spec)
            author_spec.setdefault("retries", max(1, int(author_spec.get("retry_budget", 1))))
            author_spec.setdefault("object", args.object)
            author_spec.setdefault("zone", args.zone)
            history = author_spec.get("repair_history") or []
            if args.author == "llm" and history and not author_spec.get("extra_instructions"):
                last = history[-1]
                author_spec["extra_instructions"] = (
                    "A previous program attempt failed at stage %r and the "
                    "runtime evidence asked for strategy %r. Generate a program "
                    "that handles that failure explicitly with control flow."
                    % (last.get("stage"), last.get("strategy")))
            source, provenance = author_program(args.author, task_text, _world, author_spec, layout)
            author_fn.last_provenance = provenance
            return source

        def static_gate(source):
            try:
                sandbox.check(source)
                return None
            except sandbox.ProgramRejected as exc:
                return str(exc)

        def run_fn(source, spec, task_id):
            broker = Broker(safety=safety, backend=backend, program_id="%s-r2" % args.task_id)
            limits = RunLimits(wall_s=float(spec.get("wall_s", 120.0)),
                               max_calls=int(spec.get("max_calls", 40)))
            result = run_program(source, broker, limits)
            provenance = dict(getattr(author_fn, "last_provenance", {"mode": args.author}))
            episode = convert(result, "%s-%s-r%d" % (args.task_id, args.arm, len(rounds)),
                              args.task_id, args.arm, source, provenance,
                              args.out, len(rounds), report)
            rounds.append({
                "outcome": episode.outcome, "independent_success": episode.independent_success,
                "failure_stage": episode.failure_stage, "failure_code": episode.failure_code,
                "verified": episode.verified_postconditions,
                "calls": [{"capability": c.capability, "status": c.status, "error": c.error_name,
                           "safety": c.safety_code, "verified": c.verified} for c in episode.calls],
            })
            return episode

        store = SkillStore(args.store)
        record = evolve(task_id=args.task_id, task_text=args.instruction, world=world,
                        spec=spec, run=run_fn, author=author_fn, store=store,
                        static_gate=static_gate, regression=None, arm=args.arm,
                        max_rounds=args.rounds, evidence_dir=args.out)

        if args.inject_mode == "once":
            injection["applied_status"] = read_inject_status()
            injection["after"] = inject("", request_id="r2-clear-%s" % args.task_id, expect="cleared")
        (args.out / "injection.json").write_text(json.dumps(injection, indent=2, sort_keys=True))
        (args.out / "evolution.json").write_text(json.dumps(record.to_dict(), indent=2, sort_keys=True))
        (args.out / "rounds.json").write_text(json.dumps(rounds, indent=2))
        summary = {
            "task_id": args.task_id, "arm": args.arm, "author": args.author,
            "preflight": report["verdict"], "inject": args.inject_mode,
            "rounds_requested": args.rounds, "rounds_used": len(rounds),
            "recovered": record.recovered,
            "retained_skill": record.retained_skill,
            "stop_reason": record.stop_reason,
            "final_spec": record.final_spec,
            "initial_horizontal_distance_m": definition["initial_horizontal_distance_m"],
            "final_independent_success": bool(rounds and rounds[-1]["independent_success"]),
        }
        (args.out / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True))
        print(json.dumps(summary, indent=2))
        return 0 if summary["final_independent_success"] else 1
    finally:
        if backend is not None:
            try:
                backend.close()
            except Exception:
                pass
        try:
            rclpy.shutdown()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
