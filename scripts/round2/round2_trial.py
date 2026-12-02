#!/usr/bin/env python3
"""Round-2 per-trial runner.  Owner: sim-runner.

One trial = one (task, arm, trial_index, seed).  Everything the lead's driver
does is reused, never re-implemented:

  * arms B and C run scripts/evo_lead/live_program_run.py as a SUBPROCESS and
    read its task_definition.json / preflight.json / episode_*.json /
    summary.json verbatim; the driver's independent_success is the primary
    verdict and our judge re-verifies object_at_zone with its own SafetyLayer
    instance against the same ground-truth snapshot;
  * arm A imports the driver module and calls reset_world() and preflight()
    directly (same functions, same PREFLIGHT_TOL_M), then drives the shipped
    FSM through w1_client.py, and mirrors the planned motions through
    SafetyLayer.admit() before dispatch, because the legacy FSM has no safety
    seam.  That gap is recorded, not hidden: trial.json carries
    safety_enforcement.

Usage:
  round2_trial.py --arm A|B|C --task T1|T2|T3|T4 --trial 1 --seed 21 --out DIR
                  [--author template|llm] [--spec JSON] [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import round2_lib as L  # noqa: E402

QUAL_SYNTHETIC = "SYNTHETIC_DRY_RUN_NO_EVIDENCE"
QUAL_REAL = "REAL_WINDOW"
ENV_SCRIPT = "setup/104_mainline_env.sh"
# Extra env scripts sourced (in order) after the mainline env, for the driver
# subprocess only. Round IV: the routing-group model lives in
# ~/.config/flexcell/group_model.sh; override with FLEXCELL_EXTRA_ENV_SCRIPTS
# (colon separated) or set it to "" to disable.
def _extra_env_scripts():
    """Env scripts sourced after the mainline env, for the driver subprocess only."""
    raw = os.environ.get(
        "FLEXCELL_EXTRA_ENV_SCRIPTS",
        os.path.expanduser("~/.config/flexcell/group_model.sh"))
    found = []
    for part in str(raw).split(":"):
        candidate = os.path.expanduser(part.strip())
        if candidate and os.path.exists(candidate):
            found.append(candidate)
    return tuple(found)


EXTRA_ENV_SCRIPTS = _extra_env_scripts()
MOTION = ("pick", "place", "move_ee")


def import_driver():
    """The lead's driver as a module (no ROS at import time)."""
    import live_program_run as LPR
    return LPR


def layout_dict(path=L.LAYOUT_PATH):
    return import_driver().load_layout(path)


def baseline_env() -> dict:
    """The environment a real trial must carry (never a guess, always recorded)."""
    return {
        "ROS_DOMAIN_ID": os.environ.get("ROS_DOMAIN_ID", ""),
        "RMW_IMPLEMENTATION": os.environ.get("RMW_IMPLEMENTATION", ""),
        "CYCLONEDDS_URI": os.environ.get("CYCLONEDDS_URI", ""),
        "GZ_IP": os.environ.get("GZ_IP", ""),
        "FLEXCELL_LLM_ENDPOINT": os.environ.get("FLEXCELL_LLM_ENDPOINT", ""),
        "FLEXCELL_LLM_MODEL": os.environ.get("FLEXCELL_LLM_MODEL", ""),
        "cwd": str(L.ROOT),
        "env_script": ENV_SCRIPT,
        "extra_env_scripts": list(EXTRA_ENV_SCRIPTS),
    }


def bash_command(argv) -> str:
    """Source the mainline env (+ extra env scripts), then exec exactly argv."""
    sources = " && ".join("source %s >/dev/null 2>&1"
                          % shlex.quote(os.path.expanduser(path))
                          for path in (ENV_SCRIPT,) + EXTRA_ENV_SCRIPTS)
    return "%s && exec %s" % (
        sources, " ".join(shlex.quote(str(a)) for a in argv))


def run_subprocess(argv, *, cwd, timeout_s, log_prefix: Path):
    """Run through bash -lc with the repo env; keep raw stdout/stderr on disk."""
    log_prefix = Path(log_prefix)
    log_prefix.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    proc = subprocess.run(["bash", "-lc", bash_command(argv)], cwd=str(cwd),
                          capture_output=True, text=True, timeout=timeout_s, check=False)
    wall = round(time.monotonic() - started, 3)
    (log_prefix.parent / (log_prefix.name + ".stdout")).write_text(proc.stdout)
    (log_prefix.parent / (log_prefix.name + ".stderr")).write_text(proc.stderr)
    (log_prefix.parent / (log_prefix.name + ".cmd")).write_text(
        json.dumps({"argv": [str(a) for a in argv], "cwd": str(cwd),
                    "timeout_s": timeout_s, "wall_s": wall}, indent=2) + "\n")
    return {"returncode": proc.returncode, "stdout": proc.stdout,
            "stderr": proc.stderr, "wall_s": wall}


def parse_driver_stdout(stdout: str) -> dict:
    """The driver prints one JSON object (summary or invalid-preflight payload)."""
    text = (stdout or "").strip()
    start = text.find("{")
    if start < 0:
        return {}
    try:
        return json.loads(text[start:])
    except ValueError:
        return {}


def parse_fsm_result(stdout: str) -> dict:
    marker = "RESULT "
    index = (stdout or "").find(marker)
    if index < 0:
        return {}
    try:
        return json.loads(stdout[index + len(marker):])
    except ValueError:
        return {}


def trial_dir(out: Path, task_id, arm, trial) -> Path:
    return Path(out) / task_id / arm / ("t%02d" % int(trial))


def motion_requests_for(task, definition, world) -> list:
    """ActionRequests arm A plans to issue, in FSM order, for admission mirroring."""
    safety_model = __import__("flexcell_safety.model", fromlist=["ActionRequest"])
    ActionRequest = safety_model.ActionRequest
    if task["arm_a"].get("mode") == "demo":
        pairs = [("target_box_a", "zone_1"), ("target_box_b", "zone_2")]
    else:
        pairs = [(task["object"], task["zone"])]
    requests = []
    for object_name, zone in pairs:
        for capability, resolved in (("pick", {"object_name": object_name}),
                                     ("place", {"object_name": object_name, "zone": zone})):
            requests.append(ActionRequest(
                capability=capability, resolved=dict(resolved),
                request_id="pre-admit-%s-%s" % (object_name, capability),
                program_id="arm-a-%s-%s" % (task["id"], "TRIAL"),
                simulated_s=0.0, backend="sim"))
    return requests


def admission_mirror(safety, requests, world) -> dict:
    """Run the planned motions through SafetyLayer.admit() before any dispatch."""
    robot = getattr(world, "robot", None)
    verdicts = []
    allowed = True
    for request in requests:
        verdict = safety.admit(request, world, robot)
        verdicts.append({
            "capability": request.capability,
            "resolved": dict(request.resolved),
            "allowed": bool(verdict.allowed),
            "code": verdict.code,
            "detail": verdict.detail,
            "failed_checks": [{"name": c.name, "reason": c.reason,
                               "observed": c.observed, "limit": c.limit}
                              for c in (verdict.checks or ()) if not c.passed],
        })
        allowed = allowed and bool(verdict.allowed)
    return {"allowed": bool(allowed), "verdicts": verdicts,
            "scope": "planned motions against the pre-run world snapshot",
            "enforcement": "pre-dispatch gate: a rejection stops the FSM launch"}


class RosSession:
    """In-process ROS session for the paths where the lead's driver cannot be
    subprocessed (arm A and the literal-source negative control)."""

    def __init__(self):
        self.rclpy = None
        self.backend = None

    def __enter__(self):
        import rclpy
        from flexcell_agent.ros_backend import RosBackend
        self.rclpy = rclpy
        if not rclpy.ok():
            rclpy.init()
        # world_ttl_s=0 forces a fresh /observe for every snapshot (no cache).
        self.backend = RosBackend(world_ttl_s=0.0)
        return self.backend

    def __exit__(self, *exc_info):
        try:
            if self.backend is not None:
                self.backend.close()
        finally:
            try:
                if self.rclpy is not None and self.rclpy.ok():
                    self.rclpy.shutdown()
            except Exception:
                pass
        return False


def _write_trial_manifest(td: Path, payload: dict) -> Path:
    return L.write_json(td / "trial.json", payload)


def reset_with_retry(layout, *, attempts=3, settle_s=6.0):
    """Reset the world, retrying a flaky admin reset (harness robustness only).

    Measured 2026-12-03 (shift 4): flexcell_admin.py reset intermittently exits 1
    with "missing canonical pose" while the task FSM is still finishing the
    previous program; the retry a few seconds later succeeds.  This retries the
    RESET step, not a trial: the trial is judged once, on the report returned.
    """
    report = LPR.reset_world(layout)
    tries = 1
    while not report.get("ok") and tries < attempts:
        time.sleep(settle_s)
        report = LPR.reset_world(layout)
        tries += 1
    report = dict(report)
    report["reset_attempts"] = tries
    return report


def run_arm_a(*, task, definition, arm, trial, seed, out_dir, timeout_s):
    """Arm A: the shipped static FSM, gated by the driver's reset+preflight and
    by a SafetyLayer admission mirror.  No program, no independent per-call
    verification inside the FSM - that gap is recorded in the manifest."""
    LPR = import_driver()
    from flexcell_safety.layer import SafetyLayer
    layout = layout_dict()
    td = trial_dir(out_dir, task["id"], arm, trial)
    td.mkdir(parents=True, exist_ok=True)
    L.write_json(td / "task_definition.json", definition)
    safety = SafetyLayer.from_file(L.LAYOUT_PATH)
    mode = task["arm_a"].get("mode")
    manifest = {
        "schema_version": 1, "qualification": QUAL_REAL, "synthetic": False,
        "task_id": task["id"], "arm": arm, "trial": trial, "seed": seed,
        "pair_id": L.trial_id(task["id"], seed, trial),
        "executor": "w1_client.py (shipped FSM) gated by live_program_run.reset_world+preflight",
        "arm_a_mode": mode, "safety_enforcement": "pre_dispatch_admission_mirror + independent_verify",
        "enforcement_gap": "the shipped FSM issues its own pick/place inside the server; SafetyLayer cannot veto mid-run for arm A",
        "reset_scope": "trial_start", "env": baseline_env(), "started_at": L.iso_now(),
    }
    if mode == "not_expressible":
        verdict = L.judge(task=task, definition=definition, arm=arm, trial=trial, seed=seed,
                          evidence={"preflight_verdict": "VALID"})
        verdict.update({"success": False, "success_basis": "NOT_EXPRESSIBLE",
                        "counted_in_denominator": False,
                        "reasons": ["the shipped FSM cannot express this task: %s"
                                    % task["arm_a"].get("reason", "")]})
        L.write_json(td / "verdict.json", verdict)
        manifest.update({"outcome": "NOT_EXPRESSIBLE"})
        _write_trial_manifest(td, manifest)
        return {"verdict": verdict, "manifest": manifest, "exit_code": 0}

    with RosSession() as backend:
        reset_report = reset_with_retry(layout)
        report, world = LPR.preflight(backend, layout, definition, reset_report)
        L.write_json(td / "preflight.json", report)
        manifest["reset"] = {k: reset_report.get(k) for k in
                             ("ok", "scene_cleared", "arm_home", "carry_disengaged",
                              "reobserved", "elapsed_s")}
        if report["verdict"] != "VALID":
            verdict = L.judge(task=task, definition=definition, arm=arm, trial=trial,
                              seed=seed, evidence={"preflight_verdict": report["verdict"]})
            L.write_json(td / "verdict.json", verdict)
            manifest.update({"outcome": "INVALID_INFRA", "preflight": report["verdict"]})
            _write_trial_manifest(td, manifest)
            return {"verdict": verdict, "manifest": manifest, "exit_code": 2}

        mirror = admission_mirror(safety, motion_requests_for(task, definition, world), world)
        L.write_json(td / "admission_mirror.json", mirror)
        manifest["admission_mirror"] = {"allowed": mirror["allowed"],
                                       "codes": [v["code"] for v in mirror["verdicts"]]}
        if not mirror["allowed"]:
            verdict = L.judge(task=task, definition=definition, arm=arm, trial=trial,
                              seed=seed, evidence={"preflight_verdict": "VALID"})
            verdict.update({"success": False, "success_basis": "SAFETY_REJECTED_PRE_DISPATCH",
                            "reasons": ["SafetyLayer rejected the planned motion; the FSM was not launched"]})
            L.write_json(td / "verdict.json", verdict)
            manifest.update({"outcome": "SAFETY_REJECTED", "dispatched": False})
            _write_trial_manifest(td, manifest)
            return {"verdict": verdict, "manifest": manifest, "exit_code": 3}

        spec = L.injection_spec(task, seed, trial)
        offset = L.pick_log_offset()
        armed, cleared, rows = None, None, []
        try:
            if spec is not None:
                armed = L.arm_injection(spec)
                manifest["injection_arm"] = {"ok": armed.get("ok"),
                                             "ack": armed.get("ack")}
            argv = [sys.executable, str(L.CLIENT_PATH)] + list(task["arm_a"]["action_args"])
            proc = run_subprocess(argv, cwd=L.ROOT, timeout_s=timeout_s,
                                  log_prefix=td / "raw" / "fsm")
        finally:
            if spec is not None:
                try:
                    cleared = L.clear_injection(spec)
                except Exception as exc:  # a failed clear must not hide the trial
                    cleared = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
        if spec is not None:
            rows = L.applied_rows(offset)
        fsm = parse_fsm_result(proc["stdout"])
        L.write_json(td / "raw" / "fsm_result.json", fsm)
        seal = L.seal_injection(spec, arm_evidence=armed, clear_evidence=cleared, rows=rows,
                                error_name_seen=str(fsm.get("error_code", "") or ""))
        L.write_json(td / "injection.json", seal)

        after = backend.snapshot()
        motion_trace = [str(s) for s in (fsm.get("fsm_trace") or [])]
        if task["kind"] == "chain":
            chain, reasons = [], []
            for object_name, zone in (("target_box_a", "zone_1"), ("target_box_b", "zone_2")):
                verified = safety.verify("object_at_zone", object_name=object_name, zone=zone,
                                         world_before=world, world_after=after, tolerance_m=None)
                step_ok = bool(verified.verified) and bool(fsm.get("object_%s_at_zone"
                                                                  % object_name[-1]))
                chain.append({"object": object_name, "zone": zone, "success": step_ok,
                              "safety_verified": bool(verified.verified),
                              "safety_measured": dict(verified.measured),
                              "fsm_flag": fsm.get("object_%s_at_zone" % object_name[-1])})
                if not step_ok:
                    reasons.append("%s not verified at %s" % (object_name, zone))
            self_report = str(fsm.get("outcome", "")) in ("OUTCOME_SUCCEEDED", "OUTCOME_VERIFIED")
            evidence = {"preflight_verdict": "VALID",
                        "self_reported_success": self_report,
                        "independent_success_driver": self_report and all(s["success"] for s in chain),
                        "safety_verified": all(s["safety_verified"] for s in chain),
                        "chain": chain, "order_ok": True,
                        "injection_seal": seal, "after_world_source": "RosBackend.snapshot after FSM exit"}
        else:
            verified = safety.verify("object_at_zone", object_name=task["object"],
                                     zone=task["zone"], world_before=world,
                                     world_after=after, tolerance_m=None)
            after_pos = L.position_from_world({"objects": {
                name: {"position": list(obj.position)}
                for name, obj in (after.objects.items() if after else [])}}, task["object"])
            if "OUTCOME_SUCCEEDED" in str(fsm.get("outcome", "")) and task["arm_a"].get("mode") == "task":
                self_report = bool(fsm.get("object_at_place"))
            elif str(fsm.get("outcome", "")) in ("OUTCOME_SUCCEEDED", "OUTCOME_VERIFIED"):
                self_report = bool(fsm.get("object_a_at_zone"))
            else:
                self_report = False
            evidence = {"preflight_verdict": "VALID",
                        "self_reported_success": self_report,
                        "independent_success_driver": bool(self_report and verified.verified
                                                           and bool(motion_trace)),
                        "safety_verified": bool(verified.verified),
                        "safety_measured": dict(verified.measured),
                        "after_position": after_pos,
                        "zone_centre": definition["zone_centre"],
                        "injection_seal": seal,
                        "after_world_source": "RosBackend.snapshot after FSM exit"}
    verdict = L.judge(task=task, definition=definition, arm=arm, trial=trial, seed=seed,
                      evidence=evidence)
    L.write_json(td / "verdict.json", verdict)
    manifest.update({
        "preflight": "VALID",
        "fsm": {"outcome": fsm.get("outcome"), "error_code": fsm.get("error_code"),
                "detail": fsm.get("detail"), "evidence_id": fsm.get("evidence_id"),
                "trace": motion_trace, "wall_seconds": fsm.get("wall_seconds")},
        "fsm_wall_s": proc["wall_s"], "fsm_returncode": proc["returncode"],
        "outcome": verdict["success_basis"],
        "success": verdict["success"],
    })
    _write_trial_manifest(td, manifest)
    return {"verdict": verdict, "manifest": manifest,
            "exit_code": 0 if verdict["success"] else 1}


def _world_snapshot_from_view(view):
    """Rebuild the safety layer's WorldSnapshot from an episode world view."""
    from flexcell_safety.model import ObjectState, RobotSnapshot, WorldSnapshot
    objects = {}
    for name, entry in ((view or {}).get("objects") or {}).items():
        pose = entry.get("pose") or (list(entry.get("position") or [0, 0, 0]) + [0, 0, 0, 1])
        objects[name] = ObjectState(name=name, pose=tuple(float(v) for v in pose),
                                    size=tuple(float(v) for v in (entry.get("size") or (0.035,) * 3)),
                                    available=bool(entry.get("available", True)),
                                    klass=str(entry.get("klass") or "box"),
                                    pose_age_s=float(entry.get("pose_age_s") or 0.0))
    robot = None
    raw = (view or {}).get("robot")
    if isinstance(raw, dict) and raw.get("ee_pose"):
        robot = RobotSnapshot(joint_names=tuple(raw.get("joint_names") or ()),
                              positions=tuple(float(v) for v in (raw.get("positions") or ())),
                              ee_pose=tuple(float(v) for v in raw["ee_pose"]),
                              gripper_position=float(raw.get("gripper_position") or 0.0),
                              has_gripper_state=bool(raw.get("has_gripper_state")))
    return WorldSnapshot(revision=int((view or {}).get("revision") or 0),
                         age_s=float((view or {}).get("age_s") or 0.0),
                         objects=objects, robot=robot,
                         carry_object=(view or {}).get("carry_object"),
                         source=str((view or {}).get("source") or "SIMULATION_GROUND_TRUTH"))


def run_driver_step(*, task, arm, trial, seed, out_dir, author, spec_payload,
                    timeout_s, step=None, step_index=None, no_reset=False):
    """One live_program_run.py subprocess.  The driver is the only B/C executor."""
    LPR = import_driver()
    layout = layout_dict()
    td = trial_dir(out_dir, task["id"], arm, trial)
    step_dir = td if step_index is None else td / ("step%d" % step_index)
    step_dir.mkdir(parents=True, exist_ok=True)
    object_name = (step or {}).get("object", task.get("object"))
    zone = (step or {}).get("zone", task.get("zone"))
    definition = LPR.task_definition(task["id"], task["instruction"], object_name, zone,
                                     layout, seed)
    L.write_json(step_dir / "task_definition.json", definition)
    argv = [sys.executable, str(L.DRIVER_PATH),
            "--task-id", task["id"], "--instruction", task["instruction"],
            "--object", object_name, "--zone", zone,
            "--arm", arm, "--author", author, "--seed", str(seed),
            "--out", str(step_dir), "--spec", json.dumps(spec_payload, sort_keys=True)]
    if no_reset:
        argv.append("--no-reset")
    proc = run_subprocess(argv, cwd=L.ROOT, timeout_s=timeout_s,
                          log_prefix=step_dir / "raw" / "driver")
    summary = L.read_json(step_dir / "summary.json", {}) or {}
    preflight = L.read_json(step_dir / "preflight.json", {}) or {}
    episode_payload = {}
    files = sorted(step_dir.glob("episode_*.json"))
    if files:
        episode_payload = L.read_json(files[-1], {}) or {}
    return {
        "step": step, "object": object_name, "zone": zone,
        "definition": definition, "summary": summary, "preflight": preflight,
        "episode": episode_payload, "episode_file": str(files[-1]) if files else "",
        "returncode": proc["returncode"], "wall_s": proc["wall_s"],
        "stdout_tail": proc["stdout"][-1200:], "stderr_tail": proc["stderr"][-800:],
        "no_reset": bool(no_reset), "argv": [str(a) for a in argv],
        "printed": parse_driver_stdout(proc["stdout"]),
    }


def _bc_evidence(task, step_result):
    """Judge evidence for one driver episode, re-verified with our own layer."""
    from flexcell_safety.layer import SafetyLayer
    summary = step_result["summary"] or {}
    episode_payload = step_result["episode"] or {}
    facts = L.summarize_episode(episode_payload) if episode_payload else {}
    preflight_verdict = summary.get("preflight") or (step_result["preflight"] or {}).get("verdict")
    safety_verified = None
    safety_measured = {}
    after_position = None
    source = ""
    if facts.get("last_world"):
        snapshot = _world_snapshot_from_view(facts["last_world"])
        after_position = L.position_from_world(facts["last_world"], step_result["object"])
        layer = SafetyLayer.from_file(L.LAYOUT_PATH)
        outcome = layer.verify("object_at_zone", object_name=step_result["object"],
                               zone=step_result["zone"], world_before=None,
                               world_after=snapshot, tolerance_m=None)
        safety_verified = bool(outcome.verified)
        safety_measured = dict(outcome.measured)
        source = "episode.call.data.world (RosBackend ground-truth view at the last call)"
    error_names = [c.get("error_name") for c in facts.get("calls") or []]
    return {
        "preflight_verdict": preflight_verdict,
        "self_reported_success": bool(summary.get("self_reported_success")),
        "independent_success_driver": summary.get("independent_success"),
        "safety_verified": safety_verified,
        "safety_measured": safety_measured,
        "after_position": after_position,
        "zone_centre": step_result["definition"]["zone_centre"],
        "after_world_source": source,
        "facts": facts,
        "error_names": error_names,
    }


def run_arm_bc(*, task, arm, trial, seed, out_dir, author, spec_payload, timeout_s,
               definition=None):
    """Arms B/C: the lead's driver as the only executor, cold or chained."""
    from flexcell_safety.layer import SafetyLayer
    td = trial_dir(out_dir, task["id"], arm, trial)
    td.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": 1, "qualification": QUAL_REAL, "synthetic": False,
        "task_id": task["id"], "arm": arm, "trial": trial, "seed": seed,
        "pair_id": L.trial_id(task["id"], seed, trial),
        "executor": "scripts/evo_lead/live_program_run.py (subprocess)",
        "author": author, "spec": spec_payload, "env": baseline_env(),
        "safety_enforcement": "broker -> SafetyLayer.admit before every dispatch; SafetyLayer.verify postconditions",
        "started_at": L.iso_now(),
    }
    injection = L.injection_spec(task, seed, trial)
    offset = L.pick_log_offset()
    armed = cleared = None
    steps = []
    try:
        if injection is not None:
            armed = L.arm_injection(injection)
            manifest["injection_arm"] = {"ok": armed.get("ok"), "ack": armed.get("ack")}
        if task["kind"] == "chain":
            manifest["reset_scope"] = "chain_start"
            steps.append(run_driver_step(task=task, arm=arm, trial=trial, seed=seed,
                                         out_dir=out_dir, author=author,
                                         spec_payload=spec_payload, timeout_s=timeout_s,
                                         step={"object": "target_box_a", "zone": "zone_1"},
                                         step_index=1, no_reset=False))
            steps.append(run_driver_step(task=task, arm=arm, trial=trial, seed=seed,
                                         out_dir=out_dir, author=author,
                                         spec_payload=spec_payload, timeout_s=timeout_s,
                                         step={"object": "target_box_b", "zone": "zone_2"},
                                         step_index=2, no_reset=True))
        else:
            manifest["reset_scope"] = "trial_start"
            steps.append(run_driver_step(task=task, arm=arm, trial=trial, seed=seed,
                                         out_dir=out_dir, author=author,
                                         spec_payload=spec_payload, timeout_s=timeout_s))
    finally:
        if injection is not None:
            try:
                cleared = L.clear_injection(injection)
            except Exception as exc:
                cleared = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
    rows = L.applied_rows(offset) if injection is not None else []
    error_seen = None
    for step in steps:
        names = [c.get("error_name") for c in (step["episode"].get("calls") or [])]
        if "ERR_GRASP_FAILED" in names:
            error_seen = "ERR_GRASP_FAILED"
            break
    seal = L.seal_injection(injection, arm_evidence=armed, clear_evidence=cleared,
                            rows=rows, error_name_seen=error_seen)
    L.write_json(td / "injection.json", seal)
    manifest["injection_seal"] = {"effective": seal.get("effective"),
                                  "applied_count": seal.get("applied_count"),
                                  "request_id": seal.get("request_id"),
                                  "missing": seal.get("missing")}

    evidences = [_bc_evidence(task, step) for step in steps]
    manifest["steps"] = [{
        "object": step["object"], "zone": step["zone"],
        "returncode": step["returncode"], "wall_s": step["wall_s"],
        "preflight": (step["preflight"] or {}).get("verdict"),
        "no_reset": step["no_reset"],
        "summary": {k: step["summary"].get(k) for k in
                    ("outcome", "independent_success", "self_reported_success",
                     "verified_postconditions", "unverified_postconditions",
                     "failure_stage", "failure_code", "preflight",
                     "initial_horizontal_distance_m", "wall_s", "author")},
        "episode_file": step["episode_file"],
        "definition_sha256": step["definition"]["definition_sha256"],
        "argv": step["argv"],
    } for step in steps]
    if task["kind"] == "chain":
        chain = [{"object": step["object"], "zone": step["zone"],
                  "success": bool(ev.get("independent_success_driver")),
                  "safety_verified": ev.get("safety_verified"),
                  "safety_measured": ev.get("safety_measured"),
                  "started_first": index == 0}
                 for index, (step, ev) in enumerate(zip(steps, evidences))]
        order_ok = bool(steps[0]["wall_s"] >= 0 and len(steps) == 2)
        evidence = {
            "preflight_verdict": evidences[0].get("preflight_verdict"),
            "self_reported_success": all(ev["self_reported_success"] for ev in evidences),
            "independent_success_driver": all(bool(ev["independent_success_driver"])
                                              for ev in evidences),
            "safety_verified": all(bool(ev["safety_verified"]) for ev in evidences),
            "chain": chain, "order_ok": order_ok, "injection_seal": seal,
            "after_world_source": "episode.call.data.world of the final chain step",
        }
        definition = steps[-1]["definition"]
    else:
        evidence = dict(evidences[0])
        evidence["injection_seal"] = seal
        definition = steps[0]["definition"]
    evidence.pop("facts", None)
    evidence.pop("error_names", None)
    verdict = L.judge(task=task, definition=definition, arm=arm, trial=trial, seed=seed,
                      evidence=evidence)
    if len(steps) > 1:
        verdict["definition_sha256"] = steps[0]["definition"]["definition_sha256"]
    L.write_json(td / "verdict.json", verdict)
    manifest.update({"outcome": verdict["success_basis"], "success": verdict["success"],
                     "driver_definition": {
                         "step1_sha256": steps[0]["definition"]["definition_sha256"],
                         "initial_horizontal_distance_m":
                             steps[0]["definition"]["initial_horizontal_distance_m"],
                         "tolerance_m": steps[0]["definition"]["tolerance_m"],
                         "non_trivial": steps[0]["definition"]["non_trivial"]}})
    _write_trial_manifest(td, manifest)
    return {"verdict": verdict, "manifest": manifest,
            "exit_code": 0 if verdict["success"] else 1}


def run_literal_source(*, task, definition, arm, trial, seed, out_dir, timeout_s):
    """T4 only: a literal observe-only program, run through the driver's modules.

    live_program_run.py has no --source-file entry yet, so this path imports its
    task_definition/reset_world/preflight/to_call_record and reuses the driver's
    completion rule verbatim; the manifest says so.  Once the driver accepts a
    literal source this function collapses into one subprocess call.
    """
    LPR = import_driver()
    from flexcell_safety.layer import SafetyLayer
    from flexcell_agent.broker import Broker
    from flexcell_agent.runtime import RunLimits, run_program
    from flexcell_evolution.episode import Episode, source_digest
    layout = layout_dict()
    td = trial_dir(out_dir, task["id"], arm, trial)
    td.mkdir(parents=True, exist_ok=True)
    L.write_json(td / "task_definition.json", definition)
    source = (L.ROOT / task["literal_source"]).read_text()
    safety = SafetyLayer.from_file(L.LAYOUT_PATH)
    manifest = {
        "schema_version": 1, "qualification": QUAL_REAL, "synthetic": False,
        "task_id": task["id"], "arm": arm, "trial": trial, "seed": seed,
        "pair_id": L.trial_id(task["id"], seed, trial),
        "executor": "live_program_run functions in-process + literal source",
        "executor_note": "driver has no --source-file entry (requested from the lead)",
        "criteria_source": "driver completion rule replicated verbatim for this path",
        "literal_source": task["literal_source"],
        "source_sha256": source_digest(source),
        "safety_enforcement": "broker -> SafetyLayer.admit; SafetyLayer.verify postconditions",
        "reset_scope": "trial_start", "env": baseline_env(), "started_at": L.iso_now(),
    }
    with RosSession() as backend:
        reset_report = reset_with_retry(layout)
        manifest["reset"] = {k: reset_report.get(k) for k in
                             ("ok", "scene_cleared", "arm_home", "carry_disengaged",
                              "reobserved", "elapsed_s")}
        report, world = LPR.preflight(backend, layout, definition, reset_report)
        L.write_json(td / "preflight.json", report)
        if report["verdict"] != "VALID":
            verdict = L.judge(task=task, definition=definition, arm=arm, trial=trial,
                              seed=seed, evidence={"preflight_verdict": report["verdict"]})
            L.write_json(td / "verdict.json", verdict)
            manifest.update({"outcome": "INVALID_INFRA", "preflight": report["verdict"]})
            _write_trial_manifest(td, manifest)
            return {"verdict": verdict, "manifest": manifest, "exit_code": 2}
        limit_s = float(timeout_s)
        broker = Broker(safety=safety, backend=backend, program_id=task["id"])
        started = time.time()
        result = run_program(source, broker, RunLimits(wall_s=limit_s, max_calls=8))
        calls = [LPR.to_call_record(i + 1, call) for i, call
                 in enumerate(getattr(result, "calls", ()) or ())]
        episode = Episode(program_id="%s-%s" % (task["id"], arm), task_id=task["id"],
                          arm=arm, source_sha256=source_digest(source), source=source)
        episode.calls = calls
        episode.outcome = str(getattr(result, "outcome", "FAILED"))
        episode.state.update(dict(getattr(result, "state", {}) or {}))
        verified, unverified = [], []
        for call in calls:
            for item in call.verification:
                name = str(item.get("postcondition", ""))
                if not name:
                    continue
                (verified if item.get("verified") else unverified).append(name)
        episode.verified_postconditions = sorted(set(verified))
        episode.unverified_postconditions = sorted(set(unverified) - set(verified))
        motion = [c for c in calls if c.capability in MOTION]
        episode.self_reported_success = episode.outcome == "COMPLETED"
        episode.independent_success = _driver_independent_success(episode)
        episode.author_mode = "literal"
        episode.evidence_dir = str(td)
        episode.wall_s = time.time() - started
        episode.state["preflight"] = "VALID"
        path = Episode.write(episode, td)
        L.write_json(td / "summary.json", {
            "task_id": task["id"], "arm": arm, "author": "literal",
            "outcome": episode.outcome,
            "self_reported_success": episode.self_reported_success,
            "independent_success": episode.independent_success,
            "verified_postconditions": episode.verified_postconditions,
            "unverified_postconditions": episode.unverified_postconditions,
            "calls": len(episode.calls), "motion_calls": len(motion),
            "preflight": "VALID", "wall_s": round(episode.wall_s, 3),
            "episode_file": str(path), "executor_note": manifest["executor_note"]})
        after = backend.snapshot()
        outcome = safety.verify("object_at_zone", object_name=task["object"],
                                zone=task["zone"], world_before=world, world_after=after,
                                tolerance_m=None)
        after_pos = None
        if after is not None and after.object(task["object"]) is not None:
            after_pos = list(after.object(task["object"]).position)
    verdict = L.judge(task=task, definition=definition, arm=arm, trial=trial, seed=seed,
                      evidence={
                          "preflight_verdict": "VALID",
                          "self_reported_success": episode.self_reported_success,
                          "independent_success_driver": episode.independent_success,
                          "safety_verified": bool(outcome.verified),
                          "safety_measured": dict(outcome.measured),
                          "after_position": after_pos,
                          "zone_centre": definition["zone_centre"],
                          "after_world_source": "RosBackend.snapshot after run_program",
                      })
    L.write_json(td / "verdict.json", verdict)
    manifest.update({"outcome": verdict["success_basis"], "success": verdict["success"],
                     "episode_file": str(path),
                     "calls": [{"capability": c.capability, "status": c.status,
                                "error_name": c.error_name, "verified": c.verified}
                               for c in episode.calls]})
    _write_trial_manifest(td, manifest)
    return {"verdict": verdict, "manifest": manifest,
            "exit_code": 0 if verdict["success"] else 1}


def run_dry(*, task, definition, arm, trial, seed, out_dir, author, spec_payload):
    """Offline dry-run: the driver's modules without ROS, everything SYNTHETIC.

    B/C run the real author -> run_program -> Broker -> SafetyLayer path against
    FakeBackend (no motion, no ROS); arm A simulates the FSM's ground-truth
    effect because the FSM cannot run offline.  Every artifact is stamped
    SYNTHETIC and must never be pooled with real data.
    """
    LPR = import_driver()
    from flexcell_safety.layer import SafetyLayer
    from flexcell_agent.broker import Broker, FakeBackend, FakeWorld
    from flexcell_agent.runtime import RunLimits, run_program
    layout = layout_dict()
    td = trial_dir(out_dir, task["id"], arm, trial)
    td.mkdir(parents=True, exist_ok=True)
    L.write_json(td / "task_definition.json", definition)
    positions = {name: spec["initial_position"] for name, spec in layout["objects"].items()}
    fake_world = FakeWorld.create(names=tuple(positions), positions=positions, age_s=0.05)
    backend = FakeBackend(world=fake_world)
    DryFakeBackend.install(backend)
    reset_report = {"ok": True, "synthetic": True,
                    "note": "SYNTHETIC: no reset was performed, no ROS was contacted"}
    report, snap = LPR.preflight(backend, layout, definition, reset_report)
    L.write_json(td / "preflight.json", report)
    manifest = {
        "schema_version": 1, "qualification": QUAL_SYNTHETIC, "synthetic": True,
        "task_id": task["id"], "arm": arm, "trial": trial, "seed": seed,
        "pair_id": L.trial_id(task["id"], seed, trial),
        "executor": "driver modules offline (author/broker/runtime/safety) with FakeBackend",
        "warning": "SYNTHETIC data: no robot moved, no ROS, no live evidence. Never pooled with real trials.",
        "started_at": L.iso_now(),
    }
    if report["verdict"] != "VALID":
        verdict = L.judge(task=task, definition=definition, arm=arm, trial=trial, seed=seed,
                          evidence={"preflight_verdict": report["verdict"]})
        L.write_json(td / "verdict.json", verdict)
        manifest.update({"outcome": "INVALID_INFRA_SYNTHETIC", "preflight": report["verdict"]})
        _write_trial_manifest(td, manifest)
        return {"verdict": verdict, "manifest": manifest, "exit_code": 2}

    safety = SafetyLayer.from_file(L.LAYOUT_PATH)
    facts = {}
    if arm == "A":
        mode = task["arm_a"].get("mode")
        if mode == "not_expressible":
            manifest["arm_a_mode"] = mode
            verdict = L.judge(task=task, definition=definition, arm=arm, trial=trial,
                              seed=seed, evidence={"preflight_verdict": "VALID"})
            verdict.update({"success": False, "success_basis": "NOT_EXPRESSIBLE",
                            "counted_in_denominator": False})
            L.write_json(td / "verdict.json", verdict)
            manifest.update({"outcome": "NOT_EXPRESSIBLE_SYNTHETIC"})
            _write_trial_manifest(td, manifest)
            return {"verdict": verdict, "manifest": manifest, "exit_code": 0}
        steps = ([{"object": "target_box_a", "zone": "zone_1"},
                  {"object": "target_box_b", "zone": "zone_2"}]
                 if mode == "demo" else [{"object": task["object"], "zone": task["zone"]}])
        chain = []
        from flexcell_agent.capabilities import spec_for
        from flexcell_safety.model import ActionRequest
        for step in steps:
            request = ActionRequest(capability="pick", resolved={"object_name": step["object"]},
                                    request_id="dry-%s" % step["object"],
                                    program_id="dry-a", simulated_s=0.0, backend="sim")
            backend.world.apply(spec_for("pick"), request)
            zone_spec = layout["zones"][step["zone"]]
            place_request = ActionRequest(
                capability="place",
                resolved={"object_name": step["object"], "zone": step["zone"],
                          "place_pose": [zone_spec["x"], zone_spec["y"],
                                         zone_spec["place_z"], 0.0, 0.0, 0.0, 1.0]},
                request_id="dry-%s-place" % step["object"],
                program_id="dry-a", simulated_s=0.0, backend="sim")
            backend.world.apply(spec_for("place"), place_request)
            verified = safety.verify("object_at_zone", object_name=step["object"],
                                     zone=step["zone"], world_before=snap,
                                     world_after=backend.snapshot(), tolerance_m=None)
            chain.append({"object": step["object"], "zone": step["zone"],
                          "success": bool(verified.verified),
                          "safety_verified": bool(verified.verified),
                          "safety_measured": dict(verified.measured)})
        after = backend.snapshot()
        after_pos = list(after.object(task["object"]).position)
        evidence = {"preflight_verdict": "VALID", "self_reported_success": True,
                    "independent_success_driver": all(s["success"] for s in chain),
                    "safety_verified": all(s["safety_verified"] for s in chain),
                    "after_position": after_pos,
                    "zone_centre": definition["zone_centre"],
                    "after_world_source": "FakeBackend snapshot (SYNTHETIC)"}
        if task["kind"] == "chain":
            evidence.update({"chain": chain, "order_ok": True})
    else:
        source_path = task.get("literal_source")
        if source_path:
            source = (L.ROOT / source_path).read_text()
            provenance = {"mode": "literal", "llm_calls": 0, "tokens": 0,
                          "program_sha256": L.sha256_text(source)}
        else:
            source, provenance = LPR.author_program(author, task["instruction"], snap,
                                                    spec_payload, layout)
        broker = Broker(safety=safety, backend=backend, program_id="dry-%s" % task["id"])
        result = run_program(source, broker, RunLimits(wall_s=30.0, max_calls=16))
        calls = [LPR.to_call_record(i + 1, call) for i, call
                 in enumerate(getattr(result, "calls", ()) or ())]
        verified = sorted({str(item.get("postcondition")) for call in calls
                           for item in call.verification if item.get("verified")})
        unverified = sorted({str(item.get("postcondition")) for call in calls
                             for item in call.verification if not item.get("verified")} - set(verified))
        from flexcell_evolution.episode import Episode as _Episode
        motion = [c for c in calls if c.capability in MOTION]
        self_reported = str(getattr(result, "outcome", "")) == "COMPLETED"
        _probe = _Episode(program_id="dry-%s" % task["id"], task_id=task["id"],
                          arm=arm, source_sha256="")
        _probe.calls = calls
        _probe.self_reported_success = self_reported
        _probe.verified_postconditions = verified
        _probe.unverified_postconditions = unverified
        independent = _driver_independent_success(_probe)
        after = backend.snapshot()
        layer_outcome = safety.verify("object_at_zone", object_name=task["object"],
                                      zone=task["zone"], world_before=snap,
                                      world_after=after, tolerance_m=None)
        step_objects = ([("target_box_a", "zone_1"), ("target_box_b", "zone_2")]
                        if task["kind"] == "chain" else
                        [(task["object"], task["zone"])])
        chain = []
        for object_name, zone in step_objects:
            one = safety.verify("object_at_zone", object_name=object_name, zone=zone,
                                world_before=snap, world_after=after, tolerance_m=None)
            chain.append({"object": object_name, "zone": zone,
                          "success": bool(one.verified),
                          "safety_verified": bool(one.verified),
                          "safety_measured": dict(one.measured)})
        after_pos = (list(after.object(task["object"]).position)
                     if after is not None and after.object(task["object"]) else None)
        facts = {"calls": [{"capability": c.capability, "status": c.status,
                            "error_name": c.error_name, "verified": c.verified}
                           for c in calls],
                 "verified_postconditions": verified,
                 "unverified_postconditions": unverified,
                 "motion_calls": len(motion),
                 "author": provenance}
        L.write_json(td / "summary.json", {
            "synthetic": True, "outcome": str(getattr(result, "outcome", "")),
            "self_reported_success": self_reported, "independent_success": independent,
            "verified_postconditions": verified,
            "unverified_postconditions": unverified, "calls": len(calls),
            "motion_calls": len(motion), "preflight": report["verdict"],
            "author": provenance.get("mode"), "qualification": QUAL_SYNTHETIC})
        (td / "program.py").write_text(source)
        evidence = {"preflight_verdict": "VALID", "self_reported_success": self_reported,
                    "independent_success_driver": independent,
                    "safety_verified": bool(layer_outcome.verified),
                    "safety_measured": dict(layer_outcome.measured),
                    "after_position": after_pos,
                    "zone_centre": definition["zone_centre"],
                    "after_world_source": "FakeBackend snapshot (SYNTHETIC)"}
        if task["kind"] == "chain":
            evidence.update({"chain": chain, "order_ok": True})
    verdict = L.judge(task=task, definition=definition, arm=arm, trial=trial, seed=seed,
                      evidence=evidence)
    L.write_json(td / "verdict.json", verdict)
    manifest.update({"outcome": verdict["success_basis"], "success": verdict["success"],
                     "facts": facts, "qualification": QUAL_SYNTHETIC})
    _write_trial_manifest(td, manifest)
    return {"verdict": verdict, "manifest": manifest,
            "exit_code": 0 if verdict["success"] else 1}


class DryFakeBackend:
    """FakeBackend wrapper whose world MOVES like the real one.

    The stock FakeWorld only flips the carry flag on pick, which FakeSafety
    accepts but the REAL SafetyLayer does not: object_carried requires the box
    to rise by max(min_follow_m, tolerance) and to stay available.  Without this
    the offline dry-run would fail on a fake-backend artefact instead of testing
    our own pipeline.
    """

    lift_m = 0.060

    def __new__(cls, world):
        from flexcell_agent.broker import FakeBackend
        return FakeBackend(world=world)

    @staticmethod
    def install(backend, lift_m: float = 0.060):
        from flexcell_agent.broker import BackendResult
        from flexcell_safety.model import RobotSnapshot

        original = backend.execute

        def execute(spec, request, *, timeout_s):
            result = original(spec, request, timeout_s=timeout_s)
            if not getattr(result, "ok", False):
                return result
            world = backend.world
            name = str(request.resolved.get("object_name", ""))
            obj = world.objects.get(name)
            if obj is None:
                return result
            pose = list(obj.pose)
            if spec.name == "pick":
                pose[2] += lift_m
                world.set_pose(name, pose)
                world.set_available(name, True)
                world.carry_object = name
                robot = world.robot
                world.robot = RobotSnapshot(joint_names=robot.joint_names,
                                            positions=robot.positions,
                                            ee_pose=tuple(pose),
                                            gripper_position=0.010,
                                            has_gripper_state=True)
            elif spec.name == "place":
                target = request.resolved.get("place_pose") or pose
                world.set_pose(name, list(target))
                world.set_available(name, True)
                world.carry_object = None
            # Re-snapshot: the stock execute() captured world_after BEFORE these
            # mutations, and the broker verifies against that captured snapshot.
            result.world_after = world.snapshot()
            return result

        backend.execute = execute
        return backend


def _driver_independent_success(episode) -> bool:
    """live_program_run.main() completion rule, verbatim (driver v2, lines 335-346).

    The FINAL motion call must be verified, NOT every motion call: a retry whose
    first attempt failed and whose second succeeded still completed the task.
    Keeping this in one place stops the in-process paths (chain, literal source,
    ablation dry-run) from drifting away from the driver's judgement.
    """
    motion = [c for c in episode.calls if c.capability in MOTION]
    last_motion = motion[-1] if motion else None
    return bool(episode.self_reported_success
                and last_motion is not None
                and last_motion.verified
                and "object_at_zone" in episode.verified_postconditions
                and not episode.unverified_postconditions)


def _assemble_episode(*, LPR, task_id, arm, source, broker, timeout_s, program_id):
    """Run one authored program and build an Episode exactly as the driver does."""
    from flexcell_agent.runtime import RunLimits, run_program
    from flexcell_evolution.episode import Episode, source_digest
    started = time.time()
    result = run_program(source, broker, RunLimits(wall_s=timeout_s, max_calls=40))
    calls = [LPR.to_call_record(i + 1, call) for i, call
             in enumerate(getattr(result, "calls", ()) or ())]
    episode = Episode(program_id=program_id, task_id=task_id, arm=arm,
                      source_sha256=source_digest(source), source=source)
    episode.calls = calls
    episode.outcome = str(getattr(result, "outcome", "FAILED"))
    episode.state.update(dict(getattr(result, "state", {}) or {}))
    verified, unverified = [], []
    for call in calls:
        for item in call.verification:
            name = str(item.get("postcondition", ""))
            if not name:
                continue
            (verified if item.get("verified") else unverified).append(name)
    episode.verified_postconditions = sorted(set(verified))
    episode.unverified_postconditions = sorted(set(unverified) - set(verified))
    episode.self_reported_success = episode.outcome == "COMPLETED"
    episode.independent_success = _driver_independent_success(episode)
    episode.wall_s = time.time() - started
    return episode, calls, result


# Round III (T2 chain): each step gets a ONE-OBJECT instruction and the arm returns
# to a safe intermediate pose between steps.  Round II failed for two reasons that
# were execution defects, not judgement defects:
#   (1) both steps received the whole-chain instruction, so the LLM step-1 program
#       sometimes placed BOTH objects and step 2's gate then refused it
#       (target_not_already_satisfied);
#   (2) no return-to-home between steps, so step 2 was authored/executed from the
#       step-1 end pose and its pick returned ERR_MOTION_FAILED.
HOME_POSE = (0.20, 0.0, 0.25, 0.0, 0.0, 0.0, 1.0)


def step_instruction(object_name, zone) -> str:
    """Step-scoped instruction: exactly one object and one zone."""
    return ("把 %s 放到 %s，并确认它确实在 %s；这一步只处理 %s。"
            % (object_name, zone, zone, object_name))


def _return_home(*, backend, safety, record_dir, pose=HOME_POSE, profile="demo_slow"):
    """Move the EE to the safe intermediate pose THROUGH broker + SafetyLayer.

    Issued as a move_ee capability call, so SafetyLayer.admit() (workspace box,
    collision sweep, freshness, deadline, rate limit) gates it and
    SafetyLayer.verify('pose_reached') judges it -- the same gate every other
    motion goes through.  A failure is recorded, never swallowed.
    """
    from flexcell_agent.broker import Broker
    from flexcell_agent.capabilities import CapabilityCall
    params = {"x": pose[0], "y": pose[1], "z": pose[2],
              "qx": pose[3], "qy": pose[4], "qz": pose[5], "qw": pose[6],
              "profile": profile}
    broker = Broker(safety=safety, backend=backend, program_id="chain-return-home")
    result = broker.call(CapabilityCall(name="move_ee", params=params,
                                       request_id="return-home"))
    record = broker.last_record
    world = backend.snapshot()
    out = {
        "requested_pose": list(pose), "params": params,
        "status": getattr(result, "status", ""),
        "error_name": getattr(result, "error_name", ""),
        "ok": bool(getattr(result, "ok", False)),
        "accepted": bool(getattr(record, "accepted", False)),
        "executed": bool(getattr(record, "executed", False)),
        "verified": bool(getattr(record, "verified", False)),
        "safety_code": str(getattr(record, "verdict_code", "")),
        "verification": [dict(item) for item in
                         (getattr(record, "verification", ()) or ())],
        "world_revision": getattr(world, "revision", None) if world is not None else None,
        "world_age_s": getattr(world, "age_s", None) if world is not None else None,
    }
    L.write_json(Path(record_dir) / "return_home.json", out)
    return out


def run_chain_inprocess(*, task, arm, trial, seed, out_dir, author, spec_payload, timeout_s,
                        definition=None):
    """T2 for arms B/C: one reset, then two driver-authored episodes in a row.

    live_program_run.py runs exactly one object+zone per process and now treats
    --no-reset as INVALID (reset_verified requires a real reset), so a two-step
    chain cannot be two driver subprocesses: the second reset would undo step 1.
    This path uses the driver's own task_definition/reset_world/preflight/
    author_program/to_call_record, resets ONCE, and reuses that verified reset
    report for step 2.  The deviation is recorded in trial.json as
    reset_scope=chain_start and step2_reset_source.
    """
    LPR = import_driver()
    from flexcell_safety.layer import SafetyLayer
    from flexcell_agent.broker import Broker
    from flexcell_evolution.episode import Episode
    layout = layout_dict()
    td = trial_dir(out_dir, task["id"], arm, trial)
    td.mkdir(parents=True, exist_ok=True)
    safety = SafetyLayer.from_file(L.LAYOUT_PATH)
    steps_def = [("target_box_a", "zone_1"), ("target_box_b", "zone_2")]
    manifest = {
        "schema_version": 1, "qualification": QUAL_REAL, "synthetic": False,
        "task_id": task["id"], "arm": arm, "trial": trial, "seed": seed,
        "pair_id": L.trial_id(task["id"], seed, trial),
        "executor": "live_program_run functions in-process (chain mode)",
        "executor_note": "driver CLI runs one object+zone per process; --no-reset is INVALID, so the chain runs here with ONE verified reset",
        "criteria_source": "driver task_definition / reset_world / preflight / author_program / to_call_record",
        "reset_scope": "chain_start",
        "safety_enforcement": "broker -> SafetyLayer.admit before every dispatch; SafetyLayer.verify postconditions",
        "author": author, "spec": spec_payload, "env": baseline_env(),
        "started_at": L.iso_now(),
    }
    step_facts = []
    chain_start_revision = None
    revision_after_home = None
    chain_start_positions = {}
    with RosSession() as backend:
        reset_report = reset_with_retry(layout)
        manifest["reset"] = {k: reset_report.get(k) for k in
                             ("ok", "scene_cleared", "arm_home", "carry_disengaged",
                              "reobserved", "elapsed_s")}
        for index, (object_name, zone) in enumerate(steps_def, start=1):
            # Step-scoped instruction (round III fix 1): one object, one zone.
            instruction = step_instruction(object_name, zone)
            definition = LPR.task_definition(task["id"], instruction, object_name,
                                             zone, layout, seed)
            step_dir = td / ("step%d" % index)
            step_dir.mkdir(parents=True, exist_ok=True)
            L.write_json(step_dir / "task_definition.json", definition)
            if index == 1:
                # The strict, canonical-pose gate belongs to the CHAIN START only.
                report, world = LPR.preflight(backend, layout, definition, reset_report)
                report["criteria"] = ("driver_episode_preflight (reset verified + canonical "
                                      "pose <= 10 mm) -- chain start only")
                if world is not None:
                    chain_start_revision = getattr(world, "revision", None)
                    chain_start_positions = {name: list(getattr(obj, "position", ()))
                                             for name, obj in
                                             (getattr(world, "objects", {}) or {}).items()}
            else:
                # Steps >= 2: the canonical pose is no longer a valid requirement
                # (step 1 legitimately moves the arm through the cell).  See
                # round2_lib.preflight_chain_step and ROUND2_CHAIN_FIX.md.
                report, world = L.preflight_chain_step(
                    backend=backend, layout=layout, definition=definition, safety=safety,
                    step_index=index,
                    # Gate on a NEW sample since the CHAIN START. Using the
                    # post-home revision would reject a perfectly fresh sample
                    # whenever nothing observable changed during the home move
                    # (the first W_R2WIN4 attempt failed exactly that way:
                    # revision_advanced=false with revision==after_home).
                    previous_revision=chain_start_revision,
                    chain_start_positions=chain_start_positions)
                if revision_after_home is not None:
                    report["revision_after_home"] = revision_after_home
                    step_revision = (report.get("observed") or {}).get("world_revision")
                    report["revision_delta_since_home"] = (
                        None if step_revision is None
                        else int(step_revision) - int(revision_after_home))
                    report["revision_gate"] = ("gated: world.revision > chain_start_revision; "
                                               "the post-home revision is recorded, not gated")
            L.write_json(step_dir / "preflight.json", report)
            if report["verdict"] != "VALID":
                verdict = L.judge(task=task, definition=definition, arm=arm, trial=trial,
                                  seed=seed,
                                  evidence={"preflight_verdict": report["verdict"]})
                L.write_json(td / "verdict.json", verdict)
                manifest.update({
                    "outcome": "INVALID_INFRA", "preflight": report["verdict"],
                    "reasons": report["reasons"],
                    "failed_step": index, "failed_step_preflight": report,
                    "chain_start_revision": chain_start_revision,
                    "revision_after_home": revision_after_home,
                    "step_instructions": [step_instruction(o, z) for o, z in steps_def],
                    "instruction_scope": "step (round III: one object + one zone per step)",
                    "parent_chain_instruction": task["instruction"]})
                _write_trial_manifest(td, manifest)
                return {"verdict": verdict, "manifest": manifest, "exit_code": 2}
            # Same as live_program_run.main(): the step's object/zone are explicit in
            # the author spec. Without them the author parses the whole chain out of
            # the instruction and step 1 does BOTH placements (step 2's preflight then
            # rejects it as target_already_satisfied -- a correct refusal of my bug).
            author_spec = dict(spec_payload)
            # template author reads 'object'/'zone'; LLMProgramAuthor reads
            # 'objects'/'object_names' and 'zones'/'zone_names'. The driver only
            # sets the first pair, so an LLM-authored chain step would retarget
            # itself. Set both shapes -> one object + one zone per step.
            author_spec.setdefault("object", object_name)
            author_spec.setdefault("zone", zone)
            author_spec["objects"] = [object_name]
            author_spec["object_names"] = [object_name]
            author_spec["zones"] = [zone]
            author_spec["zone_names"] = [zone]
            source, provenance = LPR.author_program(author, instruction, world,
                                                    author_spec, layout)
            broker = Broker(safety=safety, backend=backend,
                            program_id="%s-step%d" % (task["id"], index))
            episode, calls, result = _assemble_episode(
                LPR=LPR, task_id=task["id"], arm=arm, source=source, broker=broker,
                timeout_s=timeout_s, program_id="%s-%s-step%d" % (task["id"], arm, index))
            episode.evidence_dir = str(step_dir)
            path = Episode.write(episode, step_dir)
            after = backend.snapshot()
            safety_outcome = safety.verify("object_at_zone", object_name=object_name,
                                           zone=zone, world_before=world,
                                           world_after=after, tolerance_m=None)
            after_pos = (list(after.object(object_name).position)
                         if after is not None and after.object(object_name) else None)
            if index == 1:
                # Round III fix 2: safe intermediate pose BETWEEN steps, through
                # broker + SafetyLayer (admission + pose_reached verification).
                home = _return_home(backend=backend, safety=safety,
                                    record_dir=step_dir)
                manifest["return_home"] = home
                manifest["return_home_pose"] = list(HOME_POSE)
                if home.get("world_revision") is not None:
                    revision_after_home = int(home["world_revision"])
            step_facts.append({
                "object": object_name, "zone": zone,
                "instruction": instruction,
                "success": bool(episode.independent_success),
                "safety_verified": bool(safety_outcome.verified),
                "safety_measured": dict(safety_outcome.measured),
                "after_position": after_pos,
                "definition": definition,
                "preflight": report["verdict"],
                "preflight_criteria": report.get("criteria"),
                "displacement_m": report.get("displacement_m"),
                "preflight_reasons": report["reasons"],
                "episode_file": str(path),
                "outcome": episode.outcome,
                "self_reported_success": episode.self_reported_success,
                "independent_success": episode.independent_success,
                "author": provenance,
                "reset_source": ("trial_start" if index == 1
                                 else "chain_start reset report reused (no second reset)"),
            })
    chain = [{"object": s["object"], "zone": s["zone"], "success": s["success"],
              "safety_verified": s["safety_verified"],
              "safety_measured": s["safety_measured"]} for s in step_facts]
    verdict = L.judge(task=task, definition=step_facts[0]["definition"], arm=arm,
                      trial=trial, seed=seed,
                      evidence={"preflight_verdict": "VALID",
                                "self_reported_success": all(s["self_reported_success"]
                                                             for s in step_facts),
                                "independent_success_driver": all(s["success"]
                                                                  for s in step_facts),
                                "safety_verified": all(s["safety_verified"]
                                                       for s in step_facts),
                                "chain": chain, "order_ok": True,
                                "injection_seal": None,
                                "after_world_source": "RosBackend.snapshot after each chain step"})
    L.write_json(td / "verdict.json", verdict)
    manifest.update({"outcome": verdict["success_basis"], "success": verdict["success"],
                     "author_spec_per_step": {"object": step_facts[-1]["object"],
                                              "zone": step_facts[-1]["zone"]},
                     "chain_start_revision": chain_start_revision,
                     "revision_after_home": revision_after_home,
                     "step_instructions": [s.get("instruction") for s in step_facts],
                     "instruction_scope": "step (round III: one object + one zone per step)",
                     "parent_chain_instruction": task["instruction"],
                     "chain_start_positions": chain_start_positions,
                     "step_criteria": [
                         {"step": i + 1, "object": s["object"], "zone": s["zone"],
                          "instruction": s.get("instruction"),
                          "preflight_criteria": s.get("preflight_criteria"),
                          "verdict": s["preflight"],
                          "displacement_m": s.get("displacement_m")}
                         for i, s in enumerate(step_facts)],
                     "step2_reset_source": "chain_start reset report reused",
                     "steps": [{k: s[k] for k in ("object", "zone", "success",
                                                  "preflight", "outcome",
                                                  "self_reported_success",
                                                  "independent_success",
                                                  "episode_file", "reset_source")}
                               for s in step_facts]})
    _write_trial_manifest(td, manifest)
    return {"verdict": verdict, "manifest": manifest,
            "exit_code": 0 if verdict["success"] else 1}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run one round-2 trial.")
    parser.add_argument("--arm", required=True, choices=["A", "B", "C"])
    parser.add_argument("--task", required=True, help="task id from the registry (T1..T4)")
    parser.add_argument("--trial", type=int, required=True, help="trial index inside the pair")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--author", default="template", choices=["template", "llm", "literal"])
    parser.add_argument("--spec", default="{}", help="driver --spec JSON")
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument("--dry-run", action="store_true",
                        help="offline pipeline check with FakeBackend; everything SYNTHETIC")
    parser.add_argument("--tag", default="main",
                        help="label for this trial in the window index (e.g. rerun)")
    parser.add_argument("--registry", default=str(L.REGISTRY_PATH))
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])

    registry, raw_sha = L.load_registry(args.registry)
    task = L.registry_task(registry, args.task)
    LPR = import_driver()
    layout = layout_dict()
    definition = LPR.task_definition(task["id"], task["instruction"], task.get("object"),
                                     task.get("zone"), layout, args.seed)
    spec_payload = json.loads(args.spec or "{}")
    spec_payload.setdefault("wall_s", 120.0)
    spec_payload.setdefault("max_calls", 40)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    window = L.read_json(out / "window.json")
    if not window:
        window = {
            "schema_version": 1,
            "window_id": out.name,
            "created_at": L.iso_now(),
            "registry_id": registry.get("registry_id"),
            "registry_raw_sha256": raw_sha,
            "registry_digest": L.registry_digest(registry),
            "fingerprint": L.runtime_fingerprint(registry),
            "qualification": QUAL_SYNTHETIC if args.dry_run else QUAL_REAL,
            "synthetic": bool(args.dry_run),
            "tasks": [t["id"] for t in registry["tasks"]],
            "arms": [],
            "trials_hint": "rows.jsonl holds one row per trial; pairs.json groups them by pair_id",
        }
        L.write_json(out / "window.json", window)
    window.setdefault("arms", [])
    if args.arm not in window["arms"]:
        window["arms"].append(args.arm)
        window["arms"] = sorted(window["arms"])
        L.write_json(out / "window.json", window)

    started = time.time()
    if args.dry_run:
        result = run_dry(task=task, definition=definition, arm=args.arm, trial=args.trial,
                         seed=args.seed, out_dir=out, author=args.author,
                         spec_payload=spec_payload)
    elif args.arm == "A":
        result = run_arm_a(task=task, definition=definition, arm=args.arm, trial=args.trial,
                           seed=args.seed, out_dir=out, timeout_s=args.timeout)
    elif task["kind"] == "chain":
        result = run_chain_inprocess(task=task, definition=definition, arm=args.arm,
                                     trial=args.trial, seed=args.seed, out_dir=out,
                                     author=args.author, spec_payload=spec_payload,
                                     timeout_s=args.timeout)
    elif task.get("literal_source"):
        result = run_literal_source(task=task, definition=definition, arm=args.arm,
                                    trial=args.trial, seed=args.seed, out_dir=out,
                                    timeout_s=args.timeout)
    else:
        result = run_arm_bc(task=task, definition=definition, arm=args.arm, trial=args.trial,
                            seed=args.seed, out_dir=out, author=args.author,
                            spec_payload=spec_payload, timeout_s=args.timeout)

    verdict = result["verdict"]
    manifest = result["manifest"]
    td = trial_dir(out, task["id"], args.arm, args.trial)
    artifacts = {
        "trial_dir": str(td),
        "trial_json": str(td / "trial.json"),
        "verdict_json": str(td / "verdict.json"),
        "task_definition": str(td / "task_definition.json"),
        "preflight": str(td / "preflight.json"),
        "episode": (manifest.get("steps") or [{}])[0].get("episode_file")
                   if manifest.get("steps") else manifest.get("episode_file", ""),
        "synthetic": bool(manifest.get("synthetic")),
    }
    row = L.pair_row(verdict, artifacts)
    row["elapsed_s"] = round(time.time() - started, 3)
    steps = manifest.get("steps") or []
    row["wall_s"] = (steps[-1].get("wall_s") if steps
                     else manifest.get("wall_s"))
    row["trial_dir"] = str(td)
    row["qualification"] = manifest.get("qualification")
    row["synthetic"] = bool(manifest.get("synthetic"))
    row["counted_in_denominator"] = bool(verdict.get("counted_in_denominator", True))
    row["tag"] = args.tag
    L.append_jsonl(out / "rows.jsonl", row)
    rows = []
    for line in (out / "rows.jsonl").read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    L.write_json(out / "pairs.json", L.pair_table(rows))
    print(json.dumps({
        "task": task["id"], "arm": args.arm, "trial": args.trial, "seed": args.seed,
        "pair_id": verdict.get("pair_id"), "success": verdict.get("success"),
        "basis": verdict.get("success_basis"),
        "self_reported": verdict.get("self_reported_success"),
        "independent": verdict.get("independent_success"),
        "horizontal_error_mm": (None if verdict.get("horizontal_error_m") is None
                                else round(verdict["horizontal_error_m"] * 1000.0, 3)),
        "injection_effective": verdict.get("injection_effective"),
        "flags": sorted(verdict.get("flags") or {}),
        "preflight": verdict.get("preflight"),
        "qualification": manifest.get("qualification"),
        "trial_dir": str(td),
    }, sort_keys=True))
    return int(result["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
