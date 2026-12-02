#!/usr/bin/env bash
set -u
cd /home/ros/agentic_workcell_ws
source setup/104_mainline_env.sh >/dev/null 2>&1
export PYTHONPATH=src/flexcell:$PYTHONPATH
OUT=artifacts/round2/W_R2WIN3
mkdir -p "$OUT" "$OUT/logs"
PROG="$OUT/progress.log"
SPEC='{"llm_max_tokens":2048}'
python3 -c "import rclpy" >/dev/null 2>&1 || { echo ENV_BROKEN >> "$PROG"; exit 9; }
echo "=== W_R2WIN3 start $(date -Is) ===" >> "$PROG"

run_trial() {
  local trial="$1"
  local log="$OUT/logs/T2_B_t"$trial"_rerun3.log"
  timeout 600 python3 scripts/round2/round2_trial.py --arm B --task T2 --trial "$trial" \
    --seed 21 --out "$OUT" --author llm --spec "$SPEC" --timeout 420 --tag rerun3 \
    > "$log" 2>&1
  echo "$(date +%H:%M:%S) rc=$? arm=B task=T2 trial=$trial :: $(tail -n 1 "$log")" >> "$PROG"
}

run_loop() {
  local trial="$1"
  local dir="$OUT/loops/T2_t"$trial"_rerun3"
  local log="$OUT/logs/T2_C_t"$trial"_rerun3.log"
  timeout 1200 python3 scripts/round2/round2_recovery.py --task T2 --arm C --trial "$trial" \
    --seed 21 --llm --out "$dir" --window-out "$OUT" --max-repairs 1 --tag rerun3 \
    > "$log" 2>&1
  echo "$(date +%H:%M:%S) rc=$? arm=C task=T2 trial=$trial :: $(tail -n 1 "$log")" >> "$PROG"
}

echo "=== T2 B rerun3 start $(date +%H:%M:%S) ===" >> "$PROG"
for t in 1 2 3 4 5; do run_trial "$t"; done
echo "=== T2 B rerun3 done $(date +%H:%M:%S) ===" >> "$PROG"
echo "=== T2 C rerun3 start $(date +%H:%M:%S) ===" >> "$PROG"
for t in 1 2 3 4 5; do run_loop "$t"; done
echo "=== T2 C rerun3 done $(date +%H:%M:%S) ===" >> "$PROG"
echo "=== W_R2WIN3 done $(date -Is) ===" >> "$PROG"
