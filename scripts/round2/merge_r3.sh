#!/usr/bin/env bash
set -u
cd /home/ros/agentic_workcell_ws
source setup/104_mainline_env.sh >/dev/null 2>&1
export PYTHONPATH=src/flexcell:$PYTHONPATH
python3 scripts/round2/final_summary_r3.py artifacts/round2 artifacts/round2/FINAL_SUMMARY_R3.json
echo "-- cells table --"
cat artifacts/round2/cells_table_r3.md
echo "-- T2 rows in W_R2WIN3 --"
python3 - <<PY
import json, collections
rows = [json.loads(l) for l in open("artifacts/round2/W_R2WIN3/rows.jsonl") if l.strip()]
by = collections.defaultdict(list)
for r in rows: by[(r["task_id"], r["arm"])].append(r)
for k in sorted(by):
    rs = by[k]
    print(k, "n=%d" % len(rs), "succ=%d" % sum(1 for r in rs if r["success"]),
          "bases=%s" % sorted({str(r["success_basis"]) for r in rs}))
PY
