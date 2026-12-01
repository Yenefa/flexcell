"""Declarative, reproducible fault injection for the EvoBot/FlexCell benchmark.

Design rules (see docs/evolution/ARCHITECTURE.md, section 3):

* an injection is a declaration, derived only from (tasks.json entry, seed,
  task id, trial index). Repeating the same inputs produces the same
  request_id, topic payload and broker fault schedule;
* every injection must be sealed by evidence: an ack containing the same
  request_id, and an event sequence number proving the fault was applied;
* the legacy pick-server channel is wrapped exactly as in scripts/sim_smoke.py
  (w1_client.py --action inject --expect-inject-state armed|cleared);
* the new channels (stale perception, backend timeout, unreachable goal,
  planning/execution faults, lying verifier) are declared here but are NOT
  silently accepted by a real robot run: real_adapter says UNSUPPORTED until
  the owning packages implement them. A runner must fail closed.

Pure Python; no ROS import at module scope.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

SCHEMA_VERSION = 1
CLEAR_PAYLOAD = ""

INJECTION_KINDS = (
    "none",
    "pick_failure_once",
    "pick_failure_always",
    "perception_stale",
    "planning_failure",
    "execution_timeout",
    "backend_timeout",
    "unreachable_goal",
    "false_success_report",
)

CHANNELS = {
    "none": "no_fault",
    "pick_failure_once": "flexcell_inject_topic",
    "pick_failure_always": "flexcell_inject_topic",
    "perception_stale": "world_snapshot_override",
    "planning_failure": "broker_fault",
    "execution_timeout": "broker_fault",
    "backend_timeout": "broker_fault",
    "unreachable_goal": "goal_pose_override",
    "false_success_report": "verification_override",
}

REAL_ADAPTERS = {"flexcell_inject_topic", "goal_pose_override"}

RECOVERABLE_KINDS = frozenset(
    k for k in INJECTION_KINDS if k not in ("none", "unreachable_goal", "false_success_report")
)


class InjectionError(RuntimeError):
    """Raised when an injection cannot be sealed; never swallowed by the runner."""


def stable_id(seed: int, task_id: str, trial_index: int, suffix: str = "") -> str:
    """16 hex characters, stable across processes and Python versions."""
    raw = json.dumps([seed, task_id, trial_index, suffix], sort_keys=True,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


@dataclass(frozen=True)
class InjectionSpec:
    kind: str
    channel: str
    params: Mapping[str, Any]
    seed: int
    request_id: str
    scenario: str
    mode: str
    payload: str
    expected_applied: int
    real_adapter: str

    def to_dict(self) -> dict:
        return {
            "schema_version": SCHEMA_VERSION,
            "kind": self.kind,
            "channel": self.channel,
            "params": dict(self.params),
            "seed": self.seed,
            "request_id": self.request_id,
            "scenario": self.scenario,
            "mode": self.mode,
            "payload": self.payload,
            "expected_applied": self.expected_applied,
            "real_adapter": self.real_adapter,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "InjectionSpec":
        return cls(
            kind=str(raw["kind"]), channel=str(raw["channel"]),
            params=dict(raw.get("params") or {}), seed=int(raw["seed"]),
            request_id=str(raw["request_id"]), scenario=str(raw["scenario"]),
            mode=str(raw["mode"]), payload=str(raw["payload"]),
            expected_applied=int(raw.get("expected_applied", 0)),
            real_adapter=str(raw["real_adapter"]),
        )


def build_injection(declaration: Mapping[str, Any] | None, *, seed: int,
                    task_id: str, trial_index: int) -> InjectionSpec:
    """Turn one task's injection block into a fully specified declaration."""
    decl = dict(declaration or {})
    kind = str(decl.get("kind", "none"))
    if kind not in INJECTION_KINDS:
        raise InjectionError("unknown injection kind %r" % kind)
    params = dict(decl.get("params") or {})
    channel = CHANNELS[kind]
    request_id = stable_id(seed, task_id, trial_index, kind)
    scenario = "evo_%s" % kind
    mode = str(params.get("mode", "once"))
    if channel == "flexcell_inject_topic":
        if mode not in ("once", "always"):
            raise InjectionError("bad injection mode %r" % mode)
        obj = str(params.get("object", "target_box_a"))
        payload = "%s@%s:%s#%s" % (scenario, obj, mode, request_id)
        expected = 1 if mode == "once" else int(params.get("expected_applied", 2))
    elif kind == "none":
        payload, expected = "", 0
    else:
        payload = json.dumps({"kind": kind, "request_id": request_id,
                              "params": params}, sort_keys=True,
                             separators=(",", ":"))
        expected = int(params.get("expected_applied", 1))
    return InjectionSpec(
        kind=kind, channel=channel, params=params, seed=int(seed),
        request_id=request_id, scenario=scenario, mode=mode, payload=payload,
        expected_applied=expected,
        real_adapter="SUPPORTED" if channel in REAL_ADAPTERS else "UNSUPPORTED",
    )


def clear_payload(request_id: str) -> str:
    """The empty payload is the clear signal; a bare #id correlates it."""
    return "#%s" % request_id if request_id else CLEAR_PAYLOAD


def fault_schedule(spec: InjectionSpec) -> list[dict]:
    """Broker-side faults consumed by the fake backend (and a future adapter)."""
    if spec.channel != "broker_fault":
        return []
    fault = {
        "pick_failure_once": "ERR_GRASP_FAILED",
        "planning_failure": "ERR_MOTION_FAILED",
        "execution_timeout": "TIMEOUT",
        "backend_timeout": "ERR_COMMUNICATION",
    }[spec.kind]
    index = int(spec.params.get("call_index", 1))
    count = int(spec.params.get("fault_count", 1))
    return [{"call_index": index + i, "fault": fault,
             "request_id": spec.request_id} for i in range(count)]


def requires_reobserve(spec: InjectionSpec) -> bool:
    return spec.kind in ("planning_failure", "execution_timeout", "perception_stale")


def parse_inject_ack(stdout: str) -> dict | None:
    """Read the lifecycle snapshot printed by w1_client.py --action inject."""
    match = re.search(r"observed=({.*})\s*$", stdout.strip(), re.S)
    if not match:
        return None
    try:
        ack = json.loads(match.group(1))
    except ValueError:
        return None
    return ack if isinstance(ack, dict) else None


def arm_topic_injection(spec: InjectionSpec, *, client: Path, cwd: Path,
                        timeout_s: float = 20.0) -> dict:
    """Seal a legacy topic injection. Not called in --dry-run."""
    import subprocess
    import sys

    if spec.channel != "flexcell_inject_topic":
        raise InjectionError("not a topic injection: %s" % spec.kind)
    cmd = [sys.executable, str(client), "--action", "inject", "--inject", spec.payload,
           "--inject-request-id", spec.request_id, "--expect-inject-state", "armed"]
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                          timeout=timeout_s, check=False)
    ack = parse_inject_ack(proc.stdout)
    if proc.returncode != 0 or ack is None or ack.get("state") != "armed" \
            or ack.get("request_id") != spec.request_id:
        raise InjectionError("injection arm not sealed: rc=%s ack=%r out=%r err=%r"
                             % (proc.returncode, ack, proc.stdout, proc.stderr))
    return ack


def clear_topic_injection(spec: InjectionSpec, *, client: Path, cwd: Path,
                          timeout_s: float = 20.0) -> dict:
    """Seal the clear so it cannot leak into the next trial (E-009 defect 3)."""
    import subprocess
    import sys

    cmd = [sys.executable, str(client), "--action", "inject",
           "--inject", clear_payload(spec.request_id),
           "--inject-request-id", spec.request_id,
           "--expect-inject-state", "cleared"]
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                          timeout=timeout_s, check=False)
    ack = parse_inject_ack(proc.stdout)
    if proc.returncode != 0 or ack is None or ack.get("state") != "cleared" \
            or ack.get("request_id") != spec.request_id:
        raise InjectionError("injection clear not sealed: rc=%s ack=%r out=%r err=%r"
                             % (proc.returncode, ack, proc.stdout, proc.stderr))
    return ack


def event_sequence(events: Iterable[Mapping[str, Any]]) -> int:
    """Largest observed evidence sequence number (0 when nothing happened)."""
    seqs = [int(e.get("seq", 0)) for e in events if isinstance(e, Mapping)]
    return max(seqs, default=0)


def seal_injection(spec: InjectionSpec, *, ack: Mapping[str, Any] | None,
                   events: Iterable[Mapping[str, Any]]) -> dict:
    """Evidence record proving an injection actually took effect."""
    events = list(events)
    correlated = bool(ack) and str(ack.get("request_id", "")) == spec.request_id
    expected_state = "armed" if spec.channel == "flexcell_inject_topic" else "accepted"
    state_ok = bool(ack) and str(ack.get("state", "")) == expected_state
    applied = sum(1 for e in events
                  if e.get("kind") == spec.kind
                  and e.get("request_id") == spec.request_id
                  and e.get("event") == "applied")
    if spec.kind == "none":
        applied = 0
    seq = event_sequence(events)
    return {
        "kind": spec.kind,
        "channel": spec.channel,
        "request_id": spec.request_id,
        "payload": spec.payload,
        "ack": dict(ack or {}),
        "event_seq": seq,
        "applied_count": applied,
        "expected_applied": spec.expected_applied,
        "effective": bool(correlated and state_ok and
                          applied == spec.expected_applied and seq > 0),
        "real_adapter": spec.real_adapter,
    }
