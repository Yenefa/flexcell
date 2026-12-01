#!/usr/bin/env bash
set -u
cd /home/ros/agentic_workcell_ws
source setup/104_mainline_env.sh >/dev/null 2>&1
export PYTHONPATH=src/flexcell:$PYTHONPATH
P4=artifacts/round2/P4
mkdir -p "$P4"
STORE=artifacts/round2/W_R2WIN2/loops/T3_t1_main/skills.jsonl
EVID=artifacts/round2/W_R2WIN2/loops/T3_t1_main/round0
REGR=artifacts/round2/W_R2WIN2/loops/T1_t1/round0
echo "=== promote ==="
python3 scripts/evo_lead/skill_lifecycle.py --store "$STORE" --pattern T3 \
  --evidence "$EVID" --regression "$REGR" \
  --reuse-log artifacts/round2/reuse_retrieval.jsonl > "$P4/promote.json" 2>&1 || true
tail -n 20 "$P4/promote.json"
echo "=== promoted spec ==="
SPEC=$(python3 - <<PY
import json
rows=[json.loads(l) for l in open("$STORE") if l.strip()]
prom=[r for r in rows if r["state"]=="PROMOTED"] or rows
spec=dict(prom[-1]["spec"]); spec.pop("_independent_verified", None)
print(json.dumps(spec, sort_keys=True))
PY
)
echo "$SPEC" > "$P4/promoted_spec.json"
echo "$SPEC"
echo "=== reuse runs: 3 with spec, 3 without (RT1b: target_box_b -> zone_2) ==="
i=0
while [ "$i" -lt 3 ]; do
  i=$((i+1))
  timeout 300 python3 scripts/evo_lead/live_program_run.py --task-id RT1b --arm C --author template \
    --instruction "put target_box_b into zone_2" --object target_box_b --zone zone_2 \
    --seed 21 --out "$P4/reuse_spec/run$i" --spec "$SPEC" > "$P4/reuse_spec_run$i.log" 2>&1
  rc=$?
  s=$(python3 -c "import json;d=json.load(open('$P4/reuse_spec/run$i/summary.json'));print(d['independent_success'])" 2>/dev/null || echo null)
  echo "{\"retrieval\": \"reuse\", \"arm\": \"C\", \"with_spec\": true, \"run\": $i, \"task_id\": \"RT1b\", \"rc\": $rc, \"independent_success\": $s, \"spec_sha256\": \"$(printf %s "$SPEC" | sha256sum | cut -c1-16)\"}" >> artifacts/round2/reuse_retrieval.jsonl
  echo "  with_spec run$i rc=$rc indep=$s"
  timeout 300 python3 scripts/evo_lead/live_program_run.py --task-id RT1b --arm C --author template \
    --instruction "put target_box_b into zone_2" --object target_box_b --zone zone_2 \
    --seed 21 --out "$P4/reuse_nospec/run$i" --spec "{}" > "$P4/reuse_nospec_run$i.log" 2>&1
  rc=$?
  s=$(python3 -c "import json;d=json.load(open('$P4/reuse_nospec/run$i/summary.json'));print(d['independent_success'])" 2>/dev/null || echo null)
  echo "{\"retrieval\": \"reuse\", \"arm\": \"C\", \"with_spec\": false, \"run\": $i, \"task_id\": \"RT1b\", \"rc\": $rc, \"independent_success\": $s, \"spec_sha256\": null}" >> artifacts/round2/reuse_retrieval.jsonl
  echo "  nospec   run$i rc=$rc indep=$s"
done
echo "=== compare ==="
python3 - <<PY
import json
rows=[json.loads(l) for l in open("artifacts/round2/reuse_retrieval.jsonl") if l.strip()]
rr=[r for r in rows if r.get("retrieval")=="reuse" and r.get("task_id")=="RT1b"]
w=[r for r in rr if r["with_spec"]]; n=[r for r in rr if not r["with_spec"]]
out={"with_spec":{"n":len(w),"success":sum(1 for r in w if r.get("independent_success") is True)},
     "without_spec":{"n":len(n),"success":sum(1 for r in n if r.get("independent_success") is True)}}
out["advantage"] = out["with_spec"]["success"] > out["without_spec"]["success"]
out["verdict"] = "REUSE_ADVANTAGE_OBSERVED" if out["advantage"] else "EVOLUTION_ADVANTAGE_NOT_DEMONSTRATED"
json.dump(out, open("artifacts/round2/P4/reuse_comparison.json","w"), indent=2, sort_keys=True)
print(json.dumps(out, indent=2, sort_keys=True))
PY
