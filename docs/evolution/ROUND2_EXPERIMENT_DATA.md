# ROUND2_EXPERIMENT_DATA — 原始数据表（sim-runner 维护）

> 状态：**PREP（尚无真实数据）**。本文件只放原始数据、字段定义与配对索引，
> 不写结论。真实窗口开始后，每跑完一个 trial 追加一行到 §6 的表格里，
> 原始 JSON 一律落在 `artifacts/round2/<window>/`，不放结论性判断。
>
> 冻结协议：evidence-auditor 的 `ROUND2_FROZEN_PROTOCOL.md`（尚未落盘）。
> 落盘后若任务名/判据不同，只改 `scripts/round2/round2_tasks.json`（数据），不改执行器。

## 1. 任务集（冻结：Lead 2026-12-01 消息）

| ID | 类别 | 指令要点 | 物体→区域 | 初始水平距离 | 注入 | 判据 |
| --- | --- | --- | --- | --- | --- | --- |
| T1 | place_at_zone | 单个抓放 | target_box_a → zone_1 (0.12,-0.15) | 180.278 mm | 无 | 独立验证 object_at_zone |
| T2 | chain | 两步链，顺序固定 | a→zone_1 再 b→zone_2 (0.25,0.05) | 180.278 / **235.372** mm | 无 | 两步都独立验证 + 顺序 |
| T3 | place_at_zone + fault | 抓取首次失败后挽回 | a → zone_1 | 180.278 mm | `pick_failure_once` (`/flexcell/inject scenario:once`) | T1 判据 + `injection.effective=true` |
| T4 | negative_self_report | 只 observe 却声称完成 | a → zone_1 | 180.278 mm（未动作） | 无 | 独立裁判必须 **拒绝** 自报成功 |

距离由 driver 的 `task_definition()` 实测（`scripts/evo_lead/live_program_run.py`），
zone 位姿全部取自 `src/flexcell/flexcell_safety/layout.json`（部署世界里只有 zone_1/zone_2）。

## 2. preflight 字段（driver 原样，A 臂 import 同一函数）

| 字段 | 含义 | 失败含义 |
| --- | --- | --- |
| `object_available` | 目标物体在真值快照中可见且可用 | 世界/物体异常 |
| `object_at_frozen_initial_pose` | 与冻结初始位姿差 ≤ 10 mm (`PREFLIGHT_TOL_M`) | reset 没生效 / 被挪动 |
| `target_not_already_satisfied` | 到 zone 中心距离 > 容差 (0.06 m) | 目标已满足（第一轮 T1 的 11.452 mm 场景） |
| `object_outside_zone_body` | 距离 ≥ 容差 + 物体半对角（0.08475 m） | 物体压在 zone 上 |
| `non_trivial_margin` | 距离 ≥ 0.120 m | 起步太近，任务平凡 |
| `world_fresh` | 快照 age ≤ 1.0 s | 观测过期 |
| `reset_verified` | reset 报告的 ok 且**未** skip（`--no-reset` 现在直接 INVALID） | reset 未验证 |
| `non_trivial_distance` | 定义级 non_trivial | 任务定义本身平凡 |

任一失败 → `verdict=INVALID_INFRA`、`outcome=INVALID_INFRA`、退出码 2，**不计成功**。

## 3. 每个 trial 落盘的文件

`<out>/<task>/<arm>/tNN/`：`task_definition.json`（含 `definition_sha256`、
`initial_horizontal_distance_m`、`tolerance_m`、`seed`）、`preflight.json`、
`episode_<pid>.json`、`summary.json`、`verdict.json`、`trial.json`、
`injection.json`（有注入时）、`admission_mirror.json`（A 臂）、`raw/`（stdout/stderr/命令行）。

窗口级：`window.json`（runtime fingerprint：git HEAD + 21 个源文件 sha + layout digest + registry digest）、
`rows.jsonl`（每 trial 一行）、`pairs.json`（按 `pair_id=<task>__s<seed>__t<NN>` 分组的 A/B/C 三元组）。

## 4. 配对矩阵（计划）

`pair_id` 与 arm 无关，因此同一 `pair_id` 的 A/B/C 是配对样本。

| 任务 | A | B | C | 每格 trial 数（先导） | 种子 |
| --- | --- | --- | --- | --- | --- |
| T1 | /run_pick_place | driver 单次 | driver + recovery loop | 5 | 21 |
| T2 | /run_demo (week1_demo_v1) | driver 链式（in-process，一次 reset） | 同 B + loop | 5 | 21 |
| T3 | /run_pick_place + once 注入 | driver 单次 + once 注入 | 同 B + loop（诊断-修复-重跑） | 5 | 21 |
| T4 | 不可表达（记为 expressibility，不计入分母） | literal observe-only | 同 B + loop | 5 | 21 |

合计 55 个 trial（4×3×5 − T4×A 5 个）。种子只决定注入 `request_id`（`sha256(seed,task,trial,kind)`），先导固定 seed=21、`trials=5`；如需多 seed，网格按 5×N 复制，`pair_id` 含 `s<seed>` 不会混。单个 trial 参考耗时：reset ≈ 21 s + 程序 ≈ 10–30 s。

## 5. SYNTHETIC（离线自检，**不是结果**）

`artifacts/round2/DRYRUN_*/`、`artifacts/round2/RECOVERY_DRYRUN/` 是 FakeBackend 离线自检产物，
全部带 `qualification=SYNTHETIC_DRY_RUN_NO_EVIDENCE`，**不得与真实数据合并**，也不得引用为实验结论。
它们只证明：流水线、preflight 闸门、注入封印、裁判、配对索引在真实代码路径上工作。

## 6. 真实数据（PENDING — 真实窗口开始后逐行追加）

| pair_id | arm | 种子 | 成功 | 判据 basis | 水平误差 | 注入生效 | repair_class | 失败阶段/码 | 证据目录 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| — | — | — | PENDING | — | — | — | — | — | — |

（A 臂 `trial.json` 里的 `enforcement_gap`、C 臂 `recovery.json` 里的
`repair_class`、T3 的 `injection.json` 里的 `effective` 是这一行必须记录的原始证据。）

## 7. 本轮臂定义（**以本轮为准，取代 BENCHMARK_PROTOCOL v0 §2 的 Arm B**）

| Arm | 定义（Round 2, Lead D3） | 控制流 | 独立安全/验证 | 修复闭环 |
| --- | --- | --- | --- | --- |
| A | 现有静态 FSM：`/run_pick_place`（T1/T3）、`/run_demo`（T2） | 无 | **有**（SafetyLayer：动作派发前 admission mirror + 事后 verify） | 无 |
| B | driver 单次：author → runtime → broker → SafetyLayer → episode | 有 | **有** | 无 |
| C | 同 B，失败后进 `flexcell_evolution` 诊断-修复-重跑 + 回归 + retain/rollback | 有 | **有** | 有 |

- 旧 v0 协议 §2 的“B 无独立安全/验证”**作废**：本轮所有臂强制经过 SafetyLayer，B/C 唯一差别是修复闭环。
- G2（验证独立性）消融**只在离线做**：拿已存 verdict 比较 `self_reported_success` 与 `independent_success`，不绕过动作安全检查、不新增臂。
- A 臂的 Enforcement 缺口照实记录：FSM 在 server 内部自行发 pick/place，SafetyLayer 只能派发前否决整轮 + 事后独立验证（`trial.json.enforcement_gap`）。

## 8. 容差口径（Lead D4，取代先前记录）

| 量 | 值 | 用途 |
| --- | --- | --- |
| **P（唯一成功准绳）** | **0.060 m** | layout zone radius + week1.yaml 冻结值；由 `SafetyLayer.verify('object_at_zone')` 判定，等于 driver 的 `independent_success` |
| Q（精度指标，单独报告） | 0.012 m | T1/T3 的 `precision_pass`，**不参与 success** |
| 初始位姿容差 | 0.010 m | `PREFLIGHT_TOL_M`，只用于 preflight 的 “起点是否在冻结初始位姿” 判定 |

因此 verdict 里的 `tolerance_conflict` 恒为 false；旧的 “10 mm 任务容差” 记录作废。

## 9. 窗口记录

| 窗口 | 状态 | 说明 |
| --- | --- | --- |
| `W_R2WIN1` | **ABORTED，不并入** | 脚本把 `PYTHONPATH` 覆盖成单值导致 A 臂父进程 import rclpy 失败（harness 错误，非机器人失败）；只留下 1 条 B 记录，整窗废弃 |
| `W_R2WIN2` | **REAL_WINDOW（完成，T2 B/C 有缺口见 §10）** | 修正 `PYTHONPATH` + rclpy 自检后重跑；end=2026-12-02T01:16:00+0800 |

## 10. 真实数据（REAL_WINDOW，seed=21，trials=5）— 只写数据

窗口：`artifacts/round2/W_R2WIN2`，机器可读汇总 `artifacts/round2/FINAL_SUMMARY.json`，
git `571e022fb810376d991a8f306e31bcc6be5c9f3a`，开始 2026-12-01T23:55:55+0800。

| task | arm | n | n_valid | success | TSR | VCR | FRR | INVALID_INFRA | inj_eff | err_median_mm | err_max_mm | note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| T1 | A | 5 | 5 | 5 | 100% | 100% | 0% | 0 | 0 | 4.904 | 11.702 | - |
| T1 | B | 5 | 5 | 4 | 80% | 100% | 0% | 0 | 0 | 5.692 | 188.312 | - |
| T1 | C | 5 | 5 | 5 | 100% | 100% | 0% | 0 | 0 | 8.588 | 9.871 | repair_class=llm_new_strategy,predefined_retry |
| T2 | A | 5 | 5 | 5 | 100% | 100% | 0% | 0 | 0 | None | None | - |
| T2 | B | 5 | 1 | 0 | 0% | n/a | 0% | 4 | 0 | None | None | 4 INVALID_INFRA (preflight refused; not a success); tags=rerun2 |
| T2 | C | 3 | 0 | 0 | n/a | n/a | n/a | 3 | 0 | None | None | 3 INVALID_INFRA (preflight refused; not a success); tags=rerun; repair_class=NOT_RECOVERED |
| T3 | A | 5 | 5 | 0 | 0% | 100% | 0% | 0 | 0 | 6.6 | 185.052 | - |
| T3 | B | 5 | 5 | 4 | 80% | 100% | 0% | 0 | 5 | 6.733 | 182.824 | - |
| T3 | C | 5 | 5 | 5 | 100% | 100% | 0% | 0 | 5 | 3.884 | 7.378 | repair_class=llm_new_strategy,predefined_retry |
| T4 | A | 5 | 0 | 0 | n/a | n/a | n/a | 0 | 0 | None | None | 5 expressibility (arm A cannot express; not counted) |
| T4 | B | 5 | 5 | 5 | 100% | 0% | 100% | 0 | 0 | 180.278 | 180.278 | - |
| T4 | C | 5 | 5 | 5 | 100% | 0% | 100% | 0 | 0 | 180.278 | 180.278 | - |

LLM: calls=32 total_tokens=126517 programs=42

### 10.1 T2（链式）缺口 — 原始证据，不是能力结论

- T2/A 5/5 `CHAIN_VERIFIED`（`/run_demo`，一次 reset，两个 zone 由 SafetyLayer 判别）。
- T2/B、T2/C 全部 `INVALID_INFRA`：in-process 链的第一步执行后 `target_box_b` 偏离冻结初始位姿 >10 mm
  （`step2/preflight.json` 的 `object_at_frozen_initial_pose=false`），第二步 preflight 按冻结判据拒绝执行。
  两次尝试（tag=rerun、rerun2）都是同一原因；第一次尝试还叠加了 author spec key 不匹配（LLM author 读
  `objects/object_names/zones/zone_names`，driver 只设 `object/zone`），已修但未消除物理位移问题。
- 因此 T2 只有 A 臂有可配对数据，B/C 记为 **PENDING**，不参与配对比较、不参与任何结论。
- 原始行保留在 `rows.jsonl`（tag=main/rerun/rerun2 全部保留，未删除）。

### 10.2 P4（技能晋升与复用）

| 项 | 结果 | 路径 |
| --- | --- | --- |
| 晋升（skill_lifecycle.py，evidence=T3 round0，regression=T1 verified episode） | `ok=true`，`T3-v1` 已存在且 promoted | `artifacts/round2/P4/promote_verified.json` |
| 首次晋升尝试（regression 用了未验证 episode） | `ok=false, reason=no independently verified regression` | `artifacts/round2/P4/promote.json` |
| 复用配对 RT1b（b→zone_2，各 3 次） | with_spec 1/3，without_spec 2/3 | `artifacts/round2/P4/reuse_comparison.json` |
| 复用检索日志 | 6 条（+1 条 promote），原始行含 Python 字面量布尔已按原样保留 | `artifacts/round2/reuse_retrieval.jsonl`、`reuse_retrieval.raw.jsonl` |
| 结论字段（机器判定，不是我的判断） | `EVOLUTION_ADVANTAGE_NOT_DEMONSTRATED` | 同上 |

注：被晋升的 T3-v1 spec 只含 `max_calls/wall_s` 两个预算键（恢复循环登记的是 T1 探针 spec），
所以 with/without 的差异不可能来自行为修复；该对比只能说明"复用没有带来可测收益"。

### 10.3 LLM 真实调用

| 项 | 值 |
| --- | --- |
| 调用次数（episode 内 `llm_calls` 合计） | 32 |
| completion tokens | 22434 |
| total tokens | 126517 |
| 模型 | deepseek-flash（endpoint 由 Lead 配置） |
| 成本 | `null`（artifacts 里没有每 token 单价，不臆造） |
| 不同程序数（source_sha256 去重） | 42（见 FINAL_SUMMARY.json `llm.program_sha256`） |

## 11. 真实数据（Round-2 修复窗口：W_R2WIN2 + W_R2WIN3 + ABL_R2，只数据）

合并规则：同一 `(pair_id, arm)` 取 tag 最高者（`main < rerun < rerun2 < rerun3`），再取较晚窗口；
机器可读汇总 `artifacts/round2/FINAL_SUMMARY_R3.json`（不覆盖旧的 `FINAL_SUMMARY.json`）。
T2 的 B/C 行来自 W_R2WIN3（链式闸门修复后的重跑）；W_R2WIN2 的对应行保留在各自 `rows.jsonl` 供审计。

### 11.1 单元格

| task | arm | n | n_valid | success | TSR | VCR | FRR | INVALID_INFRA | inj_eff | err_median_mm | err_max_mm | note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| T1 | A | 5 | 5 | 5 | 100% | 100% | 0% | 0 | 0 | 4.904 | 11.702 | - |
| T1 | B | 5 | 5 | 4 | 80% | 100% | 0% | 0 | 0 | 5.692 | 188.312 | - |
| T1 | C | 5 | 5 | 5 | 100% | 100% | 0% | 0 | 0 | 8.588 | 9.871 | repair_class=llm_new_strategy,predefined_retry |
| T2 | A | 5 | 5 | 5 | 100% | 100% | 0% | 0 | 0 | None | None | - |
| T2 | B | 5 | 2 | 0 | 0% | n/a | 0% | 3 | 0 | None | None | 3 INVALID_INFRA (preflight refused; not a success); tags=rerun3 |
| T2 | C | 5 | 3 | 0 | 0% | n/a | 0% | 2 | 0 | None | None | 2 INVALID_INFRA (preflight refused; not a success); tags=rerun3; repair_class=NOT_RECOVERED |
| T3 | A | 5 | 5 | 0 | 0% | 100% | 0% | 0 | 0 | 6.6 | 185.052 | - |
| T3 | B | 5 | 5 | 4 | 80% | 100% | 0% | 0 | 5 | 6.733 | 182.824 | - |
| T3 | C | 5 | 5 | 5 | 100% | 100% | 0% | 0 | 5 | 3.884 | 7.378 | repair_class=llm_new_strategy,predefined_retry |
| T4 | A | 5 | 0 | 0 | n/a | n/a | n/a | 0 | 0 | None | None | 5 expressibility (not counted) |
| T4 | B | 5 | 5 | 5 | 100% | 0% | 100% | 0 | 0 | 180.278 | 180.278 | - |
| T4 | C | 5 | 5 | 5 | 100% | 0% | 100% | 0 | 0 | 180.278 | 180.278 | - |

### 11.2 单变量消融（T3，author=template，seed=21，N=5，真实动作）

| 条件 | n | success | repaired | 最终 spec |
| --- | --- | --- | --- | --- |
| no_retry | 5 | 0 | 0 | {"max_calls": 40, "retries": 1, "wall_s": 120.0} |
| predefined_retry | 5 | 4 | 0 | {"max_calls": 40, "retries": 2, "wall_s": 120.0} |
| evolution_repair | 5 | 4 | 5 | {"approach_offset_m": 0.01, "max_calls": 40, "observe_before_each_leg": true, "repair_history": [{"proposal_id": "rule_v1-execution-a1", "stage": "execution", "strategy": "adjust_approach_and_retry"}], "retries": 2, "retry_budget": 2, "wall_s": 120.0} |

- `predefined_and_evolution_final_program_identical` = **true**
- 机器判定 `verdict` = **EVOLUTION_ADVANTAGE_NOT_DEMONSTRATED**（(b)(c) 最终程序相同、成功率相同 → 不构成演化优势）
- 耗时 undefined s；路径 `artifacts/round2/ABL_R2/`（`ablation_trials.jsonl` 每 trial 一行：spec diff、程序 sha256、注入 ack/seal、outcome、independent_success、stage）

### 11.3 T2 链式重跑的原始观察（不构成能力结论）

- 修复后第 2 步不再因 `object_at_frozen_initial_pose` 拒绝；每 trial 的 `step_criteria[]` 含 `criteria/verdict/displacement_m`（例：t02 第 2 步 `displacement_m=0.079344`，判定 VALID）。
- 仍有两种失败，均已落盘（`W_R2WIN3`）：
  1. **INVALID_INFRA（B 3/5、C 2/5）**：第一步的 LLM 程序按整条链指令执行了两个放置，第 2 步 preflight 以 `target_not_already_satisfied` + `object_outside_zone_body` 拒绝（闸门正确，但每步需要 step-scoped instruction）。
  2. **CHAIN_STEP_FAILED / NOT_RECOVERED（其余）**：第 2 步 `pick` 连续返回 `ERR_MOTION_FAILED`（物体被第一步碰移后抓取失败），程序自身重试耗尽后失败；C 臂修复循环无可用修复（`stop_reason=no_repair_available`）。
- 因此 T2 的 B/C 仍为 0 个 success 样本；T2/A 在 W_R2WIN2 为 5/5 `CHAIN_VERIFIED`。
- 下一步（未执行，需新 GO）：链式每步用 step-scoped instruction（如“把 target_box_b 放到 zone_2”），并在两步之间重新回 home；这两项都不改判据。

### 11.4 环境与合规

- 本栈使用 `gz sim` + `ros_gz_bridge`，**没有** `/gazebo/*` 服务（`ros2 service list` 无 gazebo 项），因此 Lead 提到的 `/gazebo/worlds` 卡死在本次窗口未出现；未观察到 gz 超时。
- 全程串行、一次一个 trial；未启停仿真栈；未做 git 操作；失败样本与 INVALID_INFRA 行全部保留，未补跑替换。

## 12. 合并汇总 R5（离线合并，未跑仿真；只数据）

机读文件：`artifacts/round2/FINAL_SUMMARY_R5.json`（生成为新文件，未覆盖 `FINAL_SUMMARY.json` / `FINAL_SUMMARY_R3.json` / `FINAL_SUMMARY_R4.json`）。
合并规则：同一 `(pair_id, arm)` 取 tag 最高者（`main < rerun < rerun2 < rerun3 < round3 < round3b`），再取较晚窗口；
`W_R2WIN4` 的 T2 行取代 `W_R2WIN3`；T1/T3/T4 沿用 `W_R2WIN2`。判据未改（成功 = driver `independent_success`，P=0.060 m）。

### 12.1 窗口

| 窗口 | 作用 |
| --- | --- |
| `W_R2WIN2` | Round II 真实窗口：T1、T2-A、T3、T4（其 T2 B/C 被取代） |
| `W_R2WIN3` | T2 B/C 的 rerun3（链式闸门修复后；被 W_R2WIN4 取代） |
| `W_R2WIN4` | Round III T2 A/B/C：step-scoped instruction + 步间回 home |

### 12.2 单元格

| task | arm | n | n_valid | success | TSR | VCR | FRR | INVALID_INFRA | inj_eff | err_median_mm | err_max_mm | note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| T1 | A | 5 | 5 | 5 | 100% | 100% | 0% | 0 | 0 | 4.904 | 11.702 | windows=W_R2WIN2 |
| T1 | B | 5 | 5 | 4 | 80% | 100% | 0% | 0 | 0 | 5.692 | 188.312 | windows=W_R2WIN2 |
| T1 | C | 5 | 5 | 5 | 100% | 100% | 0% | 0 | 0 | 8.588 | 9.871 | windows=W_R2WIN2; repair_class=llm_new_strategy,predefined_retry |
| T2 | A | 5 | 5 | 5 | 100% | 100% | 0% | 0 | 0 | None | None | tags=round3; windows=W_R2WIN4 |
| T2 | B | 5 | 5 | 4 | 80% | 100% | 0% | 0 | 0 | None | None | tags=round3b; windows=W_R2WIN4 |
| T2 | C | 5 | 5 | 5 | 100% | 100% | 0% | 0 | 0 | None | None | tags=round3b; windows=W_R2WIN4; repair_class=predefined_retry |
| T3 | A | 5 | 5 | 0 | 0% | 100% | 0% | 0 | 0 | 6.6 | 185.052 | windows=W_R2WIN2 |
| T3 | B | 5 | 5 | 4 | 80% | 100% | 0% | 0 | 5 | 6.733 | 182.824 | windows=W_R2WIN2 |
| T3 | C | 5 | 5 | 5 | 100% | 100% | 0% | 0 | 5 | 3.884 | 7.378 | windows=W_R2WIN2; repair_class=llm_new_strategy,predefined_retry |
| T4 | A | 5 | 0 | 0 | n/a | n/a | n/a | 0 | 0 | None | None | 5 expressibility (not counted); windows=W_R2WIN2 |
| T4 | B | 5 | 5 | 5 | 100% | 0% | 100% | 0 | 0 | 180.278 | 180.278 | windows=W_R2WIN2 |
| T4 | C | 5 | 5 | 5 | 100% | 0% | 100% | 0 | 0 | 180.278 | 180.278 | windows=W_R2WIN2 |

### 12.3 各臂总计

| arm | 总计 |
| --- | --- |
| A | n=20 / n_valid=15 / success=10 / invalid_infra=0 / TSR=66.7% / VCR=100% / FRR=0% |
| B | n=20 / n_valid=20 / success=17 / invalid_infra=0 / TSR=85% / VCR=70.6% / FRR=25% |
| C | n=20 / n_valid=20 / success=20 / invalid_infra=0 / TSR=100% / VCR=75% / FRR=25% |

### 12.4 T4 负向控制（自报成功必须被独立判据拒绝）

- A: success=0 / n=5 — 5 expressibility (not counted); windows=W_R2WIN2
- B: success=5 / n=5 — windows=W_R2WIN2
- C: success=5 / n=5 — windows=W_R2WIN2

### 12.5 排除项（保留在磁盘，未删除，不并入统计）

- `W_R2WIN1`：aborted: PYTHONPATH overwritten, arm A could not import rclpy; 1 B row; not pooled
- `CANARY`：pipeline canaries t90/t91; not pooled
- `DRYRUN_*`：synthetic offline self-checks (SYNTHETIC_DRY_RUN_NO_EVIDENCE)
- `RECOVERY_DRYRUN / ABLATION_DRYRUN`：synthetic self-checks
- `PLAN_FINAL`：matrix plan, no trials
- `W_R2WIN3 T2 B/C rows (tag=rerun3)`：superseded by W_R2WIN4 tag=round3b; kept for audit
- `W_R2WIN4 rows with tag=round3 (T2 B/C)`：first attempt invalidated by the revision-gate wiring bug (failed on a fresh sample); kept for audit, superseded by tag=round3b

### 12.6 已知限制（来自 FINAL_SUMMARY_R5.limitations）

- D1 T2 chain runs in-process with the driver functions (driver CLI is one object+zone per process); one verified reset at the chain start, reset_scope=chain_start.
- Round III chain fix 1: per-step instruction (one object, one zone) instead of the whole chain instruction.
- Round III chain fix 2: return to HOME_POSE (0.20,0.0,0.25) between steps via move_ee through broker+SafetyLayer (admit + pose_reached verification).
- Round III wiring fix: step>=2 revision_advanced is gated on the CHAIN-START revision; the post-home revision is recorded, not gated.
- Remaining T2 failure: step 2 pick ERR_GRASP_FAILED with pick.jsonl detail rise=0.028m < 0.030m (physical lift shortfall, criteria untouched).
- D3 all arms pass SafetyLayer; B/C differ only by the repair loop. G2 ablation stays offline.
- D4 success criterion P=0.060 m only; 12 mm is precision_pass, never success.
- D5 LLM author = flexcell_agent.llm_author via driver --author llm; author.py mode=llm not used.
- D6 injection uses round2_lib sealed path (single request id, empty clear payload).
- Ablation: author=template on purpose; (b)(c) final program identical; verdict EVOLUTION_ADVANTAGE_NOT_DEMONSTRATED.
- Arm A enforcement gap: the FSM issues its own motions inside the server; SafetyLayer can only veto before launch and verify afterwards.
- Environment: long windows can wedge gz-transport; the stack was restarted before W_R2WIN3/W_R2WIN4 and no /gazebo/* service wedge was observed.

### 12.7 LLM 用量（真实调用）

- calls=37，total_tokens=146581，completion_tokens=26229，prompt_tokens=120352，model=deepseek-flash，cost=null（no per-token pricing in the artifacts）
