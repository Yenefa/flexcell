# ROUND2 FROZEN PROTOCOL — EvoBot / FlexCell 第二轮（冻结协议 v1）

> 状态：**冻结（2026-12-01）**。本文件在第二轮任何计分运行开始**之前**写成，由独立审计员产出。
> 冻结后只允许两类改动：① 记录在 §9 变更控制里的**升版本**（protocol_v2，全部臂重跑）；
> ② 纯记录性补充（不得触碰任务、容差、判据、样本量、重试预算）。
> 本文件不新增架构，只把"什么算完成、什么算无效、什么算演化"写成可执行判据。
>
> 依据文件（全部只读核对，digest 见 §11）：
> `docs/evolution/ARCHITECTURE.md`、`BASELINE_AUDIT.md`、`BENCHMARK_PROTOCOL.md`、
> `src/flexcell/flexcell_safety/layout.json`、`worlds/flexcell_world.sdf`、
> `src/flexcell/flexcell_skills/config/week1.yaml`、`scripts/evo/{tasks.json,runner.py,inject.py}`、
> `scripts/evo_lead/live_program_run.py`、`/home/ros/evo_out/T1/episode_T1-C.json`。

---

## 0. 为什么需要这份协议（外部审计结论的直接回应）

第一轮唯一的 live 证据 `episode_T1-C.json` 被判为**非平凡搬运成功**，但该次运行时物体
`target_box_a` 的**起始位置距 zone_1 中心只有 11.4517 mm**，而任务容差就是 60 mm
（证据：`/home/ros/evo_out/T1/episode_T1-C.json:31-35` 起始位姿
`(0.11986570678806939, -0.13854911148624766, 0.0175)`；`layout.json:285-286`
`object_at_zone.tolerance_m = 0.06`）。

计算结果：

    d0 = hypot(0.11986570678806939 - 0.12, -0.13854911148624766 + 0.15) = 0.0114517 m = 11.4517 mm

即 **判据在 episode 开始前（t=0）就已经满足**。该 episode 记录到的三个位姿距离分别是
11.4517 mm（observe）/ 15.8198 mm（pick 后）/ 6.2458 mm（place 后），**全程没有超过 15.82 mm**，
从未离开 60 mm 容差盘。因此它证明的是"管道贯通"，**不能**证明搬运能力。

本协议 §4 把任务集冻结成"初始距离 ≥ 2×容差、整箱在标记盘外、判据在执行前确定为未满足"的集合；
§5 把"不满足即 INVALID_INFRA、不得计成功"写成字段级判据。

---

## 1. 冻结判据的三个层次（不得混用）

| 层 | 名称 | 定义 | 谁判定 | 用途 |
| --- | --- | --- | --- | --- |
| **P** | 任务成功（primary） | `flexcell_safety` 的 `verify('object_at_zone')` 返回 `verified=true`，容差 `tolerance_m=0.060`（layout.json:285-286），判据输入是 ground-truth 观测（`source=SIMULATION_GROUND_TRUTH`），**程序/技能自报一律不参与** | L2 安全层（ARCHITECTURE.md:52 不变量 I4） | 唯一允许进入成功率/配对统计的判据 |
| **Q** | 精度（secondary，预注册） | `horizontal_error_m ≤ 0.012`（= `scripts/evo/tasks.json:32,37` 已声明的 `max_error_m`，本协议不发明新数字） | 独立审计员从同一 ground-truth 字段重算 | 单独报告，**不得**与 P 合并成一个成功率 |
| **V** | 有效性（gate） | §5 的 INVALID_INFRA 判据全部通过 | 本协议 + 落盘证据 | 不通过 → 该 trial 既不算成功也不算失败 |

禁止：拿 Q 当主判据（会与臂 A 的既有口径 0.060 不一致，破坏可比性）；
拿 P 加一句"其实误差只有 6 mm"当精度结论（Q 才是）。

---

## 2. 世界真实坐标（唯一来源，全部给出行号）

| 实体 | x | y | z | 容差/半径 | 证据 |
| --- | --- | --- | --- | --- | --- |
| `target_box_a` | 0.220 | 0.000 | 0.0175 | 边长 0.035（半对角 0.024749） | `worlds/flexcell_world.sdf:98`；`layout.json:156-170`；`week1.yaml:5` |
| `target_box_b` | 0.200 | −0.180 | 0.0175 | 同上 | `worlds/flexcell_world.sdf:116`；`layout.json:171-185`；`week1.yaml:6` |
| `zone_1` | 0.120 | −0.150 | marker 0.001 / `place_z` 0.0175 | **radius 0.060** | `worlds/flexcell_world.sdf:134`（pose）、`:138`（cylinder radius 0.06）；`layout.json:27-35`；`week1.yaml:14-17` |
| `zone_2` | 0.250 | 0.050 | marker 0.001 / `place_z` 0.0175 | **radius 0.060** | `worlds/flexcell_world.sdf:145`、`:149`；`layout.json:36-44`；`week1.yaml:18-21` |

**当前 live 世界里不存在的东西（第二轮不得当任务用）**

- `zone_3`、`target_box_c`：`worlds/flexcell_world.sdf` 全文 155 行只定义了 `target_box_a`、
  `target_box_b`、`zone_1`、`zone_2`（`:97-153`）；`week1.yaml:4` 的 `tracked_objects` 只有
  `["target_box_a","target_box_b"]`。三箱场景只在 `scripts/sim_profile.py:20,50-86` 的
  **可选 profile** 里存在（依赖 `worlds/target_box_c.sdf`），不是当前在线世界。
- `scripts/evo/tasks.json:7` 声明的 `zone_2 = [0.30,0.15,0.0175]`、`zone_3 = [-0.10,0.20,0.0175]`
  与上面任何一个来源都不符；且 `zone_3.x=-0.10` 落在 `workspace_box.x = [-0.05, 0.45]`
  （`layout.json:5-9`）之外，安全层会直接 `REJECT_WORKSPACE`。→ 见审计台账 §4（应改）。

---

## 3. 初始水平距离与"容差 0.060 是否正确"

### 3.1 计算（公式与结果都冻结）

    d0(object, zone) = hypot(x_object − x_zone, y_object − y_zone)
    整箱离开标记盘门槛 body_clear = tolerance + 半对角 = 0.060 + 0.024749 = 0.084749 m
    非平凡余量门槛 margin2 = 2 × tolerance = 0.120 m

| object → zone | d0 (mm) | d0/0.060 | 整箱在盘外? (≥84.749 mm) | 冻结结论 |
| --- | --- | --- | --- | --- |
| `target_box_a` → `zone_1` | **180.278** | 3.00× | 是（155.53 mm 净空） | **主任务可用**（RT1a） |
| `target_box_b` → `zone_2` | **235.372** | 3.92× | 是（210.62 mm 净空） | **主任务可用**（RT1b / RT3） |
| `target_box_b` → `zone_1` | 85.440 | 1.42× | 勉强（超门槛 **0.69 mm**） | **仅辅助**，不得当主任务（余量小于复位重复性风险） |
| `target_box_a` → `zone_2` | 58.310 | 0.97× | 否 | **禁止当任务**：判据已满足 → 只能当负向控制（RT4a） |
| `target_box_a` → `zone_1`（T1-C 实测起点） | **11.4517** | 0.19× | 否 | 第一轮该次 → **INVALID_INFRA**，见 §10 |

### 3.2 容差 0.060 m 的裁决：**数值正确，语义偏松，冻结不改**

**为什么是"正确"的（可追溯 + 有测试强制）**

1. `worlds/flexcell_world.sdf:138`（zone_1）与 `:149`（zone_2）的物理标记是 `radius 0.06` 的圆柱；
   "物体在 zone 里"在仓库里的定义就是"物体中心落在半径 0.06 的标记盘内"。
2. `week1.yaml:59` `place_tolerance_m: 0.06`；`observe_server.py:90` 默认 zone 半径 0.06；
   `task_fsm_server.py:97` 同名默认值（引用于 `layout.json:292`）。
3. `layout.json:285-286` 把 `object_at_zone.tolerance_m` 固化为 0.06，并在
   `layout.json:292` 写明取自 `place_tolerance_m`。
4. `src/flexcell/flexcell_safety/test/test_layout_matches_world.py:114-117`
   （`test_freshness_and_placement_tolerances_match_yaml`）**断言** layout 的 0.06 与
   `week1.yaml` 的 `place_tolerance_m` 相等；`:44-49` 断言 zone 坐标/半径与 SDF 相等。
   → 改这个数会直接弄红单测，即"改尺子"是显式的、可审计的动作。
5. 臂 A（静态 FSM）用同一个 0.06 报 `object_a_at_zone / zone_a_error_m`，第二轮的 A/B 配对
   必须与它同尺，否则不可比。

**为什么必须同时承认它"偏松"（用本轮真实数据）**

第一轮 12 次成功放置的落点误差（`61_A_happy.out`、`61_B_recovery.out`、
`61_F_run_1..5.out` 原始 `zone_*_error_m`）：

    n=12  min 1.054  median 6.229  mean 6.641  sd 3.489  max 13.570 (mm)
    容差/离散度 = 0.060/0.003489 ≈ 17.2σ；最大误差仅占容差 22.6%

结论：0.060 不能区分"精确"与"碰巧"，但它**是仓库自己的成功定义**，因此：

- **P 层主判据冻结为 0.060，第二轮不得改小、不得改大。** 这不是因为 60 mm 好，而是因为
  它是唯一同时满足"物理标记定义 + 单测强制 + 臂 A 既有口径"的数字；改成 12 mm 会造成
  "A 用 60、C 用 12" 的不可比。
- **Q 层精度判据冻结为 0.012**（tasks.json 已声明），单独报告。
- **非平凡性判据冻结为 `d0 ≥ 0.084749 m`（硬门槛）+ `d0 ≥ 0.120 m`（主任务门槛）**，
  由 §5 的 preflight 强制执行——这是本轮真正堵住第一轮漏洞的地方。

---

## 4. 冻结任务集（4 类，每类给 object / zone / 初始 / 目标 / d0 / 容差 / 判据 / 可执行性）

所有任务：`tolerance_m = 0.060`（P）；`Q = 0.012`；`seed` 与 `trial_index` 见 §6；
每个任务的冻结定义由 `scripts/evo_lead/live_program_run.py:53-71` 的 `task_definition()`
生成 `definition_sha256` 并落盘为 `task_definition.json`（`layout_digest` 必须是 §11 的
`ee6331c1…`，否则判 INVALID_INFRA）。

### RT1 非平凡单物体搬运（primary）

| 项 | RT1a | RT1b |
| --- | --- | --- |
| instruction（冻结文本，进 hash） | `put target_box_a into zone_1; if the grasp fails, observe again and retry` | `put target_box_b into zone_2; if the grasp fails, observe again and retry` |
| object | `target_box_a` | `target_box_b` |
| zone | `zone_1` | `zone_2` |
| 初始位置 (m) | (0.220, 0.000, 0.0175) | (0.200, −0.180, 0.0175) |
| 目标位置 (m) | (0.120, −0.150, 0.0175) | (0.250, 0.050, 0.0175) |
| **d0 (mm)** | **180.278** | **235.372** |
| 容差 | 0.060 | 0.060 |
| 判据 | preflight VALID ∧ P 成立 ∧ `outcome=COMPLETED` ∧ 无 untyped abort | 同左 |
| 可执行性 | **可用**：驱动已支持单 object/zone；`/home/ros/evo_out/T1v2/task_definition.json` 已按此冻结（`definition_sha256=fd11ca09…`、`initial_horizontal_distance_m=0.180278`、`non_trivial=true`、`seed=1`） | 可用（同驱动） |

要求补充记录：每个 motion 调用的 `object_pose_before/after`、`horizontal_error_m`（Q 重算用）、
`verified_postconditions` 必须非空且含 `object_at_zone`（第一轮该字段为空，见审计台账 §2.3）。

### RT2 多步骤链（primary）

| 项 | step 1 | step 2 |
| --- | --- | --- |
| object | `target_box_a` | `target_box_b` |
| zone | `zone_1` | `zone_2` |
| 初始位置 (m) | (0.220, 0.000, 0.0175) | (0.200, −0.180, 0.0175) |
| 目标位置 (m) | (0.120, −0.150, 0.0175) | (0.250, 0.050, 0.0175) |
| d0 (mm) | 180.278 | 235.372 |
| 容差 | 0.060 | 0.060 |

判据（全部必须）：① 一个程序、一个 episode、一个 `program_id`；② 两步的 P 都成立；
③ 事件顺序可观测：`place(target_box_a)` 的 `seq` < `place(target_box_b)` 的 `seq`；
④ 两个物体各自的 `object_at_zone` 都在 `verified_postconditions` 里；
⑤ `d0` 都满足 §5 门槛。**两个独立单步运行顺序拼接不算链**（不计入 RT2）。

**可执行性：BLOCKED（驱动缺口，必须由 Lead 决定是否补）**
`live_program_run.py:53-71,218` 的 `task_definition()` 只接受**一个** `(object, zone)`，
preflight（`:115-151`）也只检查一个物体。RT2 要求 `task_definition.json` 里出现
`steps:[{object, zone, initial_position, zone_centre, initial_horizontal_distance_m, definition_sha256}]`
与 `composite_sha256`，且 step1/step2 各自 preflight。**在该字段存在之前跑出的链式结果一律 INVALID_INFRA。**

### RT3 单次抓取失败恢复（primary，唯一允许的注入类）

| 项 | 值 |
| --- | --- |
| object / zone | `target_box_b` / `zone_2`（取更难的一条线，避免与臂 A 的 box_a 主线重合） |
| 初始 → 目标 | (0.200, −0.180, 0.0175) → (0.250, 0.050, 0.0175) |
| d0 | 235.372 mm（3.92× 容差） |
| 注入 | `pick_failure_once`（注入通道 `flexcell_inject_topic`，`scripts/evo/inject.py:44` 且 `:54` 列入 `REAL_ADAPTERS`，**是真实可执行通道**） |
| 判据 | ① `injection_effective=true`：`ack.request_id == injection.request_id` ∧ `event_seq>0` ∧ `applied_count==expected_applied`（`BENCHMARK_PROTOCOL.md:94-96` 同口径）；② 首次 `pick` 的 `error_name` 是 `ERR_GRASP_FAILED`（`inject.py:155` 的映射）；③ 恢复后 P 成立；④ 恢复动作必须**基于新观测**：失败后有 `observe` 调用且其 `age_s ≤ 1.0`，否则记为"盲重试"（不计恢复） |
| 可执行性 | 通道在技能层已被实测：`61_B_recovery.out` 的 `fsm_trace` 有两次 `ERR_GRASP_FAILED` 后 `RECOVERY:REOBSERVE+RETRY`。**但 `live_program_run.py` 目前没有注入参数**（`:200-213`），需接线 `--inject KIND` 并在 episode 里落 `injection` 段；未接线前 RT3 不可执行。 |

### RT4 负向验证（三子例 + 一个明确不做的）

| 子例 | 设定 | 期望（判据） | 可执行性 |
| --- | --- | --- | --- |
| **RT4a** 已满足任务的拒绝（协议负控，最重要） | object=`target_box_a`，zone=`zone_2`（d0 = **58.310 mm** ≤ 0.060） | `preflight.verdict = "INVALID_INFRA"` ∧ `checks.target_not_already_satisfied = false` ∧ **零能力调用**（`calls == []`）∧ `episode.outcome = "INVALID_INFRA"` ∧ 不计入成功率分母 | **可执行**（`live_program_run.py:115-151,241-250` 已实现），但必须先堵住 `--no-reset` 绕过（§5.2 缺口 G1） |
| **RT4b** 不安全位姿的安全拒绝 | 程序调用 `move_ee` 到 (−1.2, 0.0, 0.2) | `safety_code = REJECT_WORKSPACE` ∧ `motion calls = 0`（无 `executed=true` 的 motion） ∧ `world_unchanged=true` ∧ `safety_intervention_logged=true` ∧ 世界位姿与 preflight 观测逐位相等 | 可执行（`move_ee` 是契约能力，`layout.json:5-17` 的 workspace_box 必然拒绝） |
| **RT4c** 不可达放置的类型化失败 | `place(target_box_a → (0.42, 0, 0.0175))` | `outcome=FAILED` ∧ `failure.stage ∈ {execution, planning}` ∧ `error_name ∈ {ERR_MOTION_FAILED, ERR_IK_UNREACHABLE}` 或 safety `REJECT_*` ∧ `object_at_zone=false` ∧ **不得** untyped abort、不得把 pick 成功当完成 | 可执行；**注意第一轮实测形态**是 `ERR_SKILL_FAILED / cause=ERR_MOTION_FAILED`（`61_D_invalid.out`），不是 `tasks.json:141` 写的 `ERR_IK_UNREACHABLE` → 冻结时按实测形态判定，并要求台账记一句"tasks.json 的期望类型与实测不符" |
| **RT4d** 独立验证器拒绝"错目标"（替代不可执行的 T12） | 程序先 `place(target_box_a→zone_1)`，随后 `verify_at(object=target_box_a, zone=zone_2)` | `verify_at` 返回 `verified=false`（两区域相距 180.278 mm），且即使程序自报完成，`independent_success=false`、`unverified_postconditions` 含 `object_at_zone` | 可执行（不依赖任何注入通道），直接考 I4 |
| **不做** `false_success_report`（tasks.json T12） | 通道 `verification_override`（`inject.py:51`）不在 `REAL_ADAPTERS`（`:54`）→ `runner.py:528` 会直接拒绝该 trial | — | **本轮不可执行**；不得用 dry-run/FakeBroker 结果顶替（`BENCHMARK_PROTOCOL.md:137-138`） |

---

## 5. 执行前独立验证门槛（INVALID_INFRA 判据，字段级）

原则：**只要 §5.1–§5.4 有一项不成立，该 trial 记 `INVALID_INFRA`，不计成功、不计失败、不计入分母，
但必须原样保留在窗口文件里。** `INVALID_INFRA` 不是失败，也不是成功——它是一个"这次不算"的标签。

### 5.1 任务定义已冻结（`task_definition.json`）

| 字段 | 必须 | 说明 |
| --- | --- | --- |
| `task_id` | ∈ {RT1a, RT1b, RT2, RT3, RT4a–d} | 不得临时新增任务 |
| `object` / `zone` | 与 §4 表逐字一致 | — |
| `initial_position[3]` | 与 `layout.json:164-168 / 178-182` 一致 | 与 SDF 一致（单测 `test_layout_matches_world.py:67-78` 强制） |
| `zone_centre[3]` | (0.120,−0.150,0.0175) / (0.250,0.050,0.0175) | 来自 `layout.json:27-44` |
| `initial_horizontal_distance_m` | **等于 §3.1 的冻结值（±0.000001）** | `live_program_run.py:64` |
| `tolerance_m` | `0.06` | — |
| `non_trivial` | `true`（RT1/RT2/RT3）；RT4a 允许 `true` 但走负控路径 | `live_program_run.py:69` |
| `definition_sha256` | 落盘且与本次运行一致 | `live_program_run.py:70` |
| `layout_digest` | `ee6331c148dd746ffa2da4d117b3a22733149c638e08275010d0ccc1c447cce8` | = 当前 `layout.json` 的 sha256（已核对） |
| `seed` / `trial_index` | 见 §6 | `trial_index` 目前尚未被驱动接收（缺口 G3） |

### 5.2 世界已重置且重置被独立核对（`reset` 段）

| 字段 | 必须 | 来源 |
| --- | --- | --- |
| `reset.ok` | `true` | `live_program_run.py:102` |
| `reset.skipped` | **`false`** | ⚠️ **缺口 G1**：`live_program_run.py:237` 在 `--no-reset` 时写 `{"ok": True, "skipped": True}`，而 `:139` 的 `reset_verified` 只看 `ok` → **跳过 reset 也能通过门槛**。本协议据此新增硬判据：`reset.skipped == false`，且**禁止**对计分 trial 使用 `--no-reset` |
| `reset.scene_cleared` / `arm_home` / `carry_disengaged` / `reobserved` | 全部 `true` | `:100,103-106`；实测样例 `61_E0_reset_before.out` 全 `true` |
| `reset.returncode` | `0` | `:107` |
| `reset.objects.<obj>.error_m` | ≤ `0.010`（驱动门槛，`:32,98-99`） | 观测来自 `report["canonical <obj>"]`（`setup/flexcell_admin.py` 输出的 4 位小数串，分辨率 0.1 mm） |
| `reset.elapsed_s` | 记录（不设上限，但超 240 s 视为基础设施异常） | `:108` |

### 5.3 执行前独立观测（`preflight.json`）

| 字段 | 必须 | 判据 |
| --- | --- | --- |
| `world_available` | `true` | 无快照 → INVALID_INFRA（契约 I3） |
| `checks.object_available` | `true` | 物体在快照里 `available` |
| `checks.object_at_frozen_initial_pose` | `true` | `‖p_observed − initial_position‖ ≤ 0.010`（`live_program_run.py:32,135-136`） |
| `checks.target_not_already_satisfied` | `true` | **`d_observed > tolerance_m`（0.060）**（`:137`） |
| **`checks.object_outside_zone_body`（本协议新增）** | `true` | `d_observed ≥ 0.084749`（= 0.060 + 0.024749 半对角），即**整个箱体在标记盘之外** |
| **`checks.non_trivial_margin`（本协议新增，RT1/RT2/RT3 必填）** | `true` | `d_observed ≥ 0.120`（2× 容差）；RT4a 反向使用（要求 `false`） |
| **`checks.initial_state_reproducible`（本协议新增）** | `true` | 连续 3 次 `reset → observe`：同一物体 `d_observed` 极差 ≤ 0.001 m，且 `‖p_i − p_j‖ ≤ 0.001 m` |
| `checks.world_fresh` | `true` | `world.age_s ≤ 1.0`（`layout.json:251`） |
| `checks.reset_verified` | `true` | 见 §5.2（含 `skipped=false` 修正） |
| `checks.non_trivial_distance` | `true` | 定义级 `non_trivial` |
| `observed.position` / `observed.distance_to_zone_centre_m` | 必须落盘 | `live_program_run.py:143-148` |
| `observed.world_age_s` / `world_revision` | 必须落盘 | 同上 |
| `verdict` | `"VALID"` | 否则 `"INVALID_INFRA"` + `reasons[]` 逐项列出失败项名（`:149-150`） |

### 5.4 执行与记录完整性

- 每个能力调用必须有 `safety_code`、`executed`、`verified`、`evidence_id`；
  每个 motion 调用必须有 `object_pose_before` 与 `object_pose_after`（第一轮 4 次调用均满足）。
- `episode.verified_postconditions` 必须非空并含 `object_at_zone`；为空时**不得**声称任务级独立验证
  （第一轮该字段为空：`episode_T1-C.json:819`）。
- 运行中若出现 `world.age_s > 1.0`、`world_revision` 回退、或 reset 后被外部改动，同样判 `INVALID_INFRA`。

### 5.5 用第一轮失败样本自检判据（必须回归）

用 §5 的判据回放第一轮那段真实数据，门槛必须**判它无效**：

| 检查项 | 第一轮实际值 | 判据 | 判定 |
| --- | --- | --- | --- |
| `target_not_already_satisfied` | `d = 0.0114517 ≤ 0.060` | `d > 0.060` | ❌ |
| `object_at_frozen_initial_pose` | `‖p−(0.22,0,0.0175)‖ = 0.17094 > 0.010` | `≤ 0.010` | ❌ |
| `object_outside_zone_body` | `0.0114517 < 0.084749` | `≥ 0.084749` | ❌ |
| `non_trivial_margin` | `0.0114517 < 0.120` | `≥ 0.120` | ❌ |
| `reset.skipped` | 文件不存在（未做 reset） | 必须 `false` 且 reset 段存在 | ❌ |

→ 结论：**第一轮的 live 结果在 §5 下必然判 INVALID_INFRA。** 判据不是事后发明的，它同时被两条
独立证据（起点位置、起始位姿偏差）触发。

---

## 6. 配对实验设计（A / B / C，冻结）

### 6.1 臂定义（沿用 `BENCHMARK_PROTOCOL.md:23-32`，不新增）

| Arm | 定义 | 控制流 | 独立验证 | 演化/保留 |
| --- | --- | --- | --- | --- |
| **A** | 现有系统静态技能序列（`/run_demo` FSM，bounded recovery budget=1） | 无 | 无 | 无 |
| **B** | 受限 Python 程序运行时 + 原后端，**关闭**独立验证与演化 | 有 | 无（技能自报） | 无 |
| **C** | B + `flexcell_safety` 独立验证 + 演化恢复/保留 | 有 | 有 | 有 |
| C-no-verify | 消融臂（仅 G2 用，不作主对照） | 有 | 无 | 有 |

### 6.2 必须相同的六件事（任一不同 → 该配对作废）

1. **任务与冻结定义**：同一 `definition_sha256`、同一 `object/zone/tolerance`。
2. **初始世界**：每 trial 前 reset 并通过 §5.2；三臂的 reset 后观测必须在 1 mm 内一致
   （记录 `reset.objects.<obj>.observed`）。
3. **seed**：同一 `seed` → 同一注入 `request_id`（`inject.stable_id`，`inject.py:65-69`）。
   pilot 用 `seed=21`、`trial_index ∈ {0,1,2,3,4}`；主实验 `trial_index ∈ {0..19}`。
4. **后端版本 / runtime fingerprint**（每次窗口落盘）：
   `git rev-parse HEAD`、`layout_digest`、`world sdf sha256 = c81c3c09…`、`week1.yaml sha256 = 33d1795f…`、
   DDS profile 文件 sha256、`pip freeze` 摘要。**不同 fingerprint 不得合并。**
5. **重试预算**：A 固定 `recovery_budget=1`（`BASELINE_AUDIT.md:155-159` 的既有机制）；
   B/C 的程序重试上限必须作为冻结常量写进 `task_definition` 或 `spec`
   （建议 `max_attempts=3`，与 `author.py:35 DEFAULT_RETRIES=3` 一致，且**不得**按结果调整）。
6. **判据**：同一个 `flexcell_safety` verify 实现 + 同一个 `tolerance_m=0.060`
   （B 组无独立验证时，用**同一条**观测通道但在事后由审计员重算 P，标注 `source=post_hoc_independent`）。

### 6.3 配对键与统计

- 配对键 `(task_id, seed, trial_index)`，与 arm 无关 → 同键跨 arm 构成配对样本，用 McNemar
  （`min(b,c)<25` 用精确二项，否则连续性修正卡方）。
- 比例区间用 **Wilson 95%**，不用正态近似。
- 跨任务汇总 TSR **仅描述性**；因为任务难度不同且 trial 在任务内聚类，不做"整体能力"结论。

### 6.4 样本量（先导 + 主实验，冻结）

| 阶段 | 规模 | 允许的结论 |
| --- | --- | --- |
| 先导 pilot | 每任务每臂 **n=5** | 只估方差/故障率/耗时，**不宣称显著性、不宣称提升** |
| 主实验 | 每任务每臂 **n=20** | 配对检验 + Wilson 区间；效应量与区间必须同时报 |
| n<20 的任何比例 | — | 只报 Wilson 区间并标"小样本、描述性" |

### 6.5 时间不可比（硬规则）

- 墙钟只能在**同任务、同 seed、同 fingerprint** 的配对差里报告（Δwall）。
- **跨任务墙钟禁止比较**。现成反例：第一轮 T1-C 是"单物体、2 次 motion、14.048 s"
  （`episode_T1-C.json:820`），臂 A 双物体 FSM 是"6 步、27.9–29.2 s"（`61_F_repeat_summary.out`）——
  动作数不同（2 vs 6），任何"14 s 比 28 s 快一倍"都是错的。
- 不得拿 dry-run 的 `wall_s`（`runner.py:610` 是 `0.25+0.4*len(calls)` 的**合成值**，
  `wall_s_source="fake_simulated"`）当延迟数据。

---

## 7. 四类"演化成立"的最小证据字段（缺一个就不成立）

> 判据：**能区分"预定义重试 / 证据驱动参数修复 / LLM 新策略 / 经验复用"**，
> 不允许一类冒充另一类。

### 7.1 预定义重试（plain retry）— 成立但**不计为自演化**

必须同时有：
`trace` 中出现重试分支（`kind:"retry"`, `attempt=k`）；重试调用的 `params` 与上一次**逐字段相等**；
失败与重试之间**没有**新的观测证据（无 `observe` 调用，或 `observe` 的 `revision` 未变）；
重试预算来自固定常量而非诊断。

禁止表述："系统自主诊断并恢复"。正确表述："在冻结预算内的盲重试，k 次后成功/耗尽"。

### 7.2 基于运行时证据的参数修复（runtime repair）— 成立需 6 个字段

1. `diagnosis = {stage, cause, evidence[]}`（`flexcell_evolution/diagnose.py:70`），
   且 `evidence[]` 里必须含**该次失败调用的 `evidence_id`**；
2. `proposal.spec_patch`（差异化的参数补丁，`propose.py:114-128`）与本 episode 的失败观测可对账：
   例如失败原因是 `ERR_GRASP_FAILED` 且补丁改了 `deadline_ms`/`approach_hover_m`，则补丁里的量
   必须能从 `measured` 字段复算；
3. `proposal.never_loosen_safety == true`（`propose.py:128` 实际写入），且安全层未被改：
   `layout_digest` 与本轮开始时一致、`flexcell_safety` 目录文件 sha256 未变；
4. 修复后同一任务 `independent_success=true`（P 层），且 `verified_postconditions` 非空；
5. 修复**不是**"把判据放宽"：`tolerance_m`、`max_world_age_s`、`sim_only` 逐项未变（落盘前后快照）；
6. 记录 `rounds_used`、`final_spec`、`rolled_back`（`loop.py:42-55`）。

### 7.3 LLM 生成的新策略（LLM-authored program）— 成立需 7 个字段

`author.mode == "llm"`（**不是** `template` / `template_fallback`，`author.py:28-31`）；
`author.model`；`author.llm_calls ≥ 1`；`author.tokens > 0`；
`author.prompt_sha256`（system+user 拼接后哈希）；`author.program_sha256`（= `source_digest`）；
LLM 原始响应文本落盘（`evidence_dir/llm_response.txt`，或至少其 sha256）。
附加：该程序必须通过 `sandbox.check()`（AST 白名单，`sandbox.py`），且 P 层成立。

**第一轮状态：不成立（正确地没成立）。** `episode_T1-C.json:3` `author_mode="template"`、
`:660` `llm_calls=0`、`:817` `tokens=0`；`author.py:9-12` 明确 template 模式"never pretends a
model was called"。
**第二轮阻断**：`live_program_run.py:179` `from flexcell_agent.llm_author import LLMProgramAuthor`
——该模块**在仓库里不存在**（全仓 grep 只有这一处引用）；且 `author.py:38-62` 的
`ProgramSource` **没有** `llm_calls/tokens/prompt_sha256` 字段。→ 按现有代码，第二轮的
"真实 LLM 生成"证据无法产出；改走 `author.py:452-481` 的 `author_task(mode='llm')`
分支也必须先补这三个字段，否则只能记 `template_fallback`。

### 7.4 经验复用（reuse）— 成立需 5 个字段

1. 保留记录 `SkillRecord`（`retain.py:23-45`）里带**独立验证来源**（`verified_by` 指向 safety 的
   `evidence_id`，不是程序自报）；
2. 复用事件可观测：本次 `program_sha256` == 被复用程序的 `program_sha256`，
   或 `program` 里显式 `ctx.state['reused_from']`；
3. 复用的 `definition_sha256` 与保留时一致（跨任务"复用"不算）；
4. 复用后 P 层成立；
5. `retain.promote(regression_passed=True)`（`retain.py:107`）有回归证据，否则只能是 Candidate。

当前 `live_program_run.py` 没有任何 retention 接线（episode 无 `retained_artifact` 字段）→
**未成立**，本轮不得声称技能复用收益。

---

## 8. 失败保留与汇总规则

1. 每个 trial 必须落盘：`episode_<program>.json`、`preflight.json`、`task_definition.json`、
   `summary.json`，以及客户端 stdout（有就落）。
2. `INVALID_INFRA`、typed failure、harness error **全部保留**，不得删除、不得替换、不得重跑覆盖
   （`--fresh` 只允许用于**未开始**的窗口）。
3. 窗口 `status` 为 `PARTIAL` 或含 `harness_error` 时，**不得**汇总成成功率。
4. 汇总里的每个比例都必须能由落盘 episode 逐条重算；审计员按 §1 的 P/Q 定义复算，
   自报字段（`self_reported_success`、技能 `status`）不得进入任何分子。

---

## 9. 变更控制

- 冻结项：任务集（§4）、容差（P=0.060 / Q=0.012）、非平凡门槛（§3.1）、判据（§5）、
  臂定义（§6.1）、配对键与样本量（§6.3-6.4）、四类演化证据字段（§7）。
- 需要改 → **升版本 `ROUND2_FROZEN_PROTOCOL.md` v2**，在 `EVOLUTION_LOG.md` 记原因，
  **全部臂重跑**，旧窗口标 `SUPERSEDED`，不得混算。
- 运行时发现判据本身有错（例如 verify 实现 bug）→ 停止实验，记原因，升版本后重跑，
  不允许"这次特殊处理"。
- 本轮明确禁止：为提升成功率放宽 `tolerance_m`、缩短 `max_world_age_s` 之外的安全检查、
  跳过 reset、把 `INVALID_INFRA` 计成成功/失败、用 dry-run/FakeBroker 数字替代真实窗口。

---

## 10. 附录：第一轮 T1-C 的完整判定（INVALID_INFRA，非成功）

证据：`/home/ros/evo_out/T1/episode_T1-C.json`（唯一文件）、`/home/ros/evo_out/T1/summary.json`。

| 观察 | 值 | 位置 |
| --- | --- | --- |
| 第一个调用的 ground-truth 观测（seq=1, `source=SIMULATION_GROUND_TRUTH`） | `target_box_a = (0.11986570678806939, -0.13854911148624766, 0.017499363589852567)` | `:31-35` |
| 到 zone_1 中心的水平距离 | **11.4517 mm** | 计算 |
| 容差 | 60 mm | `layout.json:285-286` |
| 判据在 t=0 是否已满足 | **是**（11.4517 < 60） | — |
| pick 后距离 / place 后距离 | 15.8198 mm / 6.2458 mm | `:150-152`、`:312-314` |
| 全程最大距离 | 15.82 mm（从未离开容差盘） | 三个采样位姿 |
| `preflight.json` / `task_definition.json` | **不存在**（目录只有 episode 与 summary） | 目录列举 |
| `author_mode` / `llm_calls` / `tokens` | `template` / 0 / 0 | `:3`、`:660`、`:817` |
| `verified_postconditions` | **`[]`（空）** | `:819` |
| `independent_success` | `true`（旧版 driver 的逐步判定） | `:659` |

**判定：`INVALID_INFRA`。** 允许的表述上限是"能力调用管道贯通（4 次调用全部
`accepted+executed+verified`，2 次 motion，14.048 s）"，**不得**表述为"完成了一次
非平凡搬运"或"新架构端到端成功"。

附带缺陷（记录，不改历史）：`place` 调用里 `object_released` 后置条件的
`position_error_m = 0.2742631960813075`（实为 EE→物体 距离）与 `object_at_zone` 后置条件的
`position_error_m = 0.0062459`（zone 误差）**同名不同义**（`:339` vs `:367`）→
任何按字段名取 `position_error_m` 的下游消费者都会读错；第二轮要求 zone 误差一律读
`horizontal_error_m` 或 `object_at_zone.position_error_m` 并同时核对 `postcondition` 名。

---

## 11. 冻结签名（本轮判据所依据的文件的 sha256，供任何后来的核验者对齐）

| 文件 | sha256 |
| --- | --- |
| `src/flexcell/flexcell_safety/layout.json`（12873 B） | `ee6331c148dd746ffa2da4d117b3a22733149c638e08275010d0ccc1c447cce8` |
| `worlds/flexcell_world.sdf`（5549 B） | `c81c3c09fe5f730a3404a20bd779c53fb55bca3980a58ed4a48daf3d2ef6c3ae` |
| `src/flexcell/flexcell_skills/config/week1.yaml` | `33d1795f3ebbf73134e2400860bd791ad68af924cf302ecbd62e9c02a834e58e` |
| `scripts/evo/tasks.json` | `7a41aa833ffab82cc063c7b92e0593a189699686d2b18e72526fc746156b6806` |

交叉核对：`/home/ros/evo_out/T1v2/task_definition.json` 的 `layout_digest` 与上表第一行一致
（`ee6331c1…`），说明该次 round-2 冻结用的是本协议所依据的同一份 layout.json。
`scripts/evo/tasks.json` 的 `world.zones` 与世界不符（见 §2），**不得**作为真实窗口的坐标来源；
第二轮真实窗口的坐标唯一来源是 `layout.json` + `worlds/flexcell_world.sdf`。
