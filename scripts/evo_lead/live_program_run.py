#!/usr/bin/env python3
"""Run one authored robot program against the live workcell and record one Episode.

Round II additions, all of them about evidence validity:
  * the world is RESET before every run and the reset is verified, not assumed;
  * a PREFLIGHT gate refuses to run a task whose initial state does not match the
    frozen definition, whose target is already satisfied, or whose world sample
    is stale -> the episode is INVALID_INFRA, never a success;
  * the task definition (object, zone, initial distance, tolerance) is hashed and
    stored with the episode;
  * per-call postconditions and their independent verification results are copied
    to the episode top level so the task-level claim is auditable;
  * author provenance (mode, model, calls, tokens, prompt hash, program hash) is
    explicit and a failed LLM author is never silently replaced by a template.
"""

import argparse
import hashlib
import json
import math
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src" / "flexcell"))

from flexcell_evolution.episode import CallRecord, Episode, source_digest  # noqa: E402

LAYOUT_PATH = ROOT / "src" / "flexcell" / "flexcell_safety" / "layout.json"
PREFLIGHT_TOL_M = 0.010


def field(obj, name, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_layout(path=LAYOUT_PATH):
    return json.loads(Path(path).read_text())


def dist_xy(a, b):
    return math.hypot(float(a[0]) - float(b[0]), float(a[1]) - float(b[1]))


def task_definition(task_id, instruction, obj, zone, layout, seed):
    centre = layout["zones"][zone]
    initial = layout["objects"][obj]["initial_position"]
    tolerance = float(layout["verification"]["object_at_zone"]["tolerance_m"])
    definition = {
        "task_id": task_id,
        "instruction": instruction,
        "object": obj,
        "zone": zone,
        "initial_position": list(initial),
        "zone_centre": [float(centre["x"]), float(centre["y"]), float(centre["place_z"])],
        "initial_horizontal_distance_m": round(dist_xy(initial, [centre["x"], centre["y"]]), 6),
        "tolerance_m": tolerance,
        "seed": int(seed),
        "layout_digest": sha256_text(Path(LAYOUT_PATH).read_text()),
    }
    definition["non_trivial"] = definition["initial_horizontal_distance_m"] > tolerance
    definition["definition_sha256"] = sha256_text(json.dumps(definition, sort_keys=True))
    return definition


def reset_world(layout, timeout_s=240):
    """Reset through the repository admin CLI and verify the canonical poses."""
    started = time.time()
    proc = subprocess.run([sys.executable, str(ROOT / "setup" / "flexcell_admin.py"), "reset"],
                          capture_output=True, text=True, timeout=timeout_s)
    payload = {}
    try:
        payload = json.loads(proc.stdout[proc.stdout.find("{"):] or "{}")
    except Exception:
        payload = {"raw": proc.stdout[-400:]}
    report = (payload or {}).get("report") or {}
    checks = {}
    for name, spec in layout.get("objects", {}).items():
        expected = spec.get("initial_position")
        raw = report.get("canonical " + name)
        observed = None
        if isinstance(raw, str) and "[" in raw:
            try:
                parts = raw[raw.find("[") + 1:raw.rfind("]")].split(",")
                observed = [float(v.strip().strip("'\"")) for v in parts]
            except Exception:
                observed = None
        if not expected or observed is None:
            checks[name] = {"ok": False, "reason": "missing canonical pose", "observed": raw}
            continue
        error = math.dist(observed[:3], [float(v) for v in expected[:3]])
        checks[name] = {"ok": error <= PREFLIGHT_TOL_M, "error_m": round(error, 6), "observed": observed}
    scene_ok = bool(report.get("scene_cleared")) and bool(report.get("arm_home"))         and bool(report.get("carry_disengaged")) and bool(report.get("reobserved"))
    return {
        "ok": bool(payload.get("ok")) and scene_ok and all(c["ok"] for c in checks.values()),
        "scene_cleared": report.get("scene_cleared"),
        "arm_home": report.get("arm_home"),
        "carry_disengaged": report.get("carry_disengaged"),
        "reobserved": report.get("reobserved"),
        "returncode": proc.returncode,
        "elapsed_s": round(time.time() - started, 3),
        "objects": checks,
        "stdout_tail": proc.stdout[-600:],
        "stderr_tail": proc.stderr[-400:],
    }


def preflight(backend, layout, definition, reset_report):
    """Independently verify the starting state before any motion is allowed."""
    world = backend.snapshot()
    report = {
        "definition_sha256": definition["definition_sha256"],
        "reset": reset_report,
        "world_available": world is not None,
        "checks": {},
        "verdict": "INVALID_INFRA",
        "reasons": [],
    }
    if world is None:
        report["reasons"].append("no world snapshot")
        return report, None
    obj = world.object(definition["object"])
    centre = definition["zone_centre"]
    observed = list(obj.position) if obj is not None else None
    distance = dist_xy(observed, centre) if observed is not None else None
    size = list(obj.size) if obj is not None else [0.0, 0.0, 0.0]
    zone_body_m = definition["tolerance_m"] + math.hypot(float(size[0]), float(size[1])) / 2.0
    checks = {
        "object_available": bool(obj is not None and obj.available),
        "object_at_frozen_initial_pose": bool(observed is not None and
                                              math.dist(observed, definition["initial_position"]) <= PREFLIGHT_TOL_M),
        "target_not_already_satisfied": bool(distance is not None and distance > definition["tolerance_m"]),
        "object_outside_zone_body": bool(distance is not None and distance >= zone_body_m),
        "non_trivial_margin": bool(distance is not None and distance >= 0.120),
        "world_fresh": bool(world.age_s <= 1.0),
        "reset_verified": bool(reset_report.get("ok")) and not reset_report.get("skipped", False),
        "non_trivial_distance": bool(definition["non_trivial"]),
    }
    report["checks"] = checks
    report["observed"] = {
        "position": observed,
        "distance_to_zone_centre_m": None if distance is None else round(distance, 6),
        "world_age_s": world.age_s,
        "world_revision": world.revision,
    }
    report["zone_body_m"] = round(zone_body_m, 6)
    report["reasons"] = [name for name, ok in checks.items() if not ok]
    report["verdict"] = "VALID" if not report["reasons"] else "INVALID_INFRA"
    return report, world


def to_call_record(seq, call):
    return CallRecord(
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
        postconditions=list(field(call, "postconditions", []) or []),
        verification=[dict(v) for v in (field(call, "verification", []) or [])],
    )


def author_program(author_mode, instruction, world, spec, layout, out_dir=None):
    """Return (source, provenance). A failed LLM author is a hard error."""
    if author_mode == "llm":
        from flexcell_agent.llm_author import LLMProgramAuthor  # noqa: WPS433
        # The machine profile sets FLEXCELL_LLM_MAX_TOKENS=512, which truncates a
        # 60-line program mid-statement (measured: completion 647 tokens for a
        # valid program). Give the generation stage its own, explicit budget.
        author = LLMProgramAuthor(max_tokens=int(spec.get("llm_max_tokens", 2048)))
        result = author.author_result(instruction, world, spec=spec)
        if not result.ok or not result.source:
            error = dict(result.error or {})
            provenance_obj = result.provenance
            provenance_map = {}
            if provenance_obj is not None:
                if hasattr(provenance_obj, "to_dict"):
                    provenance_map = provenance_obj.to_dict()
                elif isinstance(provenance_obj, dict):
                    provenance_map = provenance_obj
            attempts = list(provenance_map.get("attempts") or [])
            if out_dir is not None:
                fail_dir = Path(out_dir)
                fail_dir.mkdir(parents=True, exist_ok=True)
                (fail_dir / "llm_failure.json").write_text(json.dumps({
                    "error": error,
                    "attempts": attempts,
                    "model": provenance_map.get("model"),
                }, ensure_ascii=False, indent=2), encoding="utf-8")
            raise SystemExit("LLM_AUTHOR_FAILED: %s %s attempts=%d"
                             % (error.get("code", "UNKNOWN"),
                                error.get("detail", ""), len(attempts)))
        source = result.source
        provenance = result.to_dict(include_prompt=False)
        provenance.pop("source", None)
        provenance["mode"] = "llm"
        provenance["llm_calls"] = int(provenance.get("calls", 0) or 0)
        provenance["tokens"] = int(provenance.get("total_tokens") or 0)
    else:
        from flexcell_agent.author import author_task  # noqa: WPS433
        source = author_task(instruction, world, spec=spec)
        if isinstance(source, dict):
            provenance = dict(source)
            source = provenance.pop("source")
        else:
            provenance = {"mode": "template", "llm_calls": 0, "tokens": 0}
            source = str(source)
    provenance = dict(provenance)
    provenance.setdefault("mode", author_mode)
    provenance["program_sha256"] = source_digest(source)
    return source, provenance



def reproducibility_check(backend, layout, resets=3):
    """Reset N times and measure how far the frozen initial pose moves."""
    samples = []
    reports = []
    for _ in range(max(1, int(resets))):
        report = reset_world(layout)
        world = backend.snapshot()
        reports.append({"reset_ok": bool(report.get("ok"))})
        if world is None:
            continue
        for name, spec in layout.get("objects", {}).items():
            obj = world.object(name)
            if obj is not None:
                samples.append({"object": name, "position": list(obj.position)})
    spreads = {}
    for name in layout.get("objects", {}):
        rows = [s["position"] for s in samples if s["object"] == name]
        if len(rows) < 2:
            spreads[name] = None
            continue
        spreads[name] = [round(max(r[i] for r in rows) - min(r[i] for r in rows), 6)
                         for i in range(3)]
    ok = bool(spreads) and all(v is not None and max(v) <= 0.001 for v in spreads.values())
    return {"resets": len(reports), "samples": samples, "per_axis_range_m": spreads,
            "ok": ok, "criterion_m": 0.001}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--instruction", required=True)
    parser.add_argument("--object", required=True)
    parser.add_argument("--zone", required=True)
    parser.add_argument("--arm", default="C", choices=["B", "C"])
    parser.add_argument("--author", default="template", choices=["template", "llm"])
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--spec", default="{}")
    parser.add_argument("--layout", default=str(LAYOUT_PATH))
    parser.add_argument("--no-reset", action="store_true")
    parser.add_argument("--repro-check", action="store_true")
    parser.add_argument("--inject-mode", default="none", choices=["none", "once"])
    args = parser.parse_args()

    spec = json.loads(args.spec)
    args.out.mkdir(parents=True, exist_ok=True)
    layout = load_layout(args.layout)
    definition = task_definition(args.task_id, args.instruction, args.object, args.zone, layout, args.seed)

    from flexcell_safety.layer import SafetyLayer
    from flexcell_agent.ros_backend import RosBackend
    from flexcell_agent.broker import Broker
    from flexcell_agent.runtime import RunLimits, run_program
    import rclpy

    (args.out / "task_definition.json").write_text(json.dumps(definition, indent=2, sort_keys=True))

    rclpy.init()
    backend = None
    started = time.time()
    episode = Episode(program_id="%s-%s" % (args.task_id, args.arm), task_id=args.task_id,
                      arm=args.arm, source_sha256="", notes=[])
    try:
        safety = SafetyLayer.from_file(args.layout)
        backend = RosBackend(world_ttl_s=0.0)

        reset_report = {"ok": False, "skipped": True,
                        "reason": "reset skipped by --no-reset"}
        if not args.no_reset:
            reset_report = reset_world(layout)
        if args.repro_check:
            repro = reproducibility_check(backend, layout, resets=3)
            (args.out / "reproducibility.json").write_text(json.dumps(repro, indent=2, sort_keys=True))
            reset_report = reset_world(layout)
        report, world = preflight(backend, layout, definition, reset_report)
        (args.out / "preflight.json").write_text(json.dumps(report, indent=2, sort_keys=True))
        episode.state["preflight"] = report["verdict"]
        if report["verdict"] != "VALID":
            episode.outcome = "INVALID_INFRA"
            episode.failure_stage = "infra"
            episode.failure_code = "INVALID_PREFLIGHT"
            episode.failure_detail = "; ".join(report["reasons"])
            episode.wall_s = time.time() - started
            path = Episode.write(episode, args.out)
            print(json.dumps({"task_id": args.task_id, "arm": args.arm, "outcome": "INVALID_INFRA",
                              "reasons": report["reasons"], "episode_file": str(path)}, indent=2))
            return 2

        broker = Broker(safety=safety, backend=backend, program_id=args.task_id)
        author_spec = dict(spec)
        author_spec.setdefault("object", args.object)
        author_spec.setdefault("zone", args.zone)
        source, provenance = author_program(args.author, args.instruction, world, author_spec, layout, out_dir=args.out)
        episode.source = source
        episode.source_sha256 = source_digest(source)
        episode.author_mode = str(provenance.get("mode", args.author))
        episode.llm_calls = int(provenance.get("llm_calls", 0) or 0)
        episode.tokens = int(provenance.get("tokens", 0) or 0)
        episode.state["author"] = provenance

        limits = RunLimits(wall_s=float(spec.get("wall_s", 120.0)),
                           max_calls=int(spec.get("max_calls", 40)))
        result = run_program(source, broker, limits)

        calls = [to_call_record(i + 1, c) for i, c in enumerate(field(result, "calls", []) or [])]
        episode.calls = calls
        episode.outcome = str(field(result, "outcome", "FAILED"))
        episode.state.update(dict(field(result, "state", {}) or {}))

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
        # Independent success is the FINAL task postcondition, not every attempt:
        # a retry that failed and then succeeded still completed the task. What
        # must hold is that the last motion call verified and that the task-level
        # postcondition was measured true by the safety layer.
        last_motion = motion[-1] if motion else None
        episode.independent_success = bool(
            episode.self_reported_success
            and last_motion is not None
            and last_motion.verified
            and "object_at_zone" in episode.verified_postconditions
            and "object_at_zone" not in episode.unverified_postconditions
        )
        episode.state["retry_used"] = any(not c.verified for c in motion[:-1])
        failure = field(result, "failure", None)
        if failure is not None and not episode.independent_success:
            episode.failure_stage = str(field(failure, "stage", "unknown"))
            episode.failure_code = str(field(failure, "code", ""))
            episode.failure_detail = str(field(failure, "detail", ""))
        if episode.independent_success:
            episode.failure_stage = "none"
            episode.failure_code = ""
            episode.failure_detail = ""
        if not episode.independent_success and episode.failure_stage == "unknown":
            bad = [c for c in calls if not c.ok]
            if bad:
                episode.failure_code = bad[0].error_name or str(bad[0].error_code)
                episode.failure_stage = ("safety" if bad[0].safety_code not in ("", "OK") else "execution")
        episode.evidence_dir = str(args.out)
        episode.wall_s = time.time() - started

        path = Episode.write(episode, args.out)
        summary = {
            "task_id": args.task_id, "arm": args.arm, "author": episode.author_mode,
            "outcome": episode.outcome, "self_reported_success": episode.self_reported_success,
            "independent_success": episode.independent_success,
            "verified_postconditions": episode.verified_postconditions,
            "unverified_postconditions": episode.unverified_postconditions,
            "failure_stage": episode.failure_stage, "failure_code": episode.failure_code,
            "calls": len(episode.calls), "motion_calls": len(motion),
            "rejected_calls": len(episode.rejected_calls),
            "llm_calls": episode.llm_calls, "tokens": episode.tokens,
            "preflight": report["verdict"],
            "initial_horizontal_distance_m": definition["initial_horizontal_distance_m"],
            "wall_s": round(episode.wall_s, 3), "episode_file": str(path),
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
