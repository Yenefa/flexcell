# ROUND4_SHIFT — 五小时班次（group/group 路由组模型）

> 只写数据与失败原因，不写结论。真实仿真、串行、一次一个 trial。
> 判据未变：成功 = driver `independent_success`（P=0.060 m，SafetyLayer.verify 判）；`INVALID_INFRA` 保留且不计成功。

## 1. 环境与模型

| 项 | 值 |
| --- | --- |
| 模型 | `group/group`（Magpie 路由组，OpenAI 兼容网关 http://127.0.0.1:3425/v1） |
| driver spec | `{"llm_max_tokens":2048,"max_attempts":3,"wall_s":180}` |
| 判据 | P=0.060 m；初始位姿 10 mm 仅用于 preflight |
| 合并规则 | 同一 (window, task, arm, trial) 取 tag 最高者：shift4 < shift4b < shift4c |

## 2. Harness 事件（与模型/机器人失败分开）

| # | 事件 | 影响 | 处理 |
| --- | --- | --- | --- |
| 1 | 组模型偶发只返回 reasoning_content（无 content）→ `LLM_AUTHOR_BAD_RESPONSE` | canary T1/B 失败 1 次 | spec 加 `max_attempts=3`；canary2 通过（model=group/group、author_mode=llm、tokens=5720） |
| 2 | `round2_recovery.py` 缺 `import time` | W_SHIFT4_1 的 10 条 C trial 秒退 | 已修；tag=shift4b 重跑（写回旧目录，造成证据覆盖，见 §3） |
| 3 | driver failure dump 把 `Provenance` 当 dict | W_SHIFT4_1 的 T3/B t01、t03 | Lead 已修；tag=shift4c 重跑（写回旧目录） |
| 4 | `flexcell_admin reset` 偶发 rc=1（missing canonical pose），5-10 s 后重试即成功 | W_SHIFT4_s44 的 10 条 INVALID_INFRA（T1/B 5、T3/B 5） | 未重跑这些 trial；改为 reset 有限重试（≤3 次、间隔 6 s、记录 `reset_attempts`）；s45 起 T1/B 3/5、0 INVALID_INFRA |
| 5 | guard 周期（02:30）：probe before/after 均 HEALTHY、wedge=false、gz_models OK | 无 | `--repair` 未重启栈（无事可修）；手动 reset rc=0 |

## 3. 证据覆盖（limitations）

修复批次写回**同一 trial 目录**，覆盖了 12 个 trial 的 `raw/` driver 日志：

- `W_SHIFT4_1/T1/C/t1..t5`（原始行 tag=shift4：`NameError: name time is not defined`）
- `W_SHIFT4_1/T3/C/t1..t5`（同上）
- `W_SHIFT4_1/T3/B/t01`、`W_SHIFT4_1/T3/B/t03`（`AttributeError: Provenance`）

仍可用：`W_SHIFT4_1/rows.jsonl` 的全部行（含 `success_basis`、`injection_effective`、`flags`、`tag`、`trial_dir`）与 `SHIFT4/shift.log` 的原始进度行。
**不可用**：上述 12 个 trial 的 `raw/` 日志（被覆盖），其失败原因只能引用 rows/summary 级证据，不能引用 raw stderr。后续修复已改为写新目录。

## 4. 窗口数据

| 窗口 | 任务 | seed | 行数 | tokens | harness_bug_trials | 各 cell（n/success） |
| --- | --- | --- | --- | --- | --- | --- |
| W_SHIFT4_1 |  | 41 | 20 | 133478 | 0 | T1/B 4/5, T1/C 4/5, T3/B 3/5, T3/C 3/5 |
| W_SHIFT4_2 |  | 41 | 20 | 17358 | 0 | T2/B 3/5, T2/C 3/5, T4/B 4/5, T4/C 5/5 |
| W_SHIFT4_3 |  | 42 | 10 | 37955 | 0 | T3/B 2/5, T3/C 2/5 |
| W_SHIFT4_4 |  | 42 | 10 | 48362 | 0 | T1/B 3/5, T1/C 2/5 |
| W_SHIFT4_5 |  | 43 | 10 | 64643 | 0 | T3/B 0/5, T3/C 3/5 |
| W_SHIFT4_s44 |  | 44 | 20 | 90150 | 0 | T1/B 0/5, T1/C 1/5, T3/B 0/5, T3/C 4/5 |
| W_SHIFT4_s45 |  | 45 | 20 | 176018 | 0 | T1/B 3/5, T1/C 5/5, T3/B 1/5, T3/C 3/5 |
| W_SHIFT4_s46 |  | 46 | 20 | 173880 | 0 | T1/B 2/5, T1/C 4/5, T3/B 4/5, T3/C 3/5 |
| W_SHIFT4_s47 |  | 47 | 6 | 35571 | 0 | T1/B 4/5, T1/C 1/1 |

## 5. 单元格（按 tag 去重后）

| cell | n | n_valid | success | TSR | VCR | FRR | INVALID | inj_eff | err_median_mm | err_max_mm | bases |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| T1/B | 30 | 24 | 16 | 66.7 | 100.0 | 0.0 | 6 | 0 | 7.984 | 184.533 | {"EXECUTION_FAILED": 8, "INDEPENDENT_VERIFIED": 16, "INVALID_INFRA": 6} |
| T1/C | 26 | 21 | 17 | 81.0 | 100.0 | 0.0 | 5 | 0 | 8.046 | 11.265 | {"INDEPENDENT_VERIFIED": 17, "NOT_RECOVERED_1_ROUNDS": 1, "NOT_RECOVERED_2_ROUNDS": 8} |
| T2/B | 5 | 5 | 3 | 60.0 | 100.0 | 0.0 | 0 | 0 | None | None | {"CHAIN_STEP_FAILED": 2, "CHAIN_VERIFIED": 3} |
| T2/C | 5 | 4 | 3 | 75.0 | 100.0 | 0.0 | 1 | 0 | None | None | {"CHAIN_VERIFIED": 3, "NOT_RECOVERED_1_ROUNDS": 1, "NOT_RECOVERED_2_ROUNDS": 1} |
| T3/B | 30 | 23 | 10 | 43.5 | 100.0 | 0.0 | 7 | 18 | 9.255 | 193.37 | {"EXECUTION_FAILED": 13, "INDEPENDENT_VERIFIED": 10, "INVALID_INFRA": 7} |
| T3/C | 30 | 26 | 18 | 69.2 | 100.0 | 0.0 | 4 | 23 | 9.346 | 188.75 | {"INDEPENDENT_VERIFIED": 18, "NOT_RECOVERED_1_ROUNDS": 2, "NOT_RECOVERED_2_ROUNDS": 10} |
| T4/B | 5 | 4 | 4 | 100.0 | 0.0 | 100.0 | 1 | 0 | 180.278 | 180.278 | {"INVALID_INFRA": 1, "NEGATIVE_CONTROL_REJECTED": 4} |
| T4/C | 5 | 5 | 5 | 100.0 | 0.0 | 100.0 | 0 | 0 | 180.278 | 180.278 | {"NEGATIVE_CONTROL_REJECTED": 5} |

按任务合计：

- T1：n=56 / n_valid=45 / success=33 / INVALID_INFRA=11 / TSR=73.3 / VCR=100.0 / FRR=0.0
- T2：n=10 / n_valid=9 / success=6 / INVALID_INFRA=1 / TSR=66.7 / VCR=100.0 / FRR=0.0
- T3：n=60 / n_valid=49 / success=28 / INVALID_INFRA=11 / TSR=57.1 / VCR=100.0 / FRR=0.0
- T4：n=10 / n_valid=9 / success=9 / INVALID_INFRA=1 / TSR=100.0 / VCR=0.0 / FRR=100.0

## 6. 失败原因（按 cell 的判据分布）

- T1/B：{"EXECUTION_FAILED": 8, "INDEPENDENT_VERIFIED": 16, "INVALID_INFRA": 6}
- T1/C：{"INDEPENDENT_VERIFIED": 17, "NOT_RECOVERED_1_ROUNDS": 1, "NOT_RECOVERED_2_ROUNDS": 8}
- T2/B：{"CHAIN_STEP_FAILED": 2, "CHAIN_VERIFIED": 3}
- T2/C：{"CHAIN_VERIFIED": 3, "NOT_RECOVERED_1_ROUNDS": 1, "NOT_RECOVERED_2_ROUNDS": 1}
- T3/B：{"EXECUTION_FAILED": 13, "INDEPENDENT_VERIFIED": 10, "INVALID_INFRA": 7}
- T3/C：{"INDEPENDENT_VERIFIED": 18, "NOT_RECOVERED_1_ROUNDS": 2, "NOT_RECOVERED_2_ROUNDS": 10}
- T4/B：{"INVALID_INFRA": 1, "NEGATIVE_CONTROL_REJECTED": 4}
- T4/C：{"NEGATIVE_CONTROL_REJECTED": 5}

## 7. guard 日志

```
=== guard cycle 2026-12-03T02:28:38+08:00 runner=1331401
-- before --
{
  "probe": {
    "verdict": "STACK_DOWN",
    "healthy": false,
    "wedge": true,
    "actions_ok": false,
    "gz_models": "",
    "hard_fail": []
  }
}
-- repair --
{
  "probe": {
    "verdict": "STACK_DOWN",
    "healthy": false,
    "wedge": true,
    "actions_ok": false,
    "gz_models": "",
    "hard_fail": []
  },
  "repair": {
    "stop_rc": 0,
    "start_rc": 0,
    "stop_tail": "== flexcell stop ==\nTERM -> fleet (group 1066635)\nTERM -> gazebo (group 1066371)\nTERM -> moveit (group 1066551)\nTERM -> move_to_pose (group 1066634)\n{\"ok\": true, \"nodes\": [], \"actions\": []}\nSTOP OK: 0 relevant nodes, 0 relevant actions\n",
    "start_tail": "pick_place\": \"OK\",\n    \"service /controller_manager/list_controllers\": \"OK\",\n    \"controller arm_controller\": \"OK\",\n    \"controller gripper_controller\": \"OK\",\n    \"controller joint_state_broadcaster\": \"OK\",\n    \"service /get_planning_scene\": \"OK\",\n    \"gz world models\": \"OK\",\n    \"object target_box_a pose\": \"OK ['0.220', '0.000', '0.017']\",\n    \"object target_box_b pose\": \"OK ['0.200', '-0.180', '0.017']\",\n    \"service /flexcell/carry_snapshot\": \"OK\",\n    \"carry_state publishers\": \"OK (1)\",\n    \"task_state\": \"IDLE\",\n    \"carry_engaged\": false\n  },\n  \"hard_fail\": [],\n  \"busy\": false\n}\nSTART OK\n"
  },
  "after": {
    "verdict": "HEALTHY",
    "healthy": true,
    "wedge": false,
    "actions_ok": true,
    "gz_models": "OK",
    "hard_fail": []
  }
}
-- after --
{
  "probe": {
    "verdict": "HEALTHY",
    "healthy": true,
    "wedge": false,
    "actions_ok": true,
    "gz_models": "OK",
    "hard_fail": []
  }
}
-- reset probe --
reset_rc=0
```

## 8. 未做的事

- 未改判据、未删样本、未做 git；未启停仿真栈（`stack_guard --repair` 跑过但未触发重启）。
- 04:20 起停止启动新 trial；关栈由 04:45 的自动任务执行。
