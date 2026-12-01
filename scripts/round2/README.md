# scripts/round2 — round-2 experiment harness (owner: sim-runner)

Everything here wraps the lead's driver; none of it replaces it.

| file | role |
| --- | --- |
| `round2_tasks.json` | frozen task registry T1..T4 (data; the runner never invents a task) |
| `round2_lib.py` | registry/fingerprint, injection arm+clear+seal, ground-truth judge, pair index |
| `round2_trial.py` | ONE trial: `--arm A|B|C --task T1..T4 --trial N --seed S --out DIR` (+ `--dry-run`) |
| `round2_matrix.py` | paired matrix plan + offline self-check over every cell (`--plan` / `--dry-run`) |
| `round2_recovery.py` | arm C closed loop: inject -> diagnose -> repair -> rerun -> judge -> regression -> retain/rollback |
| `programs/t4_observe_only.py` | T4 negative control: observe only, claim completion |

## How each arm runs

* **B / C (plain episode)** — `round2_trial.py` runs `scripts/evo_lead/live_program_run.py`
  as a subprocess (the only B/C executor) and reads its
  `task_definition.json`, `preflight.json`, `episode_*.json`, `summary.json`.
* **C (closed loop)** — `round2_recovery.py --arm C` wraps `round2_trial.py` rounds and adds
  `flexcell_evolution.diagnose/propose/retain`. Repair classes come from hashes, not labels.
* **A** — the shipped FSM through `src/flexcell/flexcell_skills/test/w1_client.py`, gated by
  the driver's own `reset_world()` and `preflight()` (imported, not copied) plus a
  `SafetyLayer.admit()` mirror of the planned motions. The FSM has no safety seam, so
  `trial.json` records `enforcement_gap`.
* **T2 (chain)** — the driver runs one object+zone per process and treats `--no-reset` as
  INVALID, so the chain runs in-process with the driver's own functions, ONE verified reset,
  and `reset_scope=chain_start` recorded.
* **T4** — a literal observe-only program (the driver has no `--source-file` yet), run
  through the driver's modules with its completion rule; the manifest says so.

## Commands

    # offline, no ROS, no motion: plan + 35-check self test, writes SYNTHETIC artifacts
    PYTHONPATH=src/flexcell python3 scripts/round2/round2_matrix.py         --dry-run --trials 1 --seeds 21 --out artifacts/round2/DRYRUN_manual

    # recovery loop self test (diagnose/propose/classify), no ROS
    PYTHONPATH=src/flexcell python3 scripts/round2/round2_recovery.py         --dry-run --out artifacts/round2/RECOVERY_DRYRUN

    # a real window (needs the stack + the lead's GO); one trial at a time
    PYTHONPATH=src/flexcell python3 scripts/round2/round2_trial.py         --arm C --task T1 --trial 1 --seed 21 --out artifacts/round2/W_<stamp>

Per-trial artifacts: `task_definition.json`, `preflight.json`, `episode_*.json`,
`summary.json`, `verdict.json`, `trial.json`, `injection.json` (when a fault is declared),
`admission_mirror.json` (arm A) and `raw/` (stdout, stderr, cmdline). Window level:
`window.json`, `rows.jsonl` (one row per trial), `pairs.json` (grouped by pair_id).

## Qualification labels

`REAL_WINDOW` — a live stack episode. `SYNTHETIC_DRY_RUN_NO_EVIDENCE` — offline
FakeBackend proof: never pooled with real data, never quoted as a result.
