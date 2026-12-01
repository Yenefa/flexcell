# 历史基线证据整理（HISTORICAL — 不是本轮新实验）

> **性质声明**：本文件只**摘录并整理仓库中已经真实跑出的数字**，用于给本轮
> EvoBot/FlexCell 实验提供量级参考。它不是本轮产生的实验，不能与新 arm 的数字
> 合并、不能当作新的 Baseline A 结果、也不能用来宣称任何新结论。
>
> - 数据来源：`setup/acceptance/**` 下的原始输出与 `docs/EXPERIMENTS.md` 的已记录结论。
> - 摘录原则：只写文件里能直接读到的字段；派生值（如 mm）注明由原始 m 值换算。
> - 机器/配置/指纹不同：不同日期、不同主机、不同 carry 后端、不同 runtime fingerprint，
>   **不可跨来源合并**，只能作为量级参考。
> - 最近一次真实本机 Gazebo 运行：2026-10-31（见 §3），与本轮代码最接近，但仍是
>   PR #75 的 velocity_servo/MTC 基线，不是本轮 A/B/C。

## 0. 速览：最值得记住的数字

| 数字 | 含义 | 来源 |
| --- | --- | --- |
| **19/20 (0.95)** | FSM 静态基线在 S1 双臂任务上的成功率（2026-10-05，三臂对照） | E-021 / tau_sweep_desktop_20261005 |
| **18/20 (0.90)** | E-009 干净批的 S1 成功率（2026-09-29，另一台笔记本） | m3_seed_batch_20260929_clean |
| **8/20 (0.40)** | E-009 的 S2（注入一次失败+恢复）成功率；S2 是历史最弱 cell | 同上 |
| **6/10 (0.60)** | E-009 的 S7（off-canonical 放置）成功率，n=10 | 同上 |
| **5/5** | Week-1.5 repeatability 连跑成功数；单次 20.8–42.8 s | week15/61_summary.out, 61_F_repeat_summary.out |
| **2.5–17.9 mm** | 历史落点误差范围（不同批次；仿真 ground-truth） | week15 各 repeat 输出 |
| **0.074–0.216 mm** | 2026-10-31 本机 Gazebo 五次成功放置的原始物理重算误差 | local_gazebo_20261031/local-audit.json |
| **389 s / 5 cases** | 2026-10-31 core 五用例窗口墙钟（含 reset+健康检查） | 同上 / docs/LOCAL_GAZEBO_RUN_20261031.md |
| **~15%** | 抓取物理噪声的跨 arm episode 发生率（三臂对照的 dominant confounder） | E-021 |
| **1/20** | S5 中“本应耗尽却成功”的异常 episode，根因是 always 注入未 arm | E-009 缺陷 3 |

## 1. Week-1 / Day-2 功能验收（2026-09-26）

来源：`setup/acceptance/week1/12_summary.out`（2026-09-26T17:09:35+08:00）、
`setup/acceptance/day2/11_summary.out`（2026-09-26T14:25:58+08:00）。

| 实验 | 结果 | 落点/位姿误差 | 墙钟 | 备注 |
| --- | --- | --- | --- | --- |
| Week-1 单物体 OBSERVE→PICK→PLACE→VERIFY | SUCCEEDED | final_position_error **5.58 mm** | **17.14 s** | `w1_2_task_happy.out` |
| Week-1 verify post | OUTCOME_VERIFIED | err **5.3 mm** | — | `w1_3_verify_post.out` |
| Week-1 双任务互斥 | 第一任务 SUCCEEDED；第二任务 typed `ERR_RESOURCE_BUSY` | 第一任务 **6.52 mm** | — | `w1_6_busy.out` |
| Week-1 未知物体 | typed `ERR_OBJECT_UNKNOWN` | — | — | `w1_4_pick_unknown.out` |
| Week-1 不可达放置 | typed `ERR_MOTION_FAILED` / NO_IK_SOLUTION | — | — | `w1_7_place_unreachable.out` |
| Day-2 MoveToPose 10 用例 | **10/10** | happy A **6.11 mm**，happy B **8.15 mm** | — | 含 timeout/cancel/IK 负例，均 typed |
| Day-2 负例 | `ERR_INVALID_GOAL` / `ERR_STALE_WORLD` / `ERR_IK_UNREACHABLE` / `ERR_EXECUTION_TIMEOUT`（preempted; stop confirmed） / `OUTCOME_CANCELED` | — | — | `day2/11_summary.out` |

## 2. Week-1.5 交付验收与冷启动（2026-09-26 / 09-27）

来源：`setup/acceptance/week15/` 下的原始 .out 文件；目录内 `61_summary.out` 标注
2026-09-26T20:04:55+08:00，`61_A_happy.out` 标注 2026-09-27T03:09:10+08:00。

| 运行 | 结果 | zone_a 误差 | zone_b 误差 | 墙钟 | 来源 |
| --- | --- | --- | --- | --- | --- |
| 交付 happy（`66_demo_happy.out`，2026-09-26T22:07） | SUCCEEDED | **5.93 mm** | **8.68 mm** | **24.21 s** | delivery_20260926 |
| `61_A_happy`（2026-09-27T03:09） | SUCCEEDED | **5.00 mm** | **8.14 mm** | **22.50 s** | week15 |
| `61_B_recovery`（2026-09-27T03:00，注入一次抓取失败） | SUCCEEDED，双次 `REOBSERVE+RETRY` | **3.17 mm** | **7.30 mm** | **22.67 s** | week15 |
| `61_C_exhausted`（always 注入） | FAILED，typed `ERR_RECOVERY_EXHAUSTED` | NaN | NaN | — | week15 |
| `61_D_invalid`（不可达目标） | FAILED，`ERR_SKILL_FAILED` | — | — | — | week15 |
| `61_F_repeat` 5 连跑 | **5/5 SUCCEEDED** | 5.44–8.56 mm | 4.92–17.89 mm | 21.16–42.77 s | week15/61_F_repeat_summary.out |
| `61_summary` 的 5 连跑 | **5/5 SUCCEEDED** | 6.16–9.81 mm | 2.57–10.56 mm | 20.81–38.80 s | week15/61_summary.out |
| 冷启动 `cs_A_happy`（2026-09-26T20:47） | SUCCEEDED，run `week1_demo_v1-201be3fa` | **10.39 mm** | **12.81 mm** | **21.91 s** | week15/cs_20260926 |

Notes:
- 这些是 Week-1.5 的 teleport-servo carry 后端；`61_C` 的 NaN 是失败时没有落点测量，不是 0。
- `61_summary.out` 同时记录 "Day-2 regression: 10/10"。
- 目录里两份 repeat summary 数字不同，属于不同批次；不要合并成 n=10。

## 3. 本机 Gazebo core window（2026-10-31，最接近当前代码）

来源：`setup/acceptance/local_gazebo_20261031/local-audit.json`、
`receipt.json`、`docs/LOCAL_GAZEBO_RUN_20261031.md`；
执行的是 `infra/core-window.json` 声明的 5 个逻辑任务（`max_logical_tasks=5`，无相机）。
源码固定为 PR #75 `c2583aec1e507386f5733285fe5399003709b4d0`；velocity_servo/MTC；无界面 WSL 仿真。

| 用例 | 结果 | ground-truth 落点误差 | 任务墙钟 | 备注 |
| --- | --- | --- | --- | --- |
| normal target_box_a | PASS / SUCCEEDED | **0.0896 mm**（8.97e-05 m） | **16.91 s** | 879 个任务期物理样本 |
| normal target_box_b | PASS / SUCCEEDED | **0.0743 mm**（7.44e-05 m） | **18.24 s** | 948 个物理样本 |
| dual_object A+B | PASS / SUCCEEDED | A **0.2165 mm**；B **0.1639 mm** | **33.11 s** | 1697 个物理样本 |
| recovery_once | PASS / SUCCEEDED | **0.1391 mm** | **16.12 s** | fsm_trace 显示 1 次 `REOBSERVE+RETRY` |
| budget_exhaustion | EXPECTED_FAILURE / `ERR_RECOVERY_EXHAUSTED` | 不适用 | **0.30 s** | 51 个物理样本，两次 PICK 均 typed 失败 |
| core window 总计 | **FUNCTIONAL_WINDOW_PASS**，exit 0 | — | **389 s**（含 reset/健康检查） | 5 用例共 5 次成功物体放置；每次 19 项 post-health |
| Joint/MTC 诊断（单独窗口） | **ROBOT_FAILURE**，窗口 STOPPED，exit 1 | — | **64 s** | PICK 成功、上升 119.77 mm；PLACE hover `GOAL_STATE_INVALID`，未派发 PLACE 轨迹 |

Note：`receipt.json` 明确写 `qualification: LOCAL_FUNCTIONAL_DIAGNOSTIC_ONLY`、
`default_admission: NO_GO`；误差是本机速度伺服仿真观测，**不是硬件精度或成功率估计**。

## 4. 批量成功率（真实批次，但不可与新实验合并）

### 4.1 E-009 clean batch（2026-09-29，笔记本，headless）

来源：`setup/acceptance/m3_seed_batch_20260929_clean/`（由 `95_metrics_report.py` 从
replay store 重算，70 行，0 replay-dirty）；`docs/EXPERIMENTS.md` E-009。

| Cell | 场景 | 成功率 | Wilson 95% CI | 样本 |
| --- | --- | --- | --- | --- |
| S1 | canonical happy demo | **18/20 = 0.90** | [0.70, 0.97] | n=20 |
| S2 | 注入一次失败（首次尝试） | **8/20 = 0.40** | [0.22, 0.61] | n=20 |
| S5 | retry exhaustion | 1/20 SUCCEEDED → **19/20 正确 FAILED**（typed `ERR_RECOVERY_EXHAUSTED`） | [0.01, 0.24]（成功率口径） | n=20 |
| S7 | off-canonical 放置 | **6/10 = 0.60** | [0.31, 0.83] ⚠ n<20 | n=10 |

关键限制：无硬件 GL（llvmpipe）、16 线程负载 10–12；S1/S2 的失败主因是 carry servo 偶发不抬升
（`box_rise_m ≈ -0.001..-0.004`，`inj=None`），属于 teleport-servo 的声明性折中，
不是新代码回归。S2 的 12 次失败全部是 `BUDGET_EXHAUSTED`，因为要两次成功抓取再加恢复腿。

### 4.2 E-021 三臂对照（2026-10-05，桌面机，同一晚，S1 双臂，n=20/arm）

来源：`setup/acceptance/tau_sweep_desktop_20261005/`；`docs/EXPERIMENTS.md` E-021。

| Arm | S1 成功率 | Wilson 95% CI | 付费慢模型决策占比 |
| --- | --- | --- | --- |
| FSM control | **19/20 = 0.95** | [0.76, 0.99] | 0/163 = 0% |
| hybrid τ=0.03 | **18/20 = 0.90** | [0.69, 0.98] | 5/156 = 3.2% |
| hybrid τ=0.85 | **17/20 = 0.85** | [0.64, 0.95] | 26/159 = 16.4% |

关键限制：三条 CI 全部重叠，n=20 时**没有显著成功率差异**；7 个非成功 episode 中 6 个是同一
抓取物理失败族（跨 arm ~15%），足以淹没 arm 间差异。选中的 60 个 native episode 已从执行主机
恢复并 SHA256 校验，但其中没有 `initial_world_state`，只能重审决策，不能重放物理。
**这是描述性小样本，不是 benchmark。**

### 4.3 E-007 / E-008 更早期批次（2026-09-28）

来源：`~/.ros/flexcell/episodes/batch_20260928_051219.jsonl`、
`batch_20260928_124615.jsonl`；`docs/EXPERIMENTS.md` E-007/E-008。

| 批次 | 结果 |
| --- | --- |
| S1×2 + S2×1 + S5×1 | S1 2/2 SUCCEEDED（CI95 [0.34, 1.00]），S2 注入后恢复 1/1，S5 按预期 typed FAILED；4 个 episode replay 0 分歧 |
| S7×2 | 两个 off-canonical demo 均 SUCCEEDED，0 replay 分歧 |

这些批次的 n 极小（2/1/1），只能证明流水线可跑通，不能作为成功率基线。

## 5. 历史证据的可用性矩阵

| 来源 | 日期 | 机器/配置 | 能否与 2026-12 新实验合并 | 原因 |
| --- | --- | --- | --- | --- |
| Week-1 / Day-2 | 2026-09-26 | 交付主机（GPU，12 核） | **否** | 配置、代码、carry 后端均不同 |
| Week-1.5 61_* | 2026-09-26/27 | 交付主机 | **否** | 同上；且 teleport servo |
| 冷启动 cs_* | 2026-09-26 | 交付主机 | **否** | 同上 |
| E-009 clean | 2026-09-29 | 笔记本（llvmpipe, 16 线程） | **否** | 无 GL、负载高、不同 fingerprint |
| E-021 tau sweep | 2026-10-05 | 桌面机（RX 6800） | **否** | 不同 machine/fingerprint；混合策略臂 |
| local_gazebo_20261031 | 2026-10-31 | 本机 WSL，PR #75 锁定源码 | **仅量级参考** | 与当前代码最接近，但仍是旧 baseline，未跑 A/B/C |

## 6. 这些数字对本轮实验的含义

1. **Baseline A 的真实成功率不可能接近 1.0**：历史 S1 在 0.85–0.95，S2 低至 0.40；
   本轮 12 类任务中 A 的表达力更受限，A 的 TSR 预期显著低于 B/C，但其中一部分是
   **接口表达力**差异，不全是机器人能力差异（见 BENCHMARK_PROTOCOL.md §9.2）。
2. **落点误差的量级**：历史仿真 ground-truth 落点误差从 0.07 mm（2026-10-31 原始物理重算）
   到 ~18 mm（repeat 批次），差异主要来自后端与测量时刻；本轮判据用 10–15 mm 容差是
   工程上可接受的，但不应把误差差异当作 arm 能力差异。
3. **墙钟时间**：单物体 16–18 s、双臂 22–33 s、5 用例窗口 389 s。这给出真实窗口
   排期的下界；12 任务 × n 的窗口必须按 case 估算，不能按“每 trial 几秒”估。
4. **抓取噪声是最大的统计混淆**：历史跨 arm ~15% 的 grasp-physics 失败率意味着
   n=20/arm 时 arm 间 1–2 个 episode 的差异没有解释力；主实验需要 n≥20/任务/arm，
   并报告 paired McNemar 而不是只比 TSR。
5. **注入 lifecycle 的历史教训**：E-009 的 S5 有 1/20 因 always 注入未 arm 而“假成功”，
   S7 因未 clear 而 0/10。本轮的 `inject.py` 因此强制 ack + request_id + event_seq 三件套，
   并把未封存的注入判为 `effective=false`，不允许静默通过。

## 7. 复现/核对方式

```bash
cd /home/ros/agentic_workcell_ws
# 历史原始输出（只读）
sed -n '1,80p' setup/acceptance/week15/61_summary.out
sed -n '1,80p' setup/acceptance/week15/61_F_repeat_summary.out
cat setup/acceptance/local_gazebo_20261031/local-audit.json
# 已记录的实验结论
grep -n "E-00[1-9]\|E-02[01]" docs/EXPERIMENTS.md | head -40
```

> 引用这些数字时请同时写：**来源路径 + 文件内日期 + 机器/配置 + n**。
> 只写“成功率 90%”而不写来源与条件，视为不可引用。
