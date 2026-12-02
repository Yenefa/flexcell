#!/usr/bin/env bash
set -u
cd /home/ros/agentic_workcell_ws
source setup/104_mainline_env.sh >/dev/null 2>&1
export PYTHONPATH=src/flexcell:$PYTHONPATH
echo "-- current window tail --"
D=$(ls -1dt artifacts/round2/SHIFT4/W_SHIFT4*/ | head -1); echo "dir=$D"
tail -n 4 "$D/progress.log" 2>/dev/null | cut -c1-110
echo "-- manual reset (as the driver does) --"
timeout 200 python3 setup/flexcell_admin.py reset > /tmp/_reset.json 2>/tmp/_reset.err; echo "reset_rc=$?"
python3 - <<PY
import json
raw = open("/tmp/_reset.json").read()
start = raw.find("{")
try:
    payload = json.loads(raw[start:])
except Exception as exc:
    print("unparsable:", type(exc).__name__, raw[-200:]); raise SystemExit(0)
report = payload.get("report") or {}
print("ok:", payload.get("ok"))
for key in sorted(report):
    if key.startswith("canonical") or key in ("task_idle", "task_state_seen", "carry_disengaged",
                                              "scene_cleared", "arm_home", "reobserved", "carry_stop_sent"):
        print(" ", key, "=", str(report[key])[:100])
PY
