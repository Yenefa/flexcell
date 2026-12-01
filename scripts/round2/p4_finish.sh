#!/usr/bin/env bash
set -u
cd /home/ros/agentic_workcell_ws
source setup/104_mainline_env.sh >/dev/null 2>&1
export PYTHONPATH=src/flexcell:$PYTHONPATH
echo "=== wait for P4 reuse to finish ==="
for i in 1 2 3 4 5 6 7 8 9 10 11 12; do
  if pgrep -f _p4r.sh >/dev/null; then sleep 20; else break; fi
done
echo "=== P4 comparison ==="
cat artifacts/round2/P4/reuse_comparison.json 2>/dev/null || echo "no comparison yet"
echo
echo "=== find a verified T1 episode for regression ==="
python3 - <<PY
import json, glob
cands = []
for f in sorted(glob.glob("artifacts/round2/W_R2WIN2/loops/T1_t*/round0/episode_*.json") +
                glob.glob("artifacts/round2/W_R2WIN2/loops/T1_t*/regression/**/episode_*.json", recursive=True)):
    try:
        e = json.load(open(f))
    except Exception:
        continue
    ok = bool(e.get("independent_success")) and "object_at_zone" in (e.get("verified_postconditions") or [])
    cands.append((ok, f))
for ok, f in cands:
    print("OK" if ok else "  ", f)
best = [f for ok, f in cands if ok]
print("FIRST_VERIFIED:" + (best[0] if best else ""))
PY
echo
echo "=== promote with a verified regression episode ==="
REGR=$(python3 - <<PY
import json, glob
best = ""
for f in sorted(glob.glob("artifacts/round2/W_R2WIN2/loops/T1_t*/round0/episode_*.json") +
                glob.glob("artifacts/round2/W_R2WIN2/loops/T1_t*/regression/**/episode_*.json", recursive=True)):
    try:
        e = json.load(open(f))
    except Exception:
        continue
    if e.get("independent_success") and "object_at_zone" in (e.get("verified_postconditions") or []):
        best = f; break
print(best)
PY
)
echo "regression episode: $REGR"
if [ -n "$REGR" ]; then
  python3 scripts/evo_lead/skill_lifecycle.py \
    --store artifacts/round2/W_R2WIN2/loops/T3_t1_main/skills.jsonl --pattern T3 \
    --evidence artifacts/round2/W_R2WIN2/loops/T3_t1_main/round0 \
    --regression "$REGR" --reuse-log artifacts/round2/reuse_retrieval.jsonl \
    > artifacts/round2/P4/promote_verified.json 2>&1 || true
  cat artifacts/round2/P4/promote_verified.json
else
  echo "{\"ok\": false, \"reason\": \"no independently verified regression episode found in T1 C loops\"}" > artifacts/round2/P4/promote_verified.json
  cat artifacts/round2/P4/promote_verified.json
fi
echo
echo "=== FINAL SUMMARY ==="
python3 scripts/round2/final_summary.py artifacts/round2/W_R2WIN2 artifacts/round2/FINAL_SUMMARY.json
