#!/usr/bin/env bash
set -u
cd /home/ros/agentic_workcell_ws
source setup/104_mainline_env.sh >/dev/null 2>&1
export PYTHONPATH=src/flexcell:$PYTHONPATH
OUT=artifacts/round2/W_R2WIN2
PROG="$OUT/progress.log"
SPEC='{"llm_max_tokens":2048}'
python3 -c "import rclpy" >/dev/null 2>&1 || { echo ENV_BROKEN >> "$PROG"; exit 9; }
echo "=== RESUME2 start $(date -Is) ===" >> "$PROG"
run_trial() {
  local arm="$1" task="$2" trial="$3" author="$4" tag="$5"
  local log="$OUT/logs/"$task"_"$arm"_t"$trial"_"$tag".log"
  if [ "$author" = "llm" ]; then
    timeout 480 python3 scripts/round2/round2_trial.py --arm "$arm" --task "$task" --trial "$trial" \
      --seed 21 --out "$OUT" --author llm --spec "$SPEC" --timeout 300 --tag "$tag" > "$log" 2>&1
  else
    timeout 480 python3 scripts/round2/round2_trial.py --arm "$arm" --task "$task" --trial "$trial" \
      --seed 21 --out "$OUT" --author template --timeout 300 --tag "$tag" > "$log" 2>&1
  fi
  echo "$(date +%H:%M:%S) rc=$? tag=$tag arm=$arm task=$task trial=$trial :: $(tail -n 1 "$log")" >> "$PROG"
}
run_loop() {
  local task="$1" trial="$2" tag="$3"
  local dir="$OUT/loops/"$task"_t"$trial"_"$tag""
  local log="$OUT/logs/"$task"_C_t"$trial"_"$tag".log"
  timeout 1200 python3 scripts/round2/round2_recovery.py --task "$task" --arm C --trial "$trial" \
    --seed 21 --llm --out "$dir" --window-out "$OUT" --max-repairs 1 --tag "$tag" > "$log" 2>&1
  echo "$(date +%H:%M:%S) rc=$? tag=$tag arm=C task=$task trial=$trial :: $(tail -n 1 "$log")" >> "$PROG"
}
for task in T3 T4; do
  echo "=== $task A start $(date +%H:%M:%S) ===" >> "$PROG"
  for trial in 1 2 3 4 5; do run_trial A "$task" "$trial" template main; done
  echo "=== $task A done $(date +%H:%M:%S) ===" >> "$PROG"
  echo "=== $task B start $(date +%H:%M:%S) ===" >> "$PROG"
  for trial in 1 2 3 4 5; do run_trial B "$task" "$trial" llm main; done
  echo "=== $task B done $(date +%H:%M:%S) ===" >> "$PROG"
  echo "=== $task C start $(date +%H:%M:%S) ===" >> "$PROG"
  if [ "$task" = "T4" ]; then
    for trial in 1 2 3 4 5; do run_trial C "$task" "$trial" llm main; done
  else
    for trial in 1 2 3 4 5; do run_loop "$task" "$trial" main; done
  fi
  echo "=== $task C done $(date +%H:%M:%S) ===" >> "$PROG"
done
echo "=== T2 B rerun2 start $(date +%H:%M:%S) ===" >> "$PROG"
for trial in 1 2 3 4 5; do run_trial B T2 "$trial" llm rerun2; done
echo "=== T2 B rerun2 done $(date +%H:%M:%S) ===" >> "$PROG"
echo "=== T2 C rerun2 start $(date +%H:%M:%S) ===" >> "$PROG"
for trial in 1 2 3 4 5; do run_loop T2 "$trial" rerun2; done
echo "=== T2 C rerun2 done $(date +%H:%M:%S) ===" >> "$PROG"
echo "=== RESUME2 done $(date -Is) ===" >> "$PROG"
