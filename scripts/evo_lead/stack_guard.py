#!/usr/bin/env python3
"""Workcell stack health guard: detect a wedged gz-transport and repair it.

Measured 2026-12-02: after a long real window the gz server keeps running but
its /gazebo/worlds service stops answering; `flexcell_admin.py health` then
reports "gz world models: MISSING" and reset respawn has transport_ok=false,
while ROS topics still look fine. Restarting the stack (stop -> start) clears it.

The guard never touches robot hardware: it only restarts the local simulation
stack, and only when --repair is passed explicitly. Without --repair it is a
read-only probe that exits 3 on a wedge.
"""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

ROOT = Path(__file__).resolve().parents[2]


def classify(health: Mapping[str, Any], gz_probe: Mapping[str, Any]) -> Dict[str, Any]:
    """Turn two independent probes into one verdict. Pure, no I/O."""
    checks = dict(health.get("checks") or {})
    gz_models = str(checks.get("gz world models", ""))
    action_checks = {k: v for k, v in checks.items() if k.startswith("action /")}
    actions_ok = bool(action_checks) and all(str(v).startswith("OK")
                                             for v in action_checks.values())
    wedge = (not gz_probe.get("ok")) or "MISSING" in gz_models
    healthy = bool(health.get("ok")) and not wedge
    if healthy:
        verdict = "HEALTHY"
    elif wedge and actions_ok:
        verdict = "GZ_TRANSPORT_WEDGED"
    elif not health.get("ok") and not actions_ok:
        verdict = "STACK_DOWN"
    else:
        verdict = "DEGRADED"
    return {"verdict": verdict, "healthy": healthy, "wedge": wedge,
            "actions_ok": actions_ok, "gz_models": gz_models,
            "hard_fail": list(health.get("hard_fail") or [])}


def probe_health(timeout_s: float = 120.0) -> Dict[str, Any]:
    command = ("cd %s && source setup/104_mainline_env.sh && "
               "exec python3 setup/flexcell_admin.py health --no-strict") % ROOT
    proc = subprocess.run(["bash", "-lc", command], capture_output=True,
                          text=True, timeout=timeout_s)
    try:
        return json.loads(proc.stdout[proc.stdout.find("{"):])
    except Exception:
        return {"ok": False, "checks": {}, "hard_fail": ["health output unparsable"],
                "stdout_tail": proc.stdout[-400:], "stderr_tail": proc.stderr[-300:]}


def probe_gz(timeout_s: float = 15.0) -> Dict[str, Any]:
    started = time.time()
    try:
        command = ("cd %s && source setup/104_mainline_env.sh && "
                   "exec gz model --list") % ROOT
        proc = subprocess.run(["bash", "-lc", command], capture_output=True,
                              text=True, timeout=timeout_s)
        ok = proc.returncode == 0 and "ground_plane" in proc.stdout
        return {"ok": ok, "returncode": proc.returncode,
                "elapsed_s": round(time.time() - started, 3),
                "stdout_tail": proc.stdout[-300:], "stderr_tail": proc.stderr[-200:]}
    except Exception as exc:
        return {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc),
                "elapsed_s": round(time.time() - started, 3)}


def wait_healthy(timeout_s: float = 120.0, interval_s: float = 5.0) -> Dict[str, Any]:
    deadline = time.time() + timeout_s
    last = {}
    while time.time() < deadline:
        last = classify(probe_health(), probe_gz())
        if last["healthy"]:
            return last
        time.sleep(interval_s)
    return last


def repair() -> Dict[str, Any]:
    """Restart only the local simulation stack. Never a hardware path."""
    stopped = subprocess.run([str(ROOT / "setup" / "flexcell"), "stop"],
                             capture_output=True, text=True, timeout=240)
    started = subprocess.run([str(ROOT / "setup" / "flexcell"), "start"],
                             capture_output=True, text=True, timeout=300)
    return {"stop_rc": stopped.returncode, "start_rc": started.returncode,
            "stop_tail": stopped.stdout[-400:], "start_tail": started.stdout[-600:]}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repair", action="store_true",
                        help="restart the local simulation stack when wedged")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report: Dict[str, Any] = {"probe": classify(probe_health(), probe_gz())}
    if args.repair and report["probe"]["wedge"]:
        report["repair"] = repair()
        report["after"] = wait_healthy()
    print(json.dumps(report, indent=2))
    if report["probe"]["healthy"]:
        return 0
    if args.repair and report.get("after", {}).get("healthy"):
        return 0
    return 3


if __name__ == "__main__":
    sys.exit(main())
