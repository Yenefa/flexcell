#!/usr/bin/env python3
"""Run one authored robot program against the live workcell and record one Episode.

Wiring (top to bottom, see docs/evolution/ARCHITECTURE.md):
  author -> runtime (sandboxed program) -> broker -> SafetyLayer.admit -> ROS action
        -> SafetyLayer.verify (ground truth) -> Episode

Every field this script writes comes from one of those layers; it computes no
success of its own. If the independent layer did not verify a postcondition, the
episode is FAILED no matter what the program said.

Usage:
  python3 scripts/evo_lead/live_program_run.py --task-id T1 --arm C \
      --instruction "put target_box_a into zone_1" --out artifacts/evo/T1
"""

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src" / "flexcell"))

from flexcell_evolution.episode import CallRecord, Episode, source_digest  # noqa: E402


def field(obj, name, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def to_call_record(seq, call):
    record = CallRecord(
        seq=seq,
        capability=str(field(call, "capability", field(call, "name", ""))),
        params=dict(field(call, "params", {}) or {}),
        accepted=bool(field(call, "accepted", False)),
        executed=bool(field(call, "executed", False)),
        verified=bool(field(call, "verified", False)),
        status=str(field(call, "status", "ERROR")),
        error_code=int(field(call, "error_code", 0) or 0),
        error_name=str(field(call, "error_name", "") or ""),
        detail=str(field(call, "detail", "") or ""),
        elapsed_s=float(field(call, "elapsed_s", 0.0) or 0.0),
        evidence_id=str(field(call, "evidence_id", "") or ""),
        safety_code=str(field(call, "safety_code", "") or ""),
        checks_failed=list(field(call, "checks_failed", []) or []),
        data=dict(field(call, "data", {}) or {}),
    )
    return record


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--instruction", required=True)
    parser.add_argument("--arm", default="C", choices=["B", "C"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--spec", default="{}")
    parser.add_argument("--layout", default=str(ROOT / "src" / "flexcell" / "flexcell_safety" / "layout.json"))
    parser.add_argument("--max-rounds", type=int, default=0, help="0 = no evolution loop")
    parser.add_argument("--evidence", default="")
    args = parser.parse_args()

    spec = json.loads(args.spec)
    args.out.mkdir(parents=True, exist_ok=True)

    import rclpy
    from flexcell_safety.layer import SafetyLayer
    from flexcell_agent.ros_backend import RosBackend
    from flexcell_agent.broker import Broker
    from flexcell_agent.runtime import run_program, RunLimits
    from flexcell_agent.author import author_task

    rclpy.init()
    backend = None
    started = time.time()
    episode = Episode(
        program_id="%s-%s" % (args.task_id, args.arm),
        task_id=args.task_id,
        arm=args.arm,
        source_sha256=source_digest(args.instruction),
    )
    try:
        safety = SafetyLayer.from_file(args.layout)
        backend = RosBackend()
        broker = Broker(safety=safety, backend=backend, program_id=args.task_id)

        world = backend.snapshot() if hasattr(backend, "snapshot") else None
        source = author_task(args.instruction, world, spec=spec)
        episode.source = source
        episode.source_sha256 = source_digest(source)
        episode.author_mode = str(getattr(author_task, "last_mode", "template"))

        limits = RunLimits(wall_s=float(spec.get("wall_s", 120.0)),
                           max_calls=int(spec.get("max_calls", 40)))
        result = run_program(source, broker, limits)

        calls = []
        for index, call in enumerate(field(result, "calls", []) or []):
            calls.append(to_call_record(index + 1, call))
        episode.calls = calls
        episode.outcome = str(field(result, "outcome", "FAILED"))
        episode.state = dict(field(result, "state", {}) or {})

        motion = [c for c in calls if c.capability in ("pick", "place", "move_ee")]
        verified = [c.postcondition if hasattr(c, "postcondition") else None for c in calls]
        episode.verified_postconditions = [
            str(getattr(c, "verified_postcondition", "") or "") for c in calls
            if c.verified and getattr(c, "verified_postcondition", "")]
        episode.unverified_postconditions = [
            str(getattr(c, "unverified_postcondition", "") or "") for c in calls
            if not c.verified and getattr(c, "unverified_postcondition", "")]

        # Independent success is decided by the safety layer, not by the runtime:
        # every motion call must have been admitted, executed AND verified.
        episode.self_reported_success = episode.outcome == "COMPLETED"
        episode.independent_success = bool(
            episode.self_reported_success
            and motion
            and all(c.verified for c in motion)
            and not episode.unverified_postconditions
        )
        failure = field(result, "failure", None)
        if failure is not None and not episode.independent_success:
            episode.failure_stage = str(field(failure, "stage", "unknown"))
            episode.failure_code = str(field(failure, "code", ""))
            episode.failure_detail = str(field(failure, "detail", ""))
        if not episode.independent_success and episode.failure_stage == "unknown":
            bad = [c for c in calls if not c.ok]
            if bad:
                episode.failure_code = bad[0].error_name or str(bad[0].error_code)
                episode.failure_stage = ("safety" if bad[0].safety_code
                                         and bad[0].safety_code != "OK" else "execution")
        episode.evidence_dir = str(args.out)
        episode.wall_s = time.time() - started

        path = Episode.write(episode, args.out)
        summary = {
            "task_id": args.task_id,
            "arm": args.arm,
            "outcome": episode.outcome,
            "self_reported_success": episode.self_reported_success,
            "independent_success": episode.independent_success,
            "failure_stage": episode.failure_stage,
            "failure_code": episode.failure_code,
            "calls": len(episode.calls),
            "motion_calls": len(motion),
            "rejected_calls": len(episode.rejected_calls),
            "wall_s": round(episode.wall_s, 3),
            "episode_file": str(path),
        }
        (args.out / "summary.json").write_text(json.dumps(summary, indent=2))
        print(json.dumps(summary, indent=2))
        return 0 if episode.independent_success else 1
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
