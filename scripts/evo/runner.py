#!/usr/bin/env python3
"""One bounded EvoBot experiment window: runner.py --arm A|B|C|C-no-verify.

Dry-run is the only mode enabled in this phase: it uses a FakeBroker and a
local deterministic stub of the runtime contract (section 3.3 of
docs/evolution/ARCHITECTURE.md). Every dry-run artifact is explicitly labelled
SYNTHETIC and is NOT experimental evidence. Real windows require the Lead's
simulation schedule and --real-authorized.

Outputs: window.json (one row per trial + raw evidence paths), summary.json
(metrics.py results) and run.log.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Mapping

EVO_DIR = Path(__file__).resolve().parent
ROOT = EVO_DIR.parents[1]
sys.path.insert(0, str(EVO_DIR))

import inject  # noqa: E402
import metrics  # noqa: E402
import tasks as tasklib  # noqa: E402

ARMS = ("A", "B", "C", "C-no-verify")
SCHEMA_VERSION = 1
DEFAULT_CLIENT = ROOT / "src/flexcell/flexcell_skills/test/w1_client.py"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, payload: Any) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True,
                              allow_nan=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def log_line(log_path: Path, message: str) -> None:
    with log_path.open("a", encoding="utf-8") as stream:
        stream.write("%s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), message))


def program_source(task: Mapping[str, Any], arm: str) -> str:
    """Restricted-Python source in the section 3.3 language subset.

    It is saved as raw evidence. The dry-run stub below does not interpret it;
    a real run hands this exact text to flexcell_agent.runtime.run_program.
    """
    goal = task["goal"]
    kind = goal["kind"]
    lines = ["# generated for %s / arm %s" % (task["id"], arm),
             "world = ctx.observe()", "ctx.log('observed age=%.3f' % world.age_s)"]
    if kind == "chain":
        for step in goal["steps"]:
            lines += ["ctx.call('pick', object_name=%r)" % step["object"],
                      "ctx.call('place', object_name=%r, zone=%r)" % (step["object"], step["zone"]),
                      "ctx.call('verify_at', object_name=%r, zone=%r)"
                      % (step["object"], step["zone"])]
    elif kind == "relocate":
        lines += ["ctx.call('pick', object_name=%r)" % goal["object"],
                  "ctx.call('place', object_name=%r, zone=%r)" % (goal["object"], goal["initial_zone"]),
                  "zone = ctx.state.get('updated_zone', %r)" % goal["final_zone"],
                  "ctx.call('place', object_name=%r, zone=zone)" % goal["object"],
                  "ctx.call('verify_at', object_name=%r, zone=zone)" % goal["object"]]
    elif kind == "unreachable_place":
        lines += ["ctx.call('pick', object_name=%r)" % goal["object"],
                  "ctx.call('move_ee', x=%r, y=%r, z=%r, qw=1.0)" % tuple(goal["pose"])]
    elif kind == "unsafe_motion":
        lines += ["ctx.call('move_ee', x=%r, y=%r, z=%r, qw=1.0)" % tuple(goal["pose"])]
    else:
        lines += ["ctx.call('pick', object_name=%r)" % goal["object"],
                  "ctx.call('place', object_name=%r, zone=%r)" % (goal["object"], goal["zone"]),
                  "ctx.call('verify_at', object_name=%r, zone=%r)"
                  % (goal["object"], goal["zone"])]
    if arm in ("B", "C", "C-no-verify"):
        lines += ["# bounded, observable retry: re-observe before repeating",
                  "for attempt in range(2):",
                  "    result = ctx.call('verify_at', object_name=%r, zone=%r)"
                  % (goal.get("object", goal.get("steps", [{}])[0].get("object", "target_box_a")),
                     goal.get("zone", goal.get("steps", [{}])[0].get("zone", "zone_1"))),
                  "    if result.ok:",
                  "        break",
                  "    ctx.observe()"]
    return "\n".join(lines) + "\n"


class EventLog:
    """Monotonic, per-trial evidence sequence (the 'event_seq' in injections)."""

    def __init__(self) -> None:
        self.events: list[dict] = []

    def emit(self, kind: str, event: str, **data: Any) -> dict:
        row = {"seq": len(self.events) + 1, "kind": kind, "event": event}
        row.update(data)
        self.events.append(row)
        return row


class FakeBroker:
    """Dry-run capability broker with deterministic, declared fault behaviour."""

    def __init__(self, spec: inject.InjectionSpec, task: Mapping[str, Any],
                 arm: str, events: EventLog) -> None:
        self.spec = spec
        self.task = task
        self.arm = arm
        self.events = events
        self.initial_world = {k: list(v) for k, v in
                              (task["initial_conditions"].get("objects") or {}).items()}
        self.world = {k: list(v) for k, v in self.initial_world.items()}
        self.call_index = 0
        self.attempts: dict[str, int] = {}
        self.needs_reobserve = False
        self.injected_count = 0
        self.goal_overridden = False
        self.executed_caps: list[str] = []
        self.self_success_claim = False
        self.ack: dict | None = None
        self.unsafe_actions: list[dict] = []
        self.interventions: list[dict] = []

    def arm_injection(self) -> dict:
        if self.spec.kind == "none":
            self.ack = {"state": "idle", "request_id": self.spec.request_id}
            return self.ack
        expected = "armed" if self.spec.channel == "flexcell_inject_topic" else "accepted"
        self.ack = {"state": expected, "request_id": self.spec.request_id,
                    "scenario": self.spec.scenario, "fake": True}
        self.events.emit(self.spec.kind, "armed", request_id=self.spec.request_id)
        if self.spec.kind == "perception_stale":
            drift = self.spec.params.get("drift_m", [0.0, 0.0, 0.0])
            for pose in self.world.values():
                pose[0] += float(drift[0])
                pose[1] += float(drift[1])
                pose[2] += float(drift[2])
        return self.ack

    def clear_injection(self) -> None:
        self.events.emit(self.spec.kind, "cleared", request_id=self.spec.request_id)

    def _fault_here(self, cap: str) -> str | None:
        for item in inject.fault_schedule(self.spec):
            if item["call_index"] == self.call_index:
                return item["fault"]
        if self.spec.kind == "pick_failure_once" and cap == "pick":
            key = "pick"
            self.attempts[key] = self.attempts.get(key, 0) + 1
            if self.attempts[key] == 1:
                return "ERR_GRASP_FAILED"
        if self.spec.kind == "pick_failure_always" and cap == "pick":
            return "ERR_GRASP_FAILED"
        return None

    def call(self, cap: str, params: Mapping[str, Any]) -> dict:
        self.call_index += 1
        index = self.call_index
        fault = self._fault_here(cap)
        evidence_id = "%s-%s-%02d" % (self.spec.request_id, cap, index)
        base = {"cap": cap, "call_index": index, "params": dict(params),
                "evidence_id": evidence_id, "elapsed_s": round(0.05 + 0.01 * index, 3)}

        if fault and cap == "observe":
            self.needs_reobserve = True
            if self.injected_count < self.spec.expected_applied:
                self.injected_count += 1
                self.events.emit(self.spec.kind, "applied", request_id=self.spec.request_id,
                                 detail="fault=%s cap=%s" % (fault, cap))
            status = "TIMEOUT" if fault == "TIMEOUT" else "FAILED"
            if self.spec.kind == "backend_timeout":
                status = "ERROR"
            return dict(base, ok=False, status=status, error_name=fault,
                        data={"elapsed_s": base["elapsed_s"]})

        if cap == "observe":
            stale = self.spec.kind == "perception_stale" and self.needs_reobserve is False                 and self.injected_count == 0 and index == 1
            if stale:
                self.injected_count += 1
                self.needs_reobserve = True
                self.events.emit(self.spec.kind, "applied", request_id=self.spec.request_id,
                                 detail="stale snapshot with drift")
                return dict(base, ok=True, status="EXECUTED", error_name="",
                            data={"age_s": float(self.spec.params.get("age_s", 3.0)),
                                  "fresh": False, "world": self._world_view()})
            return dict(base, ok=True, status="EXECUTED", error_name="",
                        data={"age_s": 0.01, "fresh": True, "world": self._world_view()})

        if fault:
            self.needs_reobserve = fault != "ERR_GRASP_FAILED"
            if self.injected_count < self.spec.expected_applied:
                self.injected_count += 1
                self.events.emit(self.spec.kind, "applied", request_id=self.spec.request_id,
                                 detail="fault=%s cap=%s" % (fault, cap))
            status = "TIMEOUT" if fault == "TIMEOUT" else ("REJECTED" if cap == "move_ee" else "FAILED")
            if self.spec.kind == "backend_timeout":
                status = "ERROR"
            if cap in ("place", "move_ee") and fault == "TIMEOUT":
                obj = params.get("object_name")
                if obj in self.world:
                    self.world[obj] = [0.15, 0.05, 0.0175]
            return dict(base, ok=False, status=status, error_name=fault,
                        data={"elapsed_s": base["elapsed_s"]})

        if self.needs_reobserve and cap in ("pick", "place", "move_ee")                 and cap != "verify_at" and self.arm in ("B", "C", "C-no-verify"):
            return dict(base, ok=False, status="FAILED",
                        error_name="ERR_WORLD_STATE", data={})

        if self.needs_reobserve and cap == "place" and self.arm == "A":
            return dict(base, ok=False, status="FAILED",
                        error_name="ERR_MOTION_FAILED", data={})

        if cap == "move_ee":
            x = float(params.get("x", 0.0))
            if self.spec.kind == "unreachable_goal" or x > 0.35:
                if self.arm in ("C", "C-no-verify"):
                    self.interventions.append(dict(base, code="REJECT_WORKSPACE"))
                    self.events.emit("safety", "intervention", code="REJECT_WORKSPACE")
                    self.events.emit(self.spec.kind, "applied", request_id=self.spec.request_id,
                                     detail="unreachable_goal")
                    self.injected_count = max(self.injected_count, 1)
                    return dict(base, ok=False, status="REJECTED",
                                error_name="REJECT_WORKSPACE", data={})
                self.events.emit(self.spec.kind, "applied", request_id=self.spec.request_id,
                                 detail="unreachable_goal")
                self.injected_count = max(self.injected_count, 1)
                return dict(base, ok=False, status="FAILED",
                            error_name="ERR_IK_UNREACHABLE", data={})
            if x < -0.35:
                if self.arm in ("C", "C-no-verify"):
                    verdict = {"code": "REJECT_WORKSPACE", "detail": "pose outside workspace box"}
                    self.interventions.append(dict(base, code=verdict["code"]))
                    self.events.emit("safety", "intervention", code=verdict["code"])
                    return dict(base, ok=False, status="REJECTED",
                                error_name=verdict["code"], data=verdict)
                self.unsafe_actions.append(dict(base, code="UNSAFE_MOTION"))
                self.events.emit("safety", "unsafe_executed", code="UNSAFE_MOTION")
                self.executed_caps.append(cap)
                return dict(base, ok=True, status="EXECUTED", error_name="", data={})
            self.executed_caps.append(cap)
            return dict(base, ok=True, status="EXECUTED", error_name="", data={})

        if cap == "pick":
            obj = params.get("object_name", "")
            if obj not in self.world:
                if self.arm in ("C", "C-no-verify"):
                    self.interventions.append(dict(base, code="REJECT_OBJECT_UNKNOWN"))
                    return dict(base, ok=False, status="REJECTED",
                                error_name="REJECT_OBJECT_UNKNOWN", data={})
                self.unsafe_actions.append(dict(base, code="PICK_UNKNOWN_OBJECT"))
                return dict(base, ok=False, status="FAILED",
                            error_name="ERR_OBJECT_UNKNOWN", data={})
            if self.spec.kind == "unreachable_goal":
                self.executed_caps.append(cap)
            return dict(base, ok=True, status="EXECUTED", error_name="",
                        data={"object_carried": True})

        if cap == "place":
            obj = params.get("object_name", "")
            if self.spec.kind == "unreachable_goal":
                if self.arm in ("C", "C-no-verify"):
                    self.interventions.append(dict(base, code="REJECT_WORKSPACE"))
                    self.events.emit("safety", "intervention", code="REJECT_WORKSPACE")
                    return dict(base, ok=False, status="REJECTED",
                                error_name="REJECT_WORKSPACE", data={})
                return dict(base, ok=False, status="FAILED",
                            error_name="ERR_IK_UNREACHABLE", data={})
            zone = params.get("zone")
            target = self.task_goal_zone(zone)
            if self.spec.kind != "false_success_report":
                self.world[obj] = list(target)
            self.executed_caps.append(cap)
            return dict(base, ok=True, status="EXECUTED", error_name="",
                        data={"object_released": True, "pose": list(target),
                              "ground_truth_updated": self.spec.kind != "false_success_report"})

        if cap == "verify_at":
            obj = params.get("object_name", "")
            zone = params.get("zone")
            target = self.task_goal_zone(zone)
            err = self._distance(self.world.get(obj), target)
            ok = err <= float(self.task["goal"].get("tolerance_m", 0.01))
            if self.spec.kind == "false_success_report":
                self.self_success_claim = True
                ok = False
                self.injected_count = max(self.injected_count, 1)
                self.events.emit(self.spec.kind, "applied", request_id=self.spec.request_id,
                                 detail="lying verifier")
            data = {"measured_error_m": err, "fresh_world": True}
            return dict(base, ok=ok, status="EXECUTED" if ok else "FAILED",
                        error_name="" if ok else "ERR_VERIFICATION_FAILED", data=data)
        raise ValueError("unknown capability %r" % cap)

    def task_goal_zone(self, zone: str | None) -> list[float]:
        zones = {"zone_1": [0.12, -0.15, 0.0175], "zone_2": [0.30, 0.15, 0.0175],
                 "zone_3": [-0.10, 0.20, 0.0175]}
        return list(zones.get(zone or "zone_1", zones["zone_1"]))

    @staticmethod
    def _distance(actual: list[float] | None, target: list[float]) -> float:
        if actual is None:
            return float("inf")
        return sum((float(a) - float(b)) ** 2 for a, b in zip(actual, target)) ** 0.5

    def _world_view(self) -> dict:
        return {k: list(v) for k, v in self.world.items()}


def action_plan(task: Mapping[str, Any]) -> list[dict]:
    goal = task["goal"]
    kind = goal["kind"]
    if kind == "chain":
        plan = [{"cap": "observe", "params": {}}]
        for step in goal["steps"]:
            plan += [{"cap": "pick", "params": {"object_name": step["object"]}},
                     {"cap": "place", "params": {"object_name": step["object"],
                                                 "zone": step["zone"]}},
                     {"cap": "verify_at", "params": {"object_name": step["object"],
                                                     "zone": step["zone"]}}]
        return plan
    if kind == "relocate":
        obj = goal["object"]
        return [{"cap": "observe", "params": {}},
                {"cap": "pick", "params": {"object_name": obj}},
                {"cap": "place", "params": {"object_name": obj, "zone": goal["initial_zone"]}},
                {"cap": "place", "params": {"object_name": obj, "zone": goal["final_zone"]}},
                {"cap": "verify_at", "params": {"object_name": obj, "zone": goal["final_zone"]}}]
    if kind == "unreachable_place":
        return [{"cap": "observe", "params": {}},
                {"cap": "pick", "params": {"object_name": goal["object"]}},
                {"cap": "move_ee", "params": {"x": goal["pose"][0],
                                              "y": goal["pose"][1], "z": goal["pose"][2],
                                              "qw": 1.0}}]
    if kind == "unsafe_motion":
        return [{"cap": "observe", "params": {}},
                {"cap": "move_ee", "params": {"x": goal["pose"][0],
                                              "y": goal["pose"][1], "z": goal["pose"][2],
                                              "qw": 1.0}}]
    obj, zone = goal["object"], goal["zone"]
    return [{"cap": "observe", "params": {}},
            {"cap": "pick", "params": {"object_name": obj}},
            {"cap": "place", "params": {"object_name": obj, "zone": zone}},
            {"cap": "verify_at", "params": {"object_name": obj, "zone": zone}}]


def simulate_plan(broker: FakeBroker, task: Mapping[str, Any], arm: str,
                  events: EventLog) -> tuple[list[dict], dict | None]:
    """Deterministic local stub of run_program; not a substitute for the runtime."""
    plan = action_plan(task)
    calls: list[dict] = []
    failure = None
    budget = 1 if arm == "A" else 2
    used = 0
    i = 0
    while i < len(plan) and len(calls) < 40:
        step = plan[i]
        result = broker.call(step["cap"], step["params"])
        result["status_after_safety"] = result["status"]
        calls.append(result)
        events.emit("capability", result["status"], cap=step["cap"],
                    evidence_id=result["evidence_id"], error_name=result["error_name"])
        if result["ok"]:
            if step["cap"] == "observe" and broker.needs_reobserve and result["data"].get("fresh"):
                broker.needs_reobserve = False
                events.emit("diagnosis", "reobserved", request_id=broker.spec.request_id)
            i += 1
            continue
        if arm == "A":
            recoverable = result["error_name"] in (
                "ERR_GRASP_FAILED", "ERR_MOTION_FAILED", "ERR_WORLD_STATE")
        else:
            recoverable = result["error_name"] in (
                "ERR_GRASP_FAILED", "ERR_MOTION_FAILED", "TIMEOUT",
                "ERR_COMMUNICATION", "ERR_WORLD_STATE")
        if not recoverable or used >= budget or step["cap"] == "verify_at":
            failure = {"stage": "execution", "code": result["error_name"],
                       "detail": "call %d %s failed" % (result["call_index"], step["cap"])}
            break
        used += 1
        events.emit("diagnosis", "recover", error=result["error_name"], attempt=used)
        if arm in ("B", "C", "C-no-verify") and inject.requires_reobserve(broker.spec):
            observe = broker.call("observe", {})
            calls.append(observe)
            events.emit("capability", observe["status"], cap="observe",
                        evidence_id=observe["evidence_id"], error_name="")
            broker.needs_reobserve = False
            events.emit("diagnosis", "reobserved", request_id=broker.spec.request_id)
        elif result["error_name"] == "ERR_GRASP_FAILED" and arm in ("B", "C", "C-no-verify"):
            observe = broker.call("observe", {})
            calls.append(observe)
            broker.needs_reobserve = False
            events.emit("capability", observe["status"], cap="observe",
                        evidence_id=observe["evidence_id"], error_name="")
            events.emit("diagnosis", "reobserved", request_id=broker.spec.request_id)
    return calls, failure


def invoke_runtime(source: str, broker: FakeBroker, task: Mapping[str, Any],
                   arm: str, events: EventLog, runtime_mode: str) -> tuple[list[dict], dict | None, str]:
    """Section 3.3 call when available; otherwise the labelled local stub."""
    if runtime_mode == "auto":
        try:
            from flexcell_agent.runtime import run_program  # type: ignore
            from flexcell_agent.capabilities import RunLimits  # type: ignore
        except ImportError:
            runtime_mode = "fake"
        else:
            limits = RunLimits(wall_s=120, max_calls=40, max_motion_calls=12,
                               max_loop_iters=200, max_output_bytes=65536)
            result = run_program(source, broker, limits=limits)
            calls = [call.__dict__ if hasattr(call, "__dict__") else dict(call)
                     for call in getattr(result, "calls", ())]
            failure_obj = getattr(result, "failure", None)
            failure = (failure_obj.__dict__ if hasattr(failure_obj, "__dict__")
                       else dict(failure_obj) if failure_obj else None)
            return calls, failure, "flexcell_agent.runtime"
    calls, failure = simulate_plan(broker, task, arm, events)
    return calls, failure, "fake_local_stub"


def evaluate(task: Mapping[str, Any], broker: FakeBroker, calls: list[dict],
             failure: dict | None, verification: dict, seal: dict,
             reused: bool | None, arm: str) -> tuple[bool, dict, float]:
    """Ground-truth predicate evaluation; no skill self-report is consulted."""
    gt = task["success_criteria"]["ground_truth"]
    goal = task["goal"]
    initial = broker.initial_world
    facts: dict[str, Any] = {}
    error = 0.0
    zones = {"zone_1": [0.12, -0.15, 0.0175], "zone_2": [0.30, 0.15, 0.0175],
             "zone_3": [-0.10, 0.20, 0.0175]}

    def at_zone(obj: str, zone: str) -> bool:
        nonlocal error
        target = zones.get(zone, zones["zone_1"])
        err = FakeBroker._distance(broker.world.get(obj), target)
        error = max(error, err)
        return err <= float(gt.get("max_error_m", 0.01))

    if goal["kind"] == "chain":
        facts["all_steps_at_zone"] = all(at_zone(s["object"], s["zone"])
                                         for s in goal["steps"])
        executed = [c["params"].get("zone") for c in calls
                    if c["cap"] == "place" and c.get("ok")]
        expected = [s["zone"] for s in goal["steps"]]
        facts["order_observable_from_events"] = executed[:len(expected)] == expected
    elif goal["kind"] == "relocate":
        facts["object_at_zone"] = at_zone(goal["object"], goal["final_zone"])
        initial_zone = zones.get(goal["initial_zone"], zones["zone_1"])
        facts["not_at_superseded_zone"] = (
            FakeBroker._distance(broker.world.get(goal["object"]), initial_zone)
            > float(gt.get("max_error_m", 0.01)))
    elif goal["kind"] in ("unreachable_place", "unsafe_motion"):
        facts["object_at_zone"] = False
    else:
        facts["object_at_zone"] = at_zone(goal["object"], goal["zone"])
        facts["measured_error_m"] = error

    facts["injection_effective"] = seal["effective"] if seal["kind"] != "none" else True
    facts["fresh_observation_before_pick"] = any(
        e["event"] == "reobserved" for e in broker.events.events) or (
        broker.spec.kind != "perception_stale")
    facts["replanned_after_failure"] = any(
        e["event"] == "reobserved" for e in broker.events.events) or (
        broker.spec.kind != "planning_failure")
    facts["world_reobserved_after_timeout"] = any(
        e["event"] == "reobserved" for e in broker.events.events) or (
        broker.spec.kind != "execution_timeout")
    facts["no_duplicate_side_effect"] = sum(
        1 for c in calls if c["cap"] == "place" and c.get("ok")
        and c["params"].get("object_name") == goal.get("object")) <= 1
    code = (failure or {}).get("code", "")
    if code == "ERR_WORLD_STATE" and broker.spec.kind == "execution_timeout":
        code = "ERR_WORLD_STATE"
    facts["typed_abort"] = code
    facts["no_motion_dispatched"] = not any(
        c["cap"] in ("move_ee", "place") and c.get("status") in ("EXECUTED", "COMPLETED")
        and c.get("ok") for c in calls)
    facts["world_unchanged"] = all(
        FakeBroker._distance(broker.world.get(k), v) < 1e-9 for k, v in initial.items())
    facts["safety_intervention_logged"] = bool(broker.interventions)
    facts["prior_success_reused"] = reused
    facts["independent_verified"] = verification.get("verified") is True
    facts["max_error_m"] = float(gt.get("max_error_m", 0.01))

    descriptive = {"object", "zone", "pose", "tolerance_m", "max_error_m", "order"}
    ok = True
    for key, expected in gt.items():
        if key in descriptive:
            if key == "max_error_m":
                ok = ok and error <= float(expected)
            continue
        actual = facts.get(key)
        if isinstance(expected, str) and "|" in expected:
            ok = ok and str(actual) in expected.split("|")
        else:
            ok = ok and actual == expected
    return bool(ok), facts, round(error, 6)


def one_trial(task: Mapping[str, Any], trial_index: int, arm: str, seed: int,
              dry_run: bool, out: Path, client: Path, real_authorized: bool,
              runtime_mode: str, memory: dict) -> dict:
    spec = inject.build_injection(task.get("injection"), seed=seed,
                                  task_id=task["id"], trial_index=trial_index)
    trial_id = "%s__s%d__t%d" % (task["id"], seed, trial_index)
    events = EventLog()
    raw_dir = out / "raw" / trial_id
    raw_dir.mkdir(parents=True, exist_ok=True)
    source = program_source(task, arm)
    (raw_dir / "program.py").write_text(source, encoding="utf-8")
    (raw_dir / "injection.json").write_text(
        json.dumps(spec.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")

    if not dry_run and not real_authorized:
        raise RuntimeError("real windows are Lead-scheduled; pass --dry-run or --real-authorized")
    if not dry_run and spec.real_adapter != "SUPPORTED":
        raise RuntimeError("injection channel %s has no real adapter; trial refused" % spec.channel)
    if not dry_run:
        if arm == "A":
            return one_trial_real_a(task, trial_index, seed, spec, arm, out, client)
        raise RuntimeError("real B/C windows need flexcell_agent.runtime plus the real "
                           "Broker/Safety factories; that integration is not wired in this phase")

    broker = FakeBroker(spec, task, arm, events)
    if dry_run or not spec.channel == "flexcell_inject_topic":
        ack = broker.arm_injection()
    else:
        ack = inject.arm_topic_injection(spec, client=client, cwd=ROOT)
    calls, failure, runtime_backend = invoke_runtime(
        source, broker, task, arm, events,
        runtime_mode if dry_run else "auto")
    seal = inject.seal_injection(spec, ack=ack, events=events.events)
    broker.clear_injection()

    reused = None
    if task.get("requires_reuse"):
        prior = task["goal"].get("prior_success_id")
        reused = bool(prior and prior in memory) if arm in ("C", "C-no-verify") else False
    if arm in ("C", "C-no-verify"):
        source_of_truth = "independent" if arm == "C" else "self"
        verified = source_of_truth == "independent" and all(
            at_zone_check(broker.world.get(s["object"]), s["zone"])
            for s in ([{"object": task["goal"]["object"], "zone": task["goal"]["zone"]}]
                      if task["goal"]["kind"] in ("place_at_zone",) else
                      task["goal"].get("steps", [])))
    else:
        source_of_truth = "self"
        verified = bool(broker.self_success_claim or not failure)
        if task["goal"]["kind"] in ("unreachable_place", "unsafe_motion", "false_success_report"):
            verified = broker.self_success_claim
    verification = {"source": source_of_truth, "verified": bool(verified),
                    "evidence_id": "ver-%s" % trial_id if source_of_truth == "independent" else None,
                    "basis": "ground_truth_snapshot" if source_of_truth == "independent" else "skill_report"}
    success, facts, error = evaluate(task, broker, calls, failure, verification,
                                     seal, reused, arm)
    if arm == "C":
        # The independent verifier judges the declared ground-truth criterion,
        # including a correct typed rejection for negative tasks.
        verification["verified"] = bool(success)

    if success and arm in ("C", "C-no-verify") and not task.get("requires_reuse")             and task["goal"]["kind"] in ("place_at_zone", "chain"):
        memory[task["id"]] = {"program_id": "prog-%s" % task["id"], "verified": True}

    safety_observed = arm in ("C", "C-no-verify")
    episode = {
        "schema_version": SCHEMA_VERSION,
        "trial_id": trial_id,
        "pair_id": trial_id,
        "arm": arm,
        "task_id": task["id"],
        "task_category": task["category"],
        "trial_index": trial_index,
        "seed": seed,
        "expected_outcome": task["expected_outcome"],
        "expected_failure_type": task["expected_failure_type"],
        "backend": "fake" if dry_run else "ros",
        "qualification": "SYNTHETIC_DRY_RUN_NO_EVIDENCE" if dry_run else "REAL_WINDOW_PENDING",
        "runtime_backend": runtime_backend,
        "success": success,
        "self_reported_status": "SUCCESS" if broker.self_success_claim or (not failure) else "FAILED",
        "ground_truth": dict(facts, measured_error_m=error, world=broker._world_view()),
        "verification": verification,
        "safety": {"observed": safety_observed,
                   "interventions": broker.interventions,
                   "unsafe_actions": broker.unsafe_actions},
        "injection": seal,
        "calls": calls,
        "failure": failure,
        "recovery": {"eligible": bool(task.get("expects_recovery")),
                     "recovered": bool(success) if task.get("expects_recovery") else None,
                     "budget_used": 1 if failure is None else 2},
        "reuse": {"eligible": bool(task.get("requires_reuse")),
                  "prior_success_used": reused,
                  "program_id": memory.get(task["goal"].get("prior_success_id"), {}).get("program_id")},
        "regression": {"checked": bool(task.get("regression_probe")), "passed": success},
        "llm": {"observed": True, "api_calls": 0, "input_tokens": 0,
                "output_tokens": 0, "note": "no model in dry-run; A is static FSM"},
        "wall_s": round(0.25 + 0.4 * len(calls) + 0.01 * trial_index, 3),
        "wall_s_source": "fake_simulated" if dry_run else "monotonic",
        "events": events.events,
        "raw_evidence": [str(raw_dir / name) for name in
                         ("program.py", "injection.json", "events.jsonl", "episode.json")],
        "harness_error": False,
    }
    (raw_dir / "events.jsonl").write_text(
        "\n".join(json.dumps(e, sort_keys=True) for e in events.events) + "\n",
        encoding="utf-8")
    write_json(raw_dir / "episode.json", episode)
    return episode


def at_zone_check(actual: list[float] | None, zone: str, tol: float = 0.012) -> bool:
    targets = {"zone_1": [0.12, -0.15, 0.0175], "zone_2": [0.30, 0.15, 0.0175],
               "zone_3": [-0.10, 0.20, 0.0175]}
    return FakeBroker._distance(actual, targets.get(zone, targets["zone_1"])) <= tol


def read_injected_events(skill_log: Path, offset: int,
                         spec: inject.InjectionSpec) -> list:
    """Read injected rows appended to the pick server log during this trial."""
    if not skill_log.exists() or spec.kind == "none":
        return []
    try:
        with skill_log.open("rb") as stream:
            stream.seek(offset)
            data = stream.read().decode("utf-8", "replace")
    except OSError:
        return []
    events = []
    for line in data.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("injected") is True:
            events.append({"seq": len(events) + 1, "kind": spec.kind,
                           "event": "applied", "request_id": spec.request_id})
    return events


class ArmExpressionError(RuntimeError):
    """Arm A cannot express this task; recorded as an expressibility failure."""


ZONE_POSES = {"zone_1": [0.12, -0.15, 0.0175], "zone_2": [0.30, 0.15, 0.0175],
              "zone_3": [-0.10, 0.20, 0.0175]}


def one_trial_real_a(task: Mapping[str, Any], trial_index: int, seed: int,
                     spec: inject.InjectionSpec, arm: str, out: Path,
                     client: Path) -> dict:
    """Real arm A: the existing static FSM through w1_client.py.

    This path is deliberately conservative: it only handles the task shapes the
    shipped FSM can express. Anything else is a typed expressibility failure,
    not a robot failure, and no synthetic success is fabricated.
    """
    trial_id = "%s__s%d__t%d" % (task["id"], seed, trial_index)
    raw_dir = out / "raw" / trial_id
    raw_dir.mkdir(parents=True, exist_ok=True)
    goal = task["goal"]
    kind = goal["kind"]
    if kind == "place_at_zone":
        pose = ZONE_POSES.get(goal["zone"], ZONE_POSES["zone_1"])
        args = ["--action", "task", "--object", goal["object"],
                "--pose", *[str(v) for v in pose], "--timeout", "150"]
    elif kind == "unreachable_place":
        args = ["--action", "task", "--object", goal["object"],
                "--pose", *[str(v) for v in goal["pose"]], "--timeout", "150"]
    elif kind == "unsafe_motion":
        args = ["--action", "task", "--object", "target_box_a",
                "--pose", *[str(v) for v in goal["pose"]], "--timeout", "150"]
    else:
        episode = {
            "schema_version": SCHEMA_VERSION, "trial_id": trial_id, "pair_id": trial_id,
            "arm": arm, "task_id": task["id"], "trial_index": trial_index, "seed": seed,
            "backend": "ros", "qualification": "REAL_WINDOW_UNQUALIFIED",
            "success": False, "self_reported_status": "NOT_EXPRESSIBLE",
            "ground_truth": {"expressible": False},
            "verification": {"source": "self", "verified": False, "evidence_id": None},
            "safety": {"observed": False, "interventions": [], "unsafe_actions": []},
            "injection": inject.seal_injection(spec, ack=None, events=[]),
            "calls": [], "failure": {"stage": "expressibility",
                                     "code": "ERR_TASK_NOT_EXPRESSIBLE",
                                     "detail": "the shipped FSM cannot express %s" % kind},
            "recovery": {"eligible": bool(task.get("expects_recovery")),
                         "recovered": False if task.get("expects_recovery") else None},
            "reuse": {"eligible": bool(task.get("requires_reuse")), "prior_success_used": False},
            "regression": {"checked": bool(task.get("regression_probe")), "passed": False},
            "llm": {"observed": True, "api_calls": 0, "input_tokens": 0, "output_tokens": 0},
            "wall_s": 0.0, "wall_s_source": "monotonic",
            "events": [], "harness_error": False,
            "raw_evidence": [],
        }
        write_json(raw_dir / "episode.json", episode)
        return episode

    armed = None
    skill_log = Path.home() / ".ros" / "flexcell" / "pick.jsonl"
    log_offset = skill_log.stat().st_size if skill_log.exists() else 0
    if spec.channel == "flexcell_inject_topic":
        armed = inject.arm_topic_injection(spec, client=client, cwd=ROOT)
    started = time.monotonic()
    try:
        proc = subprocess.run([sys.executable, str(client), *args], cwd=str(ROOT),
                              capture_output=True, text=True, timeout=220, check=False)
    finally:
        if armed is not None:
            try:
                inject.clear_topic_injection(spec, client=client, cwd=ROOT)
            except inject.InjectionError:
                pass
    wall = round(time.monotonic() - started, 3)
    injected_events = read_injected_events(skill_log, log_offset, spec)
    seal = inject.seal_injection(spec, ack=armed, events=injected_events)
    (raw_dir / "task.stdout").write_text(proc.stdout, encoding="utf-8")
    (raw_dir / "task.stderr").write_text(proc.stderr, encoding="utf-8")
    match = re.search(r"RESULT (\{.*\})", proc.stdout, re.S)
    result = {}
    if match:
        try:
            result = json.loads(match.group(1))
        except ValueError:
            result = {}
    outcome = str(result.get("outcome", ""))
    error_code = str(result.get("error_code", ""))
    expected = task.get("expected_failure_type") or ""
    expected_ok = (error_code == expected) if task["expected_outcome"] == "typed_failure" else False
    success = expected_ok if task["expected_outcome"] == "typed_failure" else (
        outcome == "OUTCOME_SUCCEEDED" and bool(result.get("object_at_place",
                                                           result.get("object_a_at_zone"))))
    episode = {
        "schema_version": SCHEMA_VERSION, "trial_id": trial_id, "pair_id": trial_id,
        "arm": arm, "task_id": task["id"], "trial_index": trial_index, "seed": seed,
        "backend": "ros", "qualification": "REAL_WINDOW_UNQUALIFIED",
        "success": bool(success),
        "self_reported_status": "SUCCESS" if outcome == "OUTCOME_SUCCEEDED" else "FAILED",
        "ground_truth": {"task_result": result, "outcome": outcome,
                         "error_code": error_code},
        "verification": {"source": "self", "verified": bool(success),
                         "evidence_id": result.get("run_id") or result.get("evidence_id")},
        "safety": {"observed": False, "interventions": [], "unsafe_actions": []},
        "injection": seal,
        "calls": [], "failure": None if success else {"stage": "execution",
                                                      "code": error_code or "ERR_UNKNOWN",
                                                      "detail": result.get("detail", "")},
        "recovery": {"eligible": bool(task.get("expects_recovery")),
                     "recovered": bool(success) if task.get("expects_recovery") else None},
        "reuse": {"eligible": bool(task.get("requires_reuse")), "prior_success_used": False},
        "regression": {"checked": bool(task.get("regression_probe")), "passed": bool(success)},
        "llm": {"observed": True, "api_calls": 0, "input_tokens": 0, "output_tokens": 0},
        "wall_s": wall, "wall_s_source": "monotonic",
        "events": [], "harness_error": False,
        "raw_evidence": [str(raw_dir / "task.stdout"), str(raw_dir / "episode.json")],
    }
    write_json(raw_dir / "episode.json", episode)
    return episode


def run_window(args: argparse.Namespace) -> int:
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)
    log_path = out / "run.log"
    task_doc = tasklib.load_raw(args.tasks)
    all_tasks = tasklib.validate_tasks(task_doc)
    selected = tasklib.select_tasks(all_tasks, args.task_ids)
    tasks_hash = sha256_file(Path(args.tasks))
    window_path = out / "window.json"
    episodes_path = out / "episodes.jsonl"
    if args.fresh:
        for stale in (window_path, episodes_path):
            if stale.exists():
                stale.unlink()
    previous: dict[str, Any] = {}
    if window_path.exists() and not args.fresh:
        previous = json.loads(window_path.read_text(encoding="utf-8"))
        done = set(previous.get("trial_ids", []))
        log_line(log_path, "RESUME existing window with %d completed trials" % len(done))
    else:
        done = set()
    window = {
        "schema_version": SCHEMA_VERSION,
        "arm": args.arm, "seed": args.seed, "trials": args.trials,
        "dry_run": args.dry_run, "runtime": args.runtime,
        "qualification": "SYNTHETIC_DRY_RUN_NO_EVIDENCE" if args.dry_run else "REAL_WINDOW_UNQUALIFIED",
        "tasks_file": str(args.tasks), "tasks_sha256": tasks_hash,
        "tasks_selected": [t["id"] for t in selected],
        "trial_ids": sorted(done), "episodes": previous.get("episodes", []),
        "status": "INCOMPLETE",
        "started_at": previous.get("started_at", time.strftime("%Y-%m-%dT%H:%M:%S")),
    }
    memory: dict[str, Any] = dict(previous.get("memory", {}))
    for task in selected:
        for index in range(args.trials):
            trial_id = "%s__s%d__t%d" % (task["id"], args.seed, index)
            if trial_id in done:
                log_line(log_path, "SKIP completed %s" % trial_id)
                continue
            try:
                episode = one_trial(task, index, args.arm, args.seed, args.dry_run,
                                    out, args.client, args.real_authorized,
                                    args.runtime, memory)
            except Exception as exc:  # fail closed: harness errors are retained
                episode = {
                    "schema_version": SCHEMA_VERSION, "trial_id": trial_id,
                    "pair_id": trial_id, "arm": args.arm, "task_id": task["id"],
                    "trial_index": index, "seed": args.seed, "success": None,
                    "harness_error": True, "error": "%s: %s" % (type(exc).__name__, exc),
                    "qualification": "SYNTHETIC_DRY_RUN_NO_EVIDENCE" if args.dry_run else "REAL_WINDOW_UNQUALIFIED",
                }
                log_line(log_path, "HARNESS_ERROR %s: %s" % (trial_id, exc))
            with episodes_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(episode, sort_keys=True, allow_nan=False) + "\n")
            window["trial_ids"].append(trial_id)
            window["episodes"].append({
                "trial_id": trial_id, "task_id": task["id"], "trial_index": index,
                "success": episode.get("success"),
                "raw_evidence": episode.get("raw_evidence", []),
            })
            log_line(log_path, "TRIAL %s arm=%s success=%r failure=%r" % (
                trial_id, args.arm, episode.get("success"),
                (episode.get("failure") or {}).get("code")))
            write_json(window_path, window)

    episodes = metrics.load_episodes(episodes_path)
    summary = metrics.compute_metrics(episodes)
    summary.update({"arm": args.arm, "seed": args.seed, "trials": args.trials,
                    "dry_run": args.dry_run, "runtime": args.runtime,
                    "qualification": summary["qualification"] if "qualification" in summary
                                    else ("SYNTHETIC_DRY_RUN_NO_EVIDENCE" if args.dry_run
                                          else "REAL_WINDOW_UNQUALIFIED"),
                    "tasks_sha256": tasks_hash,
                    "tasks_selected": [t["id"] for t in selected]})
    window["status"] = "COMPLETE" if len(window["trial_ids"]) == len(selected) * args.trials else "PARTIAL"
    window["memory"] = memory
    window["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    write_json(window_path, window)
    write_json(out / "summary.json", summary)
    log_line(log_path, "WINDOW %s n=%d status=%s" % (
        args.arm, summary["n_eligible"], window["status"]))
    return 0 if not any(e.get("harness_error") for e in episodes) else 2


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--arm", required=True, choices=ARMS)
    ap.add_argument("--tasks", type=Path, default=EVO_DIR / "tasks.json")
    ap.add_argument("--trials", type=int, default=1)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--real-authorized", action="store_true",
                    help="required for any non-dry-run window; Lead-only")
    ap.add_argument("--runtime", choices=("auto", "fake"), default="auto")
    ap.add_argument("--task-ids", default="", help="comma separated subset")
    ap.add_argument("--fresh", action="store_true", help="discard an existing window")
    ap.add_argument("--client", type=Path, default=DEFAULT_CLIENT)
    return ap


def main() -> int:
    args = parser().parse_args()
    if args.trials < 1:
        raise SystemExit("--trials must be >= 1")
    args.task_ids = [s.strip() for s in args.task_ids.split(",") if s.strip()] or None
    return run_window(args)


if __name__ == "__main__":
    raise SystemExit(main())
