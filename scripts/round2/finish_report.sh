#!/usr/bin/env bash
set -u
cd /home/ros/agentic_workcell_ws
source setup/104_mainline_env.sh >/dev/null 2>&1
export PYTHONPATH=src/flexcell:$PYTHONPATH
python3 scripts/round2/p4_compare.py
python3 scripts/round2/final_summary.py artifacts/round2/W_R2WIN2 artifacts/round2/FINAL_SUMMARY.json
python3 - <<PY
import json
d = json.load(open("artifacts/round2/FINAL_SUMMARY.json"))
print("window:", json.dumps(d["window"], sort_keys=True)[:260])
print("totals:", json.dumps(d["totals"]["by_arm"], sort_keys=True))
print("T4:", json.dumps(d["totals"]["T4_negative_control"], sort_keys=True))
print("llm:", json.dumps(d["llm"], sort_keys=True)[:400])
PY
