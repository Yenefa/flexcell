#!/usr/bin/env bash
set -u
cd /home/ros/agentic_workcell_ws
source setup/104_mainline_env.sh >/dev/null 2>&1
export PYTHONPATH=src/flexcell:$PYTHONPATH
echo "=== compile all round2 ==="
python3 -m py_compile scripts/round2/round2_lib.py scripts/round2/round2_trial.py \
  scripts/round2/round2_recovery.py scripts/round2/round2_matrix.py \
  scripts/round2/ablation_single_variable.py scripts/round2/test_chain_step.py && echo COMPILE_ALL_OK
echo
echo "=== chain step unit tests (last 10) ==="
python3 scripts/round2/test_chain_step.py 2>&1 | tail -n 10
echo
echo "=== matrix dry-run (regression: judge + pairing still green) ==="
rm -rf artifacts/round2/DRYRUN_CHAINFIX
python3 scripts/round2/round2_matrix.py --dry-run --trials 1 --seeds 21 \
  --out artifacts/round2/DRYRUN_CHAINFIX > /tmp/_mxf.log 2>&1
echo "matrix_exit=$?"
tail -n 10 /tmp/_mxf.log
echo
echo "=== ablation dry-run summary ==="
rm -rf artifacts/round2/ABLATION_DRYRUN
python3 scripts/round2/ablation_single_variable.py --dry-run --out artifacts/round2/ABLATION_DRYRUN > /dev/null 2>&1
python3 - <<PY
import json
d = json.load(open("artifacts/round2/ABLATION_DRYRUN/ablation_summary_dry.json"))
print("verdict:", d["verdict"])
print("identical_final_program:", d["predefined_and_evolution_final_program_identical"])
for k in ("no_retry", "predefined_retry", "evolution_repair"):
    c = d["conditions"][k]
    print("  %-18s n=%d success=%d repaired=%d" % (k, c["n"], c["success"], c["repaired"]))
PY
