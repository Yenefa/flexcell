#!/usr/bin/env bash
set -u
cd /home/ros/agentic_workcell_ws
source setup/104_mainline_env.sh >/dev/null 2>&1
export PYTHONPATH=src/flexcell:$PYTHONPATH
OUT=artifacts/round2/ABL_R2
mkdir -p "$OUT"
PROG="$OUT/progress.log"
python3 -c "import rclpy" >/dev/null 2>&1 || { echo ENV_BROKEN >> "$PROG"; exit 9; }
echo "=== ABL_R2 wait for T2 window $(date -Is) ===" >> "$PROG"
for i in $(seq 1 120); do
  if pgrep -f "_t2r.sh" >/dev/null; then sleep 10; else break; fi
done
echo "=== ABL_R2 start $(date -Is) (T2 window finished) ===" >> "$PROG"
python3 scripts/round2/ablation_single_variable.py --out artifacts/round2/ABL_R2 \
  --seed 21 --trials 5 --timeout 300 2>&1 | tee -a "$PROG"
echo "=== ABL_R2 done $(date -Is) ===" >> "$PROG"
