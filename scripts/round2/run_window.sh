#!/usr/bin/env bash
# Round-2 real window driver (owner: sim-runner). Serial, one trial at a time.
set -u
cd /home/ros/agentic_workcell_ws
source setup/104_mainline_env.sh >/dev/null 2>&1
export PYTHONPATH=src/flexcell:$PYTHONPATH
python3 -c "import rclpy" >/dev/null 2>&1 || { echo "ENV_BROKEN: rclpy not importable after sourcing setup/104_mainline_env.sh" >> "$OUT/progress.log"; exit 9; }
STAMP=""
if [ "$#" -ge 1 ]; then STAMP="$1"; fi
if [ -z "$STAMP" ]; then STAMP=$(date +%Y%m%dT%H%M%S); fi
OUT=artifacts/round2/W_$STAMP
mkdir -p "$OUT" "$OUT/logs"
PROG="$OUT/progress.log"
SPEC='{"llm_max_tokens":2048}'
echo "window=$OUT start=$(date -Is)" | tee -a "$PROG"

run_trial() {
  local arm="$1" task="$2" trial="$3" author="$4"
  local log="$OUT/logs/"$task"_"$arm"_t"$trial".log"
  if [ "$author" = "llm" ]; then
    timeout 420 python3 scripts/round2/round2_trial.py --arm "$arm" --task "$task" \
      --trial "$trial" --seed 21 --out "$OUT" --author llm --spec "$SPEC" --timeout 300 \
      > "$log" 2>&1
  else
    timeout 420 python3 scripts/round2/round2_trial.py --arm "$arm" --task "$task" \
      --trial "$trial" --seed 21 --out "$OUT" --author template --timeout 300 \
      > "$log" 2>&1
  fi
  local rc=$?
  echo "$(date +%H:%M:%S) rc=$rc arm=$arm task=$task trial=$trial :: $(tail -n 1 "$log")" >> "$PROG"
}

run_loop() {
  local task="$1" trial="$2"
  local dir="$OUT/loops/"$task"_t"$trial""
  local log="$OUT/logs/"$task"_C_t"$trial".log"
  timeout 900 python3 scripts/round2/round2_recovery.py --task "$task" --arm C \
    --trial "$trial" --seed 21 --llm --out "$dir" --window-out "$OUT" --max-repairs 1 \
    > "$log" 2>&1
  local rc=$?
  echo "$(date +%H:%M:%S) rc=$rc arm=C task=$task trial=$trial :: $(tail -n 1 "$log")" >> "$PROG"
}

for task in T1 T2 T3 T4; do
  echo "=== $task A start $(date +%H:%M:%S) ===" >> "$PROG"
  for trial in 1 2 3 4 5; do run_trial A "$task" "$trial" template; done
  echo "=== $task A done $(date +%H:%M:%S) ===" >> "$PROG"
  for trial in 1 2 3 4 5; do run_trial B "$task" "$trial" llm; done
  echo "=== $task B done $(date +%H:%M:%S) ===" >> "$PROG"
  if [ "$task" = "T4" ]; then
    for trial in 1 2 3 4 5; do run_trial C "$task" "$trial" template; done
  else
    for trial in 1 2 3 4 5; do run_loop "$task" "$trial"; done
  fi
  echo "=== $task C done $(date +%H:%M:%S) ===" >> "$PROG"
done
python3 - "$OUT" >> "$PROG" 2>&1 <<'PY'
import json, sys, collections
out = sys.argv[1]
rows = [json.loads(l) for l in open(out + "/rows.jsonl") if l.strip()]
print("ROWS", len(rows))
by = collections.defaultdict(list)
for r in rows:
    by[(r["task_id"], r["arm"])].append(r)
for key in sorted(by):
    rs = by[key]
    ok = sum(1 for r in rs if r["success"])
    cnt = sum(1 for r in rs if r.get("counted_in_denominator", True))
    print("SUMMARY %s %s n=%d counted=%d success=%d" % (key[0], key[1], len(rs), cnt, ok))
PY
echo "window=$OUT done=$(date -Is)" >> "$PROG"
