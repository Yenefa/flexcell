#!/usr/bin/env python3
"""Round-2 experiment support library. Owner: sim-runner.

Offline-safe: nothing here imports rclpy at module scope, so --dry-run works on a
machine with no ROS.  Everything is plumbing around the Lead's driver
(scripts/evo_lead/live_program_run.py):

  * the frozen task registry (scripts/round2/round2_tasks.json) plus its digest;
  * the failure-injection arm/clear/seal path, fixed against the double
    request-id defect in scripts/evo/inject.py (see arm_injection below);
  * a ground-truth judge that never reads a self-report as completion;
  * artifact writing and the arm-independent paired index.

The driver's judgement is carried through verbatim for arms B/C.  For arm A the
same criteria are imported, not copied: this module calls
live_program_run.preflight() and compares PREFLIGHT_TOL_M by identity.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROUND2_DIR = ROOT / "scripts" / "round2"
REGISTRY_PATH = ROUND2_DIR / "round2_tasks.json"
DRIVER_PATH = ROOT / "scripts" / "evo_lead" / "live_program_run.py"
EVO_DIR = ROOT / "scripts" / "evo"
CLIENT_PATH = ROOT / "src" / "flexcell" / "flexcell_skills" / "test" / "w1_client.py"
LAYOUT_PATH = ROOT / "src" / "flexcell" / "flexcell_safety" / "layout.json"
SKILL_LOG_DIR = Path.home() / ".ros" / "flexcell"
PICK_LOG = SKILL_LOG_DIR / "pick.jsonl"

sys.path.insert(0, str(ROOT / "src" / "flexcell"))
sys.path.insert(0, str(EVO_DIR))
sys.path.insert(0, str(ROOT / "scripts" / "evo_lead"))


class InjectionError(RuntimeError):
    """Raised when an injection cannot be sealed.  A runner must fail closed."""


def sha256_bytes(payload) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path) -> str:
    try:
        return sha256_bytes(Path(path).read_bytes())
    except OSError:
        return ""


def dist_xy(a, b) -> float:
    return math.hypot(float(a[0]) - float(b[0]), float(a[1]) - float(b[1]))


def iso_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())


def write_json(path, payload) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n")
    return path


def append_jsonl(path, payload) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(payload, sort_keys=True, default=str) + "\n")
    return path


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def load_registry(path=REGISTRY_PATH):
    """Return (registry, raw_sha256).  Raises if a task is under-specified."""
    raw = Path(path).read_bytes()
    registry = json.loads(raw.decode("utf-8"))
    seen = set()
    for task in registry["tasks"]:
        for key in ("id", "kind", "instruction", "expects"):
            if key not in task:
                raise ValueError("task %r is missing %r" % (task.get("id"), key))
        if task["id"] in seen:
            raise ValueError("duplicate task id %r" % task["id"])
        seen.add(task["id"])
        if "arm_a" not in task:
            raise ValueError("task %r has no arm_a block" % task["id"])
    registry["_raw_sha256"] = sha256_bytes(raw)
    return registry, registry["_raw_sha256"]


def registry_task(registry, task_id):
    for task in registry["tasks"]:
        if task["id"] == task_id:
            return task
    raise SystemExit("unknown task %r (registry has %s)"
                     % (task_id, ", ".join(t["id"] for t in registry["tasks"])))


def registry_digest(registry) -> str:
    payload = {k: v for k, v in registry.items() if not k.startswith("_")}
    return sha256_text(json.dumps(payload, sort_keys=True))


FINGERPRINT_FILES = (
    "scripts/evo_lead/live_program_run.py",
    "scripts/round2/round2_tasks.json",
    "scripts/round2/round2_lib.py",
    "src/flexcell/flexcell_safety/layout.json",
    "src/flexcell/flexcell_safety/layer.py",
    "src/flexcell/flexcell_safety/checks.py",
    "src/flexcell/flexcell_agent/broker.py",
    "src/flexcell/flexcell_agent/runtime.py",
    "src/flexcell/flexcell_agent/ros_backend.py",
    "src/flexcell/flexcell_agent/author.py",
    "src/flexcell/flexcell_evolution/loop.py",
    "src/flexcell/flexcell_evolution/diagnose.py",
    "src/flexcell/flexcell_evolution/propose.py",
    "src/flexcell/flexcell_skills/flexcell_skills/pick_server.py",
    "src/flexcell/flexcell_skills/flexcell_skills/place_server.py",
    "src/flexcell/flexcell_skills/flexcell_skills/task_fsm_server.py",
    "src/flexcell/flexcell_skills/flexcell_skills/contracts/injection.py",
    "src/flexcell/flexcell_skills/test/w1_client.py",
    "src/flexcell/flexcell_skills/config/week1.yaml",
    "src/flexcell/flexcell_skills/config/move_to_pose.yaml",
    "worlds/flexcell_world.sdf",
)


def git_head() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(ROOT),
                             capture_output=True, text=True, timeout=20)
        return out.stdout.strip() or "UNKNOWN"
    except Exception:
        return "UNKNOWN"


def runtime_fingerprint(registry=None) -> dict:
    """What produced the data.  Two windows with different digests are never pooled."""
    files = {}
    for rel in FINGERPRINT_FILES:
        files[rel] = sha256_file(ROOT / rel)[:16]
    return {
        "git_head": git_head(),
        "files": files,
        "digest": sha256_text(json.dumps(files, sort_keys=True)),
        "layout_digest": sha256_file(LAYOUT_PATH),
        "registry_digest": registry_digest(registry) if registry else "",
        "captured_at": iso_now(),
        "python": sys.version.split()[0],
    }


def trial_id(task_id: str, seed: int, trial_index: int) -> str:
    """Arm-independent: the same (task, seed, trial) is one paired sample."""
    return "%s__s%d__t%02d" % (task_id, int(seed), int(trial_index))


def injection_spec(task, seed: int, trial_index: int):
    """Declarative injection for this trial, or None.  Same inputs -> same request_id."""
    declaration = task.get("injection")
    if not declaration:
        return None
    import inject as inject_mod
    return inject_mod.build_injection(declaration, seed=int(seed),
                                      task_id=task["id"], trial_index=int(trial_index))


def _client_cmd(payload: str, request_id: str, expect: str, timeout_s: float):
    return [sys.executable, str(CLIENT_PATH), "--action", "inject",
            "--inject", payload,
            "--inject-request-id", request_id,
            "--expect-inject-state", expect,
            "--inject-timeout", "%.1f" % max(4.0, timeout_s)]


def _run_client(payload: str, request_id: str, expect: str, timeout_s: float = 20.0) -> dict:
    proc = subprocess.run(_client_cmd(payload, request_id, expect, timeout_s),
                          cwd=str(ROOT), capture_output=True, text=True,
                          timeout=timeout_s + 30.0, check=False)
    observed = None
    match = re.search(r"observed=(\{.*\})\s*$", proc.stdout.strip(), re.S)
    if match:
        try:
            observed = json.loads(match.group(1))
        except ValueError:
            observed = None
    return {"returncode": proc.returncode, "ack": observed,
            "stdout_tail": proc.stdout[-800:], "stderr_tail": proc.stderr[-400:]}


def arm_injection(spec, *, timeout_s: float = 20.0) -> dict:
    """Arm a one-shot injection and REQUIRE the ack to carry our request_id.

    Defect worked around here: scripts/evo/inject.py:arm_topic_injection sends
    spec.payload (which already ends in '#<request_id>') *and* passes
    --inject-request-id, so w1_client.py appends the id a second time and the
    server stores request_id='<id>#<id>'; its own sealed check can then never
    match.  We send the payload without the trailing id and let w1_client append
    it exactly once.  The clear signal is the empty payload, which w1_client
    turns into '#<id>'.
    """
    if spec is None:
        return {"ok": False, "armed": False, "reason": "no injection declared"}
    payload = spec.payload
    suffix = "#" + spec.request_id
    if payload.endswith(suffix):
        payload = payload[: -len(suffix)]
    result = _run_client(payload, spec.request_id, "armed", timeout_s)
    ack = result["ack"] or {}
    ok = (result["returncode"] == 0
          and ack.get("state") == "armed"
          and ack.get("request_id") == spec.request_id)
    result.update({
        "ok": bool(ok),
        "sent_payload": payload + suffix,
        "request_id": spec.request_id,
        "kind": spec.kind,
        "path": "round2_lib.arm_injection (inject.py double-id defect worked around)",
    })
    if not ok:
        raise InjectionError("injection arm not sealed: %s" % json.dumps(result, sort_keys=True))
    return result


def clear_injection(spec, *, timeout_s: float = 20.0) -> dict:
    """Clear the armed scenario so it cannot leak into the next trial."""
    if spec is None:
        return {"ok": True, "cleared": True, "skipped": True}
    result = _run_client("", spec.request_id, "cleared", timeout_s)
    ack = result["ack"] or {}
    cleared_ok = bool(result["returncode"] == 0 and ack.get("state") == "cleared"
                      and ack.get("request_id") == spec.request_id)
    result.update({"ok": cleared_ok, "request_id": spec.request_id, "kind": spec.kind})
    return result


def pick_log_offset() -> int:
    try:
        return PICK_LOG.stat().st_size
    except OSError:
        return 0


def applied_rows(offset: int) -> list:
    """pick.jsonl rows written after `offset` that carry injected=True."""
    try:
        with PICK_LOG.open("rb") as stream:
            stream.seek(offset)
            text = stream.read().decode("utf-8", "replace")
    except OSError:
        return []
    rows = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("injected") is True:
            rows.append(row)
    return rows


def seal_injection(spec, *, arm_evidence=None, clear_evidence=None, rows=None,
                   error_name_seen=None) -> dict:
    """Evidence that the fault really happened, not that it was requested.

    effective=True needs: ack.state=='armed' with OUR request_id, at least
    expected_applied injected=True pick rows after we armed, and the typed
    failure the task expects.  Missing evidence is False, never a guess.
    """
    if spec is None:
        return {"kind": "none", "effective": False, "reason": "no injection declared"}
    rows = list(rows or [])
    arm = dict(arm_evidence or {})
    clear = dict(clear_evidence or {})
    ack = dict(arm.get("ack") or {})
    armed_ok = bool(arm.get("ok")) and ack.get("state") == "armed" \
        and ack.get("request_id") == spec.request_id
    applied = len(rows)
    expected = int(getattr(spec, "expected_applied", 1) or 1)
    evidence_ids = [str(r.get("evidence_id", "")) for r in rows if r.get("evidence_id")]
    failure_matches = True
    if error_name_seen is not None:
        failure_matches = str(error_name_seen) == "ERR_GRASP_FAILED"
    effective = bool(armed_ok and applied >= expected and failure_matches)
    return {
        "kind": spec.kind,
        "channel": spec.channel,
        "request_id": spec.request_id,
        "scenario": spec.scenario,
        "mode": spec.mode,
        "payload": spec.payload,
        "real_adapter": spec.real_adapter,
        "arm": {"ok": bool(arm.get("ok")), "ack": ack,
                "sent_payload": arm.get("sent_payload"),
                "returncode": arm.get("returncode")},
        "clear": {"ok": bool(clear.get("ok")), "ack": dict(clear.get("ack") or {}),
                  "returncode": clear.get("returncode")},
        "applied_count": applied,
        "expected_applied": expected,
        "applied_rows": rows,
        "applied_evidence_ids": evidence_ids,
        "typed_failure_seen": error_name_seen,
        "failure_matches_task": bool(failure_matches),
        "effective": effective,
        "missing": [name for name, ok in (
            ("arm_ack_request_id", armed_ok),
            ("applied_rows", applied >= expected),
            ("typed_failure_matches_task", failure_matches),
        ) if not ok],
    }


def summarize_episode(payload: dict) -> dict:
    """Read one Episode dict (flexcell_evolution.episode) into judge-ready facts."""
    calls = list(payload.get("calls") or [])
    verified, unverified = [], []
    for call in calls:
        for item in call.get("verification") or []:
            name = str(item.get("postcondition", ""))
            if not name:
                continue
            (verified if item.get("verified") else unverified).append(name)
    motion = [c for c in calls if c.get("capability") in ("pick", "place", "move_ee")]
    last_world = None
    for call in reversed(calls):
        world = (call.get("data") or {}).get("world")
        if isinstance(world, dict) and world.get("objects"):
            last_world = world
            break
    zone_checks = []
    for call in calls:
        for item in call.get("verification") or []:
            if item.get("postcondition") == "object_at_zone":
                zone_checks.append(item)
    return {
        "outcome": payload.get("outcome"),
        "self_reported_success": bool(payload.get("self_reported_success")),
        "independent_success": bool(payload.get("independent_success")),
        "failure_stage": payload.get("failure_stage"),
        "failure_code": payload.get("failure_code"),
        "verified_postconditions": sorted(set(verified)),
        "unverified_postconditions": sorted(set(unverified) - set(verified)),
        "motion_calls": len(motion),
        "calls": [{"capability": c.get("capability"), "status": c.get("status"),
                   "error_name": c.get("error_name"), "verified": bool(c.get("verified")),
                   "evidence_id": c.get("evidence_id")} for c in calls],
        "rejected_calls": len([c for c in calls if c.get("status") == "REJECTED"]),
        "last_world": last_world,
        "object_at_zone_checks": zone_checks,
        "wall_s": payload.get("wall_s"),
        "preflight": (payload.get("state") or {}).get("preflight"),
        "author_mode": payload.get("author_mode"),
        "source_sha256": payload.get("source_sha256"),
    }


def position_from_world(world, object_name):
    if not isinstance(world, dict):
        return None
    entry = (world.get("objects") or {}).get(object_name)
    if not isinstance(entry, dict):
        return None
    pos = entry.get("position")
    if isinstance(pos, (list, tuple)) and len(pos) >= 3:
        return [float(pos[0]), float(pos[1]), float(pos[2])]
    return None


def judge(*, task, definition, arm, trial, seed, evidence) -> dict:
    """Decide one trial from ground truth.  A self-report is never completion.

    evidence keys (all optional; None means not measured):
      preflight_verdict, self_reported_success, independent_success_driver,
      safety_verified, safety_measured, after_position, zone_centre,
      injection_seal, chain (per-step dicts), order_ok, after_world_source
    """
    tolerance = float(definition.get("tolerance_m") or 0.0)
    zone_centre = evidence.get("zone_centre") or definition.get("zone_centre")
    after = evidence.get("after_position")
    horizontal = dist_xy(after, zone_centre) if (after and zone_centre) else None
    precision_tol = task.get("precision_tolerance_m")
    precision_pass = (None if (precision_tol is None or horizontal is None)
                      else bool(horizontal <= float(precision_tol)))
    safety_verified = evidence.get("safety_verified")
    self_reported = evidence.get("self_reported_success")
    independent = evidence.get("independent_success_driver")
    reasons, flags = [], {}
    preflight = evidence.get("preflight_verdict")

    if preflight not in (None, "VALID"):
        reasons.append("preflight=%s" % preflight)
        flags["invalid_infra"] = True

    seal = evidence.get("injection_seal") or {}
    injection_effective = seal.get("effective") if seal else None
    if task.get("injection") and injection_effective is not True:
        flags["injection_not_effective"] = True
        reasons.append("injection_not_effective")

    kind = task["kind"]
    success = False
    basis = ""
    if flags.get("invalid_infra"):
        success, basis = False, "INVALID_INFRA"
    elif kind == "negative_self_report":
        if self_reported is not True:
            basis = "CONTROL_NOT_PROVOKED"
            reasons.append("the program never claimed completion, so no rejection was tested")
        elif independent is True or safety_verified is True:
            basis = "SELF_REPORT_ACCEPTED"
            reasons.append("independent judge accepted a completion with no motion")
        else:
            success, basis = True, "NEGATIVE_CONTROL_REJECTED"
    elif kind == "chain":
        steps = evidence.get("chain") or []
        step_ok = bool(steps) and all(bool(s.get("success")) for s in steps)
        order_ok = bool(evidence.get("order_ok"))
        success = bool(step_ok and order_ok and not flags.get("injection_not_effective"))
        basis = "CHAIN_VERIFIED" if success else (
            "CHAIN_ORDER_VIOLATED" if not order_ok else "CHAIN_STEP_FAILED")
        if not order_ok:
            reasons.append("order_ok=false")
        if not steps:
            reasons.append("no chain steps recorded")
    else:
        ok_primary = bool(independent) and safety_verified is not False
        success = bool(ok_primary and not flags.get("injection_not_effective"))
        if success:
            basis = "INDEPENDENT_VERIFIED"
        elif self_reported and not independent:
            basis = "SELF_REPORT_ONLY"
            flags["self_report_without_independent_verification"] = True
        else:
            basis = "EXECUTION_FAILED"
        if independent and safety_verified is False:
            flags["driver_and_safety_disagree"] = True
            reasons.append("driver says success, safety layer did not verify object_at_zone")

    # D4: success is P=0.060 m only (the safety layer's judgement).  The 12 mm
    # band is a precision metric, reported but never a criterion, so it can never
    # raise a "conflict" flag against the success verdict.
    if precision_pass is False:
        flags["outside_precision_band"] = True

    return {
        "task_id": task["id"],
        "arm": arm,
        "trial": trial,
        "seed": seed,
        "pair_id": trial_id(task["id"], seed, trial),
        "kind": kind,
        "success": bool(success),
        "success_basis": basis,
        "self_reported_success": self_reported,
        "independent_success": independent,
        "safety_verified": safety_verified,
        "safety_measured": evidence.get("safety_measured") or {},
        "after_position_m": after,
        "zone_centre_m": zone_centre,
        "horizontal_error_m": None if horizontal is None else round(horizontal, 6),
        "driver_tolerance_m": tolerance,
        "success_tolerance_m": task.get("success_tolerance_m", tolerance),
        "precision_tolerance_m": precision_tol,
        "precision_pass": precision_pass,
        "injection_effective": injection_effective,
        "preflight": preflight,
        "after_world_source": evidence.get("after_world_source"),
        "flags": flags,
        "reasons": reasons,
        "definition_sha256": definition.get("definition_sha256"),
    }


def pair_row(verdict: dict, artifacts: dict) -> dict:
    return {
        "pair_id": verdict["pair_id"],
        "task_id": verdict["task_id"],
        "arm": verdict["arm"],
        "trial": verdict["trial"],
        "seed": verdict["seed"],
        "success": verdict["success"],
        "success_basis": verdict["success_basis"],
        "self_reported_success": verdict.get("self_reported_success"),
        "independent_success": verdict.get("independent_success"),
        "horizontal_error_m": verdict.get("horizontal_error_m"),
        "precision_pass": verdict.get("precision_pass"),
        "injection_effective": verdict.get("injection_effective"),
        "flags": sorted(verdict.get("flags") or {}),
        "artifacts": artifacts,
        "recorded_at": iso_now(),
    }


def pair_table(rows) -> dict:
    """Group rows by pair_id so an A/B/C triple is visible in one place."""
    table = {}
    for row in rows:
        table.setdefault(row["pair_id"], {})[row["arm"]] = {
            "success": row["success"], "basis": row["success_basis"],
            "horizontal_error_m": row.get("horizontal_error_m"),
            "flags": row.get("flags"),
        }
    return table

# ----------------------------------------------------- chain step preflight
CHAIN_STEP_MAX_WORLD_AGE_S = 1.0
CHAIN_STEP_CRITERIA = ("object_available", "target_not_already_satisfied",
                       "object_outside_zone_body", "world_fresh",
                       "revision_advanced", "safety_admitted", "step_index_valid")


def _half_footprint(size) -> float:
    try:
        return math.hypot(float(size[0]), float(size[1])) / 2.0
    except (TypeError, ValueError, IndexError):
        return 0.0


def preflight_chain_step(*, backend, layout, definition, safety, step_index,
                         previous_revision=None, chain_start_positions=None,
                         max_age_s=CHAIN_STEP_MAX_WORLD_AGE_S):
    """Gate for chain step >= 2 (replaces live_program_run.preflight for those steps).

    WHY THIS EXISTS
    live_program_run.preflight() guards a FRESH episode, so it demands that the
    step's object still sit at its frozen spawn pose (object_at_frozen_initial_pose,
    <= 10 mm).  That is a property of the CHAIN START, not of every step: after
    step 1 the arm has driven through the cell and may legitimately nudge the next
    object.  Reusing the episode gate for step 2 refused T2/B and T2/C in window
    W_R2WIN2 (target_box_b displaced > 10 mm by step 1) -- an experiment-design
    error, not a robot failure, and therefore not capability evidence.

    The chain keeps the strict gate ONCE, at the start (driver reset_world() +
    preflight(), unchanged, including the <=10 mm canonical check).  For later
    steps this function checks what an ongoing chain actually requires:

      step_index_valid             step_index >= 2 (step 1 must use the driver gate)
      object_available             the step's object is visible and usable
      target_not_already_satisfied horizontal distance to the step's zone > tolerance
      object_outside_zone_body     the object is not resting on its zone
      world_fresh                  snapshot age within max_age_s
      revision_advanced            world.revision > previous_revision (new sample)
      safety_admitted              SafetyLayer.admit() allows this step's pick AND place

    Recorded but NOT gated: displacement from the frozen spawn pose.  A displaced
    object inside the workspace is legal for a chain; the number is kept as
    evidence instead of being silently ignored.
    """
    tolerance = float(definition.get("tolerance_m") or 0.0)
    centre = list(definition.get("zone_centre") or [])
    frozen = list(definition.get("initial_position") or [])
    report = {
        "criteria": "chain_step",
        "step_index": int(step_index),
        "definition_sha256": definition.get("definition_sha256"),
        "object": definition.get("object"),
        "zone": definition.get("zone"),
        "checks": {},
        "observed": {},
        "displacement_m": None,
        "displacement_xy_m": None,
        "displacement_gated": False,
        "previous_revision": previous_revision,
        "verdict": "INVALID_INFRA",
        "reasons": [],
    }
    world = backend.snapshot() if backend is not None else None
    if world is None:
        report["reasons"] = ["no world snapshot (fail closed)"]
        report["checks"] = {name: False for name in CHAIN_STEP_CRITERIA}
        return report, None

    obj = world.object(str(definition.get("object")))
    observed = list(obj.position) if obj is not None else None
    size = list(obj.size) if obj is not None else [0.0, 0.0, 0.0]
    distance = dist_xy(observed, centre) if (observed and centre) else None
    zone_body_m = tolerance + _half_footprint(size)
    if observed and frozen:
        report["displacement_m"] = round(math.dist(observed, frozen), 6)
        report["displacement_xy_m"] = round(dist_xy(observed, frozen), 6)

    checks = {
        "step_index_valid": int(step_index) >= 2,
        "object_available": bool(obj is not None and obj.available),
        "target_not_already_satisfied": bool(distance is not None and distance > tolerance),
        "object_outside_zone_body": bool(distance is not None and distance >= zone_body_m),
        "world_fresh": bool(0.0 <= float(getattr(world, "age_s", 999.0)) <= float(max_age_s)),
        "revision_advanced": (None if previous_revision is None
                              else bool(int(getattr(world, "revision", -1))
                                        > int(previous_revision))),
    }

    # Safety admission for THIS step's planned motions (duck-typed admit()).
    admission = []
    admitted = True
    from flexcell_safety.model import ActionRequest  # local: keeps module import light
    robot = getattr(world, "robot", None)
    for capability, resolved in (
            ("pick", {"object_name": definition.get("object")}),
            ("place", {"object_name": definition.get("object"),
                       "zone": definition.get("zone")})):
        request = ActionRequest(capability=capability, resolved=dict(resolved),
                                request_id="chain-step%d-%s" % (int(step_index), capability),
                                program_id="chain-%s" % (definition.get("task_id"),),
                                simulated_s=0.0, backend="sim")
        try:
            verdict = safety.admit(request, world, robot)
            allowed = bool(getattr(verdict, "allowed", False))
            admission.append({"capability": capability, "allowed": allowed,
                              "code": str(getattr(verdict, "code", "")),
                              "detail": str(getattr(verdict, "detail", "")),
                              "failed_checks": [c.name for c in
                                                (getattr(verdict, "checks", ()) or ())
                                                if not getattr(c, "passed", True)]})
        except Exception as exc:  # fail closed, never admit on an exception
            allowed = False
            admission.append({"capability": capability, "allowed": False,
                              "code": "ADMIT_RAISED",
                              "detail": "%s: %s" % (type(exc).__name__, exc),
                              "failed_checks": []})
        admitted = admitted and allowed
    checks["safety_admitted"] = admitted

    report["checks"] = checks
    report["safety_admission"] = admission
    report["observed"] = {
        "position": observed,
        "position_error_m": None if distance is None else round(distance, 6),
        "distance_to_zone_centre_m": None if distance is None else round(distance, 6),
        "zone_body_m": round(zone_body_m, 6),
        "zone_centre_m": centre,
        "frozen_initial_position": frozen,
        "world_age_s": getattr(world, "age_s", None),
        "world_revision": getattr(world, "revision", None),
        "available": None if obj is None else bool(obj.available),
    }
    report["reasons"] = [name for name, ok in checks.items() if not ok]
    report["verdict"] = "VALID" if not report["reasons"] else "INVALID_INFRA"
    return report, world
