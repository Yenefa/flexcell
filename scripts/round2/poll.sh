#!/usr/bin/env bash
set -u
cd /home/ros/agentic_workcell_ws
W=artifacts/round2/W_R2WIN2
SLEEP="0"
if [ "$#" -ge 1 ]; then SLEEP="$1"; fi
sleep "$SLEEP"
echo "-- group markers --"
grep -E "^===" "$W/progress.log" 2>/dev/null | tail -8
echo "-- row count --"; wc -l "$W/rows.jsonl" 2>/dev/null
python3 - "$W" <<'PY'
import json, sys, pathlib, collections
w = pathlib.Path(sys.argv[1]); p = w / "rows.jsonl"
rows = [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.exists() else []
by = collections.defaultdict(list)
for r in rows: by[(r["task_id"], r["arm"])].append(r)
for k in sorted(by):
    rs = by[k]; ok = sum(1 for r in rs if r["success"])
    print("  %s/%s n=%d succ=%d" % (k[0], k[1], len(rs), ok))
print("  total rows:", len(rows))
PY
echo "-- last 3 progress lines --"
tail -n 3 "$W/progress.log" 2>/dev/null | cut -c1-140
