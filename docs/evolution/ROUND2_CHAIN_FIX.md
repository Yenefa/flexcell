# ROUND2_CHAIN_FIX — T2 链式判据修复 + 单变量消融（sim-runner）

> 范围：离线修复与离线验证。本轮**没有启停仿真栈、没有跑真实动作、没有 git 操作**。
> 真实运行由 Lead 在 GO 后调度；本文所有数字若非标注 REAL 均为 `SYNTHETIC_DRY_RUN_NO_EVIDENCE`。

## 1. 缺陷：T2 链式 B/C 全 INVALID_INFRA 的原因

真实窗口 `W_R2WIN2` 里 T2/B、T2/C 全部 `INVALID_INFRA`。原始证据（保留，未删）：

```
artifacts/round2/W_R2WIN2/T2/B/t03/trial.json
  "reasons": ["object_at_frozen_initial_pose"]        <- 只有这一条
artifacts/round2/W_R2WIN2/T2/B/t02/step2/preflight.json
  "checks": {"object_at_frozen_initial_pose": false, "target_not_already_satisfied": true, ...}
  "observed": {"distance_to_zone_centre_m": 0.009693}  <- 第二步物体已被第一步挪动
```

根因：`scripts/evo_lead/live_program_run.py::preflight()` 是**单 episode 的入场闸门**，
它要求“目标物体还在冻结初始位姿 ≤10 mm”。这条要求对**链首**成立，对**第二步**不成立：
第一步已经把机械臂开过工作区，第二步的物体被碰移 ~12 mm 是完全合法的物理结果。
把 episode 闸门复用到链的每一步，等于用一个与任务无关的几何约束否决整个试验。

**这是实验设计错误，不是机器人失败。** 因此：

- 它不能算作 T2 的能力证据（不能写进 TSR 分母的成功/失败）；
- 修复前 T2/B、T2/C 记为 **PENDING**，与 T2/A 不构成配对；
- 修复后重跑的行要用新的 tag（`rerun3`）写入，旧行保留在 `rows.jsonl` 供审计，
  汇总时按 `tag` 优先级取最新（`main < rerun < rerun2 < rerun3`）。

## 2. 修复：`preflight_chain_step`（scripts/round2/round2_lib.py）

链首仍然走 driver 原闸门（`reset_world()` + `preflight()`，含 canonical ≤10 mm、
`reset_verified`、`non_trivial_margin` 等 8 项，一字未改）。**仅第 2 步及以后**改用：

| 检查 | 含义 | 失败含义 |
| --- | --- | --- |
| `step_index_valid` | `step_index >= 2` | 第 1 步必须用 driver 闸门 |
| `object_available` | 本步物体可见且可用 | 物体丢失/不可用 |
| `target_not_already_satisfied` | 到本步 zone 中心水平距离 > tolerance (0.06 m) | 目标已满足（链已无意义） |
| `object_outside_zone_body` | 距离 ≥ tolerance + 物体半对角 (0.08475 m) | 物体压在 zone 上 |
| `world_fresh` | 快照 age ≤ 1.0 s | 观测过期 |
| `revision_advanced` | `world.revision > previous_revision` | 没有产生新观测（拿到旧样本） |
| `safety_admitted` | `SafetyLayer.admit()` 同时允许本步 pick 与 place | 安全层拒绝本步 |

**记录但不再作为闸门**：`displacement_m` / `displacement_xy_m`（相对冻结初始位姿的位移）。
链中物体被挪动是可接受的，但必须留证据，不能静默忽略。返回体还带
`criteria: "chain_step"`、`previous_revision`、`safety_admission[]`、`observed`（位姿/rev/age）。

接线位置：`round2_trial.run_chain_inprocess()` —— `index == 1` 用 driver 闸门并记录
`chain_start_revision` / `chain_start_positions`；`index >= 2` 用本函数；
`trial.json.step_criteria[]` 记录每步的 criteria/verdict/displacement。

### 2.1 离线单测（FakeWorld + 真 SafetyLayer，无 ROS）

`scripts/round2/test_chain_step.py`（pytest 可跑，也可直接 `python3`）：

- `test_displacement_12mm_allowed` — 12 mm 位移必须 **VALID**，且 `displacement_m≈0.012` 被记录；
- `test_object_missing_rejected` — 物体消失 → INVALID（`object_available`）；
- `test_target_already_satisfied_rejected` — 物体已在 zone 中心 → INVALID（`target_not_already_satisfied`、`object_outside_zone_body`）；
- `test_stale_snapshot_rejected` — 快照 age=3 s → INVALID（`world_fresh`）；
- `test_revision_not_advanced_rejected` — revision 未前进 → INVALID（`revision_advanced`）；
- `test_safety_rejection_blocks_step` — 安全层拒绝 → INVALID（`safety_admitted`，fail-closed）；
- `test_step1_must_use_driver_gate` — 第 1 步不得走这个闸门（`step_index_valid`）。

```bash
cd /home/ros/agentic_workcell_ws
PYTHONPATH=src/flexcell python3 scripts/round2/test_chain_step.py
# 当前：tests: 7, failed: 0  ->  VERDICT CHAIN_STEP_TESTS_PASS
```

### 2.2 T2 B/C 重跑命令（等 Lead GO，一次一个 trial，串行）

```bash
cd /home/ros/agentic_workcell_ws
source setup/104_mainline_env.sh
export PYTHONPATH=src/flexcell:$PYTHONPATH

# 臂 B（单次 driver 语义，但链式走 in-process 链）
for t in 1 2 3 4 5; do
  python3 scripts/round2/round2_trial.py --arm B --task T2 --trial $t --seed 21 \
    --out artifacts/round2/W_R2WIN2 --author llm --spec '{"llm_max_tokens":2048}' \
    --timeout 300 --tag rerun3
done

# 臂 C（链 + 修复闭环）
for t in 1 2 3 4 5; do
  python3 scripts/round2/round2_recovery.py --task T2 --arm C --trial $t --seed 21 --llm \
    --out artifacts/round2/W_R2WIN2/loops/T2_t${t}_rerun3 --window-out artifacts/round2/W_R2WIN2 \
    --max-repairs 1 --tag rerun3
done

# 重新汇总（tag 优先级会自动取 rerun3）
PYTHONPATH=src/flexcell python3 scripts/round2/final_summary.py \
  artifacts/round2/W_R2WIN2 artifacts/round2/FINAL_SUMMARY.json
```

预计：B 5×~40 s ≈ 3.5 min；C 5×~80 s ≈ 7 min；共 ~11 min（reset ≈21 s/次为主）。
判据不变：success = driver `independent_success`（P=0.060 m，SafetyLayer.verify 判）。

## 3. 单变量消融：scripts/round2/ablation_single_variable.py

固定：`seed=21`、任务 T3（target_box_a → zone_1，`pick_failure_once`）、`--author template`
（**排除 LLM 变量**）、同一栈/几何/判据。变量只有一个：重试预算与是否允许修复闭环改它。

| 条件 | 起始 spec | 演化 | 语义 |
| --- | --- | --- | --- |
| `no_retry` | `retries=1` | 无 | 第一次抓取失败即结束 |
| `predefined_retry` | `retries=2` | 无 | 额外尝试在失败前就写进 spec |
| `evolution_repair` | `retries=1` | `flexcell_evolution.loop` | 失败后诊断 → propose 把 `retry_budget/retries` 改到 2 → 重跑 |

关键性质：**(b) 与 (c) 的最终程序字节相同**（模板只读 `spec["retries"]`；propose 的补丁同时写
`retry_budget` 与 `retries`）。dry-run 实测最终程序 hash 均为
`c6ca1e5756a5d1bc1040ae6445943e260649d9c48bcfd1b93f2186554f4a4ba3`。
因此 (b) 与 (c) 的**成功率差异不可能来自程序质量**；若两者相等，机器判定为
`EVOLUTION_ADVANTAGE_NOT_DEMONSTRATED`（不做跨任务时间比较）。

### 3.1 输出（trial 级 JSONL）

`<out>/ablation_trials.jsonl` 每行：`condition, trial, seed, spec_initial, spec_final, spec_diff,
program_sha256_{initial,final}, program_unchanged, rounds[]（spec/outcome/independent_success）,
repair{attempted,applied,rounds_used,recovered,proposals,diagnoses}, outcome, independent_success,
injection{...sealed...}, qualification`。汇总：`ablation_summary[_dry].json`。

### 3.2 离线自检（**SYNTHETIC，不是证据**）

```bash
PYTHONPATH=src/flexcell python3 scripts/round2/ablation_single_variable.py --plan
PYTHONPATH=src/flexcell python3 scripts/round2/ablation_single_variable.py --dry-run \
  --out artifacts/round2/ABLATION_DRYRUN
```

| 条件 | n | success | repaired |
| --- | --- | --- | --- |
| no_retry | 5 | 0 | 0 |
| predefined_retry | 5 | 5 | 0 |
| evolution_repair | 5 | 5 | 5 |

`verdict = EVOLUTION_ADVANTAGE_NOT_DEMONSTRATED`，`predefined_and_evolution_final_program_identical=true`。
（FakeBackend 的第一次 pick 注入失败，真 SafetyLayer 判后置条件；只证明流水线能区分三种条件。）

### 3.3 真实运行（等 GO）

```bash
cd /home/ros/agentic_workcell_ws && source setup/104_mainline_env.sh
export PYTHONPATH=src/flexcell:$PYTHONPATH
python3 scripts/round2/ablation_single_variable.py --out artifacts/round2/ABLATION_W1
```

矩阵：3 条件 × 5 trial = **15 格**；预计 **~12.7 min**（no_retry 2.8 + predefined 3.3 + evolution 6.5，±30%）。
注入请求 id 已固化：trial1 `49f358ef4b9a4728`、t2 `f72c42510c68e763`、t3 `bd7dc01688c3b107`、
t4 `1ffb82a2f5461463`、t5 `4a67ebf60d978852`（`sha256(seed,task,trial,kind)`）。

## 4. 本次修复顺带修掉的一处判据漂移（必须记录）

`round2_trial._assemble_episode()`（链式/in-process 路径）此前复用的是**旧版**完成判据
`all(motion.verified)`。driver v2 已改成"**最后一个** motion 调用 verified"（一次失败后重试成功仍算完成）。
两者在带重试的 trial 上会给出不同结论（dry-run 里 `predefined_retry` 会从 5/5 变成 0/5）。
现已统一为 `_driver_independent_success()`（逐字对齐 driver v2），链式与 literal-source 两条路径都调用它。
真实窗口里 T2/B、T2/C 因 preflight 拒绝未走到该判据，故**不影响已产出的 W_R2WIN2 数据**；
但重跑前必须保持这个统一，否则 (b)(c) 的差异会变成判据 bug。

## 5. 未做的事

- 没有启停仿真栈、没有跑真实动作（本文 §3.2 全部是 FakeBackend）；
- 没有改 `scripts/evo_lead/live_program_run.py` 或 `flexcell_evolution`/`flexcell_safety`（只调用）；
- 没有删除任何失败样本；T2 的 INVALID_INFRA 行仍在 `rows.jsonl`；
- 没有做 git 操作。
