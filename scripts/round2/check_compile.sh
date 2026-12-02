#!/usr/bin/env bash
set -u
cd /home/ros/agentic_workcell_ws
python3 -m py_compile scripts/round2/round2_recovery.py scripts/round2/round2_trial.py scripts/round2/shift4.py && echo COMPILE_OK
grep -n "^import time" scripts/round2/round2_recovery.py
