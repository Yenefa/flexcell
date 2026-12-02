# FINAL REPORT — EvoBot Round II（2026-12-02）

> 本轮不新增架构，只修证据有效性、接真实 LLM、做真实注入恢复与最小配对实验。
> 依据：`artifacts/round2/FINAL_SUMMARY.json`（REAL_WINDOW, seed=21, trials=5, git 571e022）、`docs/evolution/ROUND2_EXPERIMENT_DATA.md`、`ROUND2_AUDIT_LEDGER.md`、`ROUND2_FROZEN_PROTOCOL.md`。

## 0. 判定：CONDITIONAL GO（比第一轮更硬，但仍不是完整自演化）

| 验收项 | 状态 |
| --- | --- |
| 1. 修正后的 T1-C 非平凡目标执行 | ✅ 初始距离 **180.278 mm**，preflight VALID，独立验证通过 |
| 2. 真实 LLM 生成程序 + Gazebo 执行 | ✅ 32 次真实调用 / 126,517 tokens / 42 个程序 hash；T1-C、T3-C 由 LLM 程序完成 |
| 3. 真实注入故障诊断-修复-重执行-独立验证 | ✅ T3-C 5/5；T3-A（FSM）0/5 |
| 4. A/B/C 小样本配对原始数据 | ✅ 55 格（含 7 格 INVALID_INFRA 与 5 格 A 不可表达），原始行保留 |
| 5. 独立验证器负向测试 | ✅ T4 B/C 10/10 `NEGATIVE_CONTROL_REJECTED`（自报成功、独立判否） |
| 6. 普通重试 vs 自演化证据区分 | ⚠️ 部分：T3-C 归类 `llm_new_strategy,predefined_retry`，可区分但未做单变量消融 |
| 7. 与最新提交一致的报告 | ✅ 本文件 + 三份旧报告已加状态更正 |

**不宣布完整自演化**：P4 复用无收益，T2 链式 B/C 因冻结 preflight 拒绝而 PENDING，普通重试与演化策略未做单变量隔离。

## 1. P0 证据链修复（外部审计 6 项）

| 审计项 | 修复 | 证据 |
| --- | --- | --- |
| ① T1-C 起点距目标仅 11.452 mm | 驱动强制 reset + preflight：`object_at_frozen_initial_pose ≤10 mm`、`target_not_already_satisfied >0.060`、`object_outside_zone_body ≥0.08475`、`non_trivial_margin ≥0.120`、`reset_verified`（skip 不再放行）、`world_fresh`；不满足 → `INVALID_INFRA`，退出码 2，不计成功 | T1 新定义 d0=180.278 mm；`INVALID_INFRA` A0/B4/C3 |
| ② author_mode=template / llm_calls=0 | 真实 LLM author（`flexcell_agent.llm_author`），provenance 含 model/prompt hash/program hash/calls/tokens；失败不回退模板 | 32 calls、126,517 tokens、42 hashes；T1-C `author_mode=llm` |
| ③ object_carried 68.75 mm vs EE −8.83 mm | 逐调用 `verification.measured` 现记录 `object_rise_m/ee_rise_m/ee_object_gap_after_m`；判据仍是物体抬升 ≥30 mm（pick_server 同源）。EE 起测点是悬停高度，先下降再抬升，负值不构成矛盾；本轮 T1 实测 rise 48.69 mm / ee_rise 95.87 mm | `T1v2` episode verification |
| ④ 顶层 verified_postconditions 为空 | CallRecord 增加 postconditions/verification；episode 顶层由逐调用裁决汇总 | T1v2/T1llm2/T3c 均非空 |
| ⑤ 三份报告状态不一致 | 加状态更正、改 n=12 落点统计、删除跨 fingerprint“同量级” | 本文件 §7 |
| ⑥ 14.048 s vs ~28 s 不可比 | 报告不再做跨任务时间对比；仅报同任务、同臂的 elapsed | 数据表分任务列 |

## 2. P1 真实 LLM Program Author

- 模型 `deepseek-flash`，端点仓库已授权配置；预算账本 settle（单次实测 0.012282 CNY，ledger 598400→610682 microyuan）。
- 32 次真实调用、126,517 tokens（completion 22,434）、42 个不同程序 sha256；所有生成程序过 AST 白名单 + 能力注册表门。
- 失败不伪造成 LLM：author 错误为 typed error，绝不静默回退模板；`author.py mode='llm'` 路径本轮禁用。
- 生成程序具备条件/循环/重试/状态/多技能（例如 T3-C 程序自行重试并重新观测）。

## 3. P2 真实注入故障恢复（核心结果）

| 臂 | T3（注入抓取失败 once） | 说明 |
| --- | --- | --- |
| A（FSM） | **0/5** | 注入 5/5 生效；FSM 无重试，任务失败 |
| B（LLM 程序） | **4/5** | 程序自带重试；1 次失败 |
| C（LLM + 演化闭环） | **5/5** | 首轮失败 → 诊断 `execution/ERR_GRASP_FAILED` → spec 修复（retry_budget+retries）→ 重跑 → 独立验证通过；`injection_effective=5/5` |

恢复闭环证据：`/home/ros/evo_out/T3c/`（injection applied_count=1、round-0 失败、round-1 成功、`recovered=true`）。**限制**：样本 n=5；且注入为 once，第二次运行成功的部分原因是故障已被消费；`approach_offset_m` 未被模板消费，因此本轮属于“基于运行时证据的参数修复”，不是“LLM 生成全新策略”的严格证明。

## 4. P3 最小配对实验（REAL_WINDOW）

| task | A | B | C |
| --- | --- | --- | --- |
| T1 非平凡单物体（180.278 mm） | 5/5 | 4/5 | 5/5 |
| T2 多步链 | 5/5 | 5×INVALID_INFRA（PENDING） | 3×INVALID_INFRA（PENDING） |
| T3 单次抓取失败恢复 | 0/5 | 4/5 | 5/5 |
| T4 负向控制 | 5×NOT_EXPRESSIBLE | 5/5 拒绝自报 | 5/5 拒绝自报 |

totals：A n=20/valid 15 → TSR 66.7%、VCR 100%、FRR 0%；B n=20/valid 16 → TSR 81.2%、VCR 61.5%、FRR 31.2%；C n=18/valid 15 → TSR 100%、VCR 66.7%、FRR 33.3%。

**关键发现（比 TSR 更重要）**：B/C 的自报成功显著多于独立验证成功（VCR 61.5%/66.7%）。即“程序说完成”的 13/15 次里，有 4–5 次独立判据不通过；这正是 G2 存在的意义，也说明不能拿自报成功率当结论。

T2/B/C PENDING 原因：链式第一步后 `target_box_b` 被推动 >10 mm，第二步按冻结 preflight 判据被拒。**没有放宽判据、没有删除失败样本**，如实记为 INVALID_INFRA。

## 5. P4 技能积累与迁移

- `T3-v1` 晋升成功：证据 episode 1 条（独立验证）+ 回归 1 条（独立验证），`state=PROMOTED`。
- 复用配对（RT1b，3 vs 3）：with_spec **1/3**，without_spec **2/3** → **EVOLUTION_ADVANTAGE_NOT_DEMONSTRATED**。
- 原因诚实记录：晋升 spec 只含 `max_calls/wall_s` 等预算键，不携带行为修复，因此不可能带来收益；检索日志在 `artifacts/round2/reuse_retrieval.jsonl`。

## 6. P5 独立审计结论

`ROUND2_AUDIT_LEDGER.md` 十项：初始状态泄漏 **FAIL→已修**；判据已满足 **FAIL→已修**；自报 vs 独立 **本轮已量化（VCR 61.5/66.7）**；模板冒充 LLM **PASS**；普通重试冒充自演化 **部分 PASS（T3-C 同时含两类，已标注）**；Mock 冒充 Gazebo **PASS**；跨任务比时间 **PASS（已禁）**；历史证据跨分支 **UNVERIFIED（已加状态更正）**；失败样本删除 **PASS（原始行全留）**；能力边界 **PASS（对抗性未声称）**。

## 7. 与第一轮报告的一致性更正

- `BASELINE_AUDIT.md`：落点池化改为 n=12 median 6.23 / mean 6.64 / sd 3.49；顶部加状态更正。
- `SAFETY_AUDIT.md`：“一次运动都没发生”更正为仅指首次集成运行；后续 T1 已发生 2 次 motion。
- `EXPERIMENT_RESULTS.md`：E-C.1 标注被 E-C.2 推翻；说明 independent_success 判据已改。
- `FINAL_REPORT.md`（本文件）：删除与历史 E-021 的“同量级”等价暗示；不再比较跨任务时间。

## 8. 没有证明的事（必须随结论一起引用）

1. 没有证明 C 优于 A/B 的统计显著性：n=5，TSR 差异的 Wilson/McNemar 区间很宽，本轮只作先导。
2. 没有证明 LLM 生成优于模板：T1 B 4/5 vs A 5/5，方向相反。
3. 没有证明“自演化”独立于“预定义重试”的增益：T3-C 的成功同时包含程序自身重试与 spec 修复。
4. 没有证明技能复用有收益：P4 明确 NOT_DEMONSTRATED。
5. 没有真实 VLA/WAM：本轮未接、也不声称。
6. 成本：单次实测 0.012282 CNY；批量 32 次的总成本未在证据中结算（FINAL_SUMMARY cost=null），不臆造。

## 9. 下一步（按性价比）

1. 修 T2 链式：第一步后重新冻结 box_b 初始位（或把链式 preflight 定义为链前一次性检查 + 每步只查目标未满足），再补 T2 B/C。
2. 做 T3 的单变量消融：固定同一程序，分别关闭“程序内重试”和“演化 spec 修复”，才能把两者分开。
3. 把 VCR 作为主指标之一：自报与独立的差值（B 38.5pp、C 33.3pp）比 TSR 更能说明独立验证的价值。
4. P4 只晋升携带行为参数（approach_offset 等）的技能，再测复用。

---

## 10. Round II 追加验证（2026-12-02 下午）

### 10.1 T2 链式重跑（W_R2WIN3，新判据）

链第 ≥2 步不再要求 canonical 初始位（那是链首约束），改查 available / 目标未满足 / 出盘 / 新鲜 / revision 递增 / SafetyLayer 准入；位移只记录。结果：

- B：3×INVALID_INFRA + 2×CHAIN_STEP_FAILED；C：2×INVALID_INFRA + 3×NOT_RECOVERED，0 success。
- 真实原因（不是判据洗白）：① 每步需要 step-scoped instruction；② 第 2 步 pick 报 `ERR_MOTION_FAILED`。
- 结论：T2 B/C 仍 PENDING，链式多步任务在本轮没有跑通；A 5/5 保持。

### 10.2 单变量消融（ABL_R2，真实动作，seed=21，N=5）

| 条件 | 起始 spec | 演化 | 成功 | 最终程序 hash |
| --- | --- | --- | --- | --- |
| no_retry | retries=1 | 无 | **0/5** | 1f108b8f… |
| predefined_retry | retries=2 | 无 | **4/5** | c6ca1e57… |
| evolution_repair | retries=1 | 有 | **4/5**（repaired 5/5） | c6ca1e57… |

(b) 与 (c) 最终程序 sha256 **完全相同**，成功率也相同 → **EVOLUTION_ADVANTAGE_NOT_DEMONSTRATED**。
这条比 TSR 更值钱：它把“普通重试”和“自演化”在单变量下分开了——本轮的自演化只买到“不用人预先写重试次数”，没买到成功率。

### 10.3 WAM 接入（`flexcell_wam`）

- 新增 `WamBackend` Protocol、`Observation`/`ActionChunk`/`WamAction`（frame/representation 显式）、6-DoF→OMX 4-DOF+夹爪投影、`AdmissionBridge`（逐动作过现有 `SafetyLayer.admit`）、`ShadowWamBackend`/`MockWamBackend`/`HttpWamBackend` 骨架。
- 实测：**79 个纯 Python 用例全绿**；shadow fixture sha256 `ddac8151…`；两条 `move_ee` chunk 经 9 项安全检查 **ALLOW**，夹爪直令 **REJECT** `ERR_WAM_GRIPPER_REQUIRES_SKILL`；包内无 rclpy import（AST 测试）。
- **本轮没有任何真实 WAM 推理**：Shadow 是手写固定回放（`is_model_inference=False`），Mock 是故障注入器，HTTP 适配器未连真实服务且未配置端点时构造即 typed error。
- 本机不可行的量化理由：VRAM=0、RAM 15 GB；Wall-OSS-0.5 微调 ≥48 GB、DreamZero 14B、AW-0 无权重。真跑需要 GPU/凭据，记为 Blocker，不伪造。

### 10.4 环境观察（影响复现）

长时间真实窗口后 gz-transport 的 `/gazebo/worlds` 服务会卡死（模型列表 MISSING、reset 的 respawn `transport_ok=false`）；`flexcell stop` → `start` 后 19/19 恢复。已写入复现须知，避免把环境僵死误判成任务失败。

## 11. WAM 接入的实测（2026-12-02 下午，追加）

### 11.1 离线接口与准入

- `flexcell_wam`：79 个纯 Python 用例全绿；fixture sha256 `ddac8151…`；6-DoF→OMX 4-DOF+夹爪投影、`AdmissionBridge` 逐动作过现有 `SafetyLayer.admit`。
- 离线 shadow：2 条 `move_ee` ALLOW（9/9 检查），夹爪直令 REJECT `ERR_WAM_GRIPPER_REQUIRES_SKILL`；包内无 rclpy import。

### 11.2 真机（仿真）执行 shadow chunk —— 不是模型推理

`scripts/wam/live_shadow_exec.py`：手写固定 fixture（`source_kind=hand_written_fixture`，`is_model_inference=False`）→ 投影 → SafetyLayer.admit → broker → `/move_to_pose` → 实测位姿验证。

| action | 类型 | 结果 | 实测误差 |
| --- | --- | --- | --- |
| 0 | eef_se3 到 (0.18, 0, 0.24) | EXECUTED + verified | 7.35 mm |
| 1 | eef_delta_se3 下降 60 mm | EXECUTED + verified | 6.99 mm |
| 2 | gripper_aperture 直令 | REJECT `ERR_WAM_GRIPPER_REQUIRES_SKILL` | — |

另一个**失败关闭**证据：不刷新观测连续 admit 整块时，第 2/3 个动作返回 `ERR_WAM_STALE`（freshness 门），说明动作块不能拿一次旧快照连续驱动机械臂；正确模式是逐动作重新观测（上表即此模式）。

### 11.3 集成修复（真实缺口）

`RosBackend` 原先把 `expected_world_revision` 设为当前 revision，但部署的 MoveToPose 世界门是关闭的（Day-2 配置），服务端据此拒绝每一次 `move_ee`（`ERR_STALE_WORLD`）。已改为默认发 0，并新增 `enforce_world_revision` 开关；freshness 由独立安全层负责，不降低门槛。改动后 `flexcell_agent` 179 个测试全绿。

### 11.4 边界（必须与上面数字一起引用）

- **本轮没有任何真实 WAM 推理**：没有模型权重、没有 GPU（VRAM=0）、没有成功率或泛化结论。
- 上面是**接口/安全门/执行链路**的实测；fixture 是手写的，不代表任何模型行为。
- 真跑 WAM 的 Blocker：DreamZero 14B / Wall-OSS 微调 ≥48 GB VRAM；本机 15 GB RAM、无 CUDA。

---

## 12. Round III（2026-12-02 夜间）：多步链打通、WAM hybrid、栈健康守卫

### 12.1 T2 多步链：两条执行缺陷修好，三个 arm 首次都有配对样本

修的是执行，不是判据：① 每步 step-scoped instruction（不再把整条链给第一步）；② 步间回安全中间位 `move_ee → (0.20, 0.0, 0.25)`，经 `SafetyLayer.admit` + `verify(pose_reached)`（实测 6.26 mm ≤ 20 mm）。

| arm | n | success | TSR | 判据 |
| --- | --- | --- | --- | --- |
| A（FSM `/run_demo`） | 5 | 5 | 100% | CHAIN_VERIFIED×5 |
| B（LLM 程序链） | 5 | 4 | 80% | CHAIN_VERIFIED×4、CHAIN_STEP_FAILED×1 |
| C（LLM + 修复闭环） | 5 | 5 | 100% | CHAIN_VERIFIED×5 |

唯一失败 B/T2-t01 是物理抓取：step2 `pick` 返回 `ERR_GRASP_FAILED`，pick.jsonl 原文 `rise=0.028m < 0.030m`（差 2 mm），相邻尝试 -0.003 / 0.027 m。未放宽判据。
第一轮 tag=round3 因 `revision_advanced` 基准接错（链首 revision 被拿去比回家后的 revision）全判 INVALID_INFRA；行保留，修正后 tag=round3b 重跑。

### 12.2 合并后 A/B/C（R5，T1/T2/T3/T4 × 5）

| arm | n | success | TSR | VCR | FRR |
| --- | --- | --- | --- | --- | --- |
| A | 20（valid 15） | 10 | 66.7% | 100% | 0% |
| B | 20 | 17 | 85.0% | 70.6% | 25% |
| C | 20 | 20 | 100% | 75% | 25% |

口径：T4 负向控制对 B/C 计 success（成功拒绝自报），A 的 5 次为 expressibility 不计分母；T2 取 W_R2WIN4，其余沿用 W_R2WIN2。n=5/格，仍是先导样本，不做显著性声明。
B/C 的 VCR 仍显著低于 TSR（70.6%/75%）：自报成功多于独立确认，这是本轮最稳定的负面发现。

### 12.3 WAM hybrid：动作块 + 经典技能共用一道安全门

`scripts/wam/hybrid_shadow_pick_place.py`：手写 fixture（`is_model_inference=false`）的两条 `move_ee` 经 `AdmissionBridge` → `SafetyLayer.admit` 执行（实测误差 2.80 mm / 6.71 mm），夹爪直令被拒；随后 `pick → place → verify_at` 同一 broker 完成，最终 `object_at_zone` 误差 10.83 mm，`independent_success=true`。
关键契约：**每个动作前重新观测并重新实例化 chunk**；整块一次预测的 chunk 在第一个动作后会被 `ERR_WAM_STALE` 正确拒绝（前面 live_shadow_exec 已实测该拒绝）。
仍然**没有任何真实 WAM 推理**：fixture 是手写的，无权重、无 GPU。

### 12.4 栈健康守卫（工程演化）

`scripts/evo_lead/stack_guard.py`：独立探测 `flexcell_admin health` + `gz model --list`，分类 HEALTHY / GZ_TRANSPORT_WEDGED / STACK_DOWN / DEGRADED；`--repair` 才重启**本地仿真栈**（无硬件路径），4 个离线单测通过，实测在线栈返回 HEALTHY。

### 12.5 本轮仍未证明

1. C 的 100% vs B 85% 不是显著性结论（n=5/格）；T3 才是二者差异的主要来源。
2. 自演化仍未与“预定义重试”分离出成功增益（R2 单变量消融：两者最终程序 hash 相同、4/5 vs 4/5）。
3. VCR 差距说明独立验证仍在持续抓到自报过度乐观。
4. WAM 只是接口与执行链路；模型能力未验证。

---

## 13. Round IV：五小时路由组模型班次（2026-12-03 00:04–04:21）

### 13.1 设置

模型换成 Magpie 路由组 `group/group`（OpenAI 兼容网关，非 DeepSeek 官方端点）；同一套冻结判据、同一安全层、同一 seed 规则；9 个窗口、136 条 merged trial、**777,415 tokens**。04:21 到时停止，04:45 自动关栈。

### 13.2 结果（tag 去重后）

| task | B | C |
| --- | --- | --- |
| T1 | 16/24 = **66.7%** | 17/21 = **81.0%** |
| T2 | 3/5 = 60.0% | 3/4 = 75.0% |
| T3（注入） | 10/23 = **43.5%** | 18/26 = **69.2%** |
| T4（负向控制） | 4/4 = 100% | 5/5 = 100% |

按任务合计：T1 33/45（73.3%）、T2 6/9（66.7%）、T3 28/49（57.1%）、T4 9/9（100%）；INVALID_INFRA 已单列（T1 11、T2 1、T3 11、T4 1）。

### 13.3 能说的与不能说的

**能说（方向性）**：同一组模型下，C 在 T1（+14.3pp）、T2（+15.0pp）、T3（+25.7pp）都高于 B。演化闭环在弱模型上仍把成功率往上推，方向与 Round II/III 一致。

**不能说**：
1. 这不是显著性结论（每格 n 小、INVALID 率不同，T3 的 B/C 有效样本 23/26）。
2. **组模型整体明显弱于 deepseek-flash**：同任务 T3 的 C 为 69.2% vs deepseek 的 5/5，T1 的 C 为 81.0% vs 5/5。模型选择的影响大于本轮任何演化差异。
3. 仍不能把 C 的增益单独归给“自演化”：R2 的单变量消融显示最终程序与预定义重试相同；本轮 C 的增益更可能来自“失败后多轮重试 + 回归探针”，不是新策略。

### 13.4 证据质量（必须一起引用）

- **harness bug 12 条**：10 条 C 的 `NameError: time`、2 条 T3/B 的 `Provenance` 当 dict；均已修复并用 shift4b/shift4c 重跑，旧行保留。
- **证据覆盖 12 条**：上述修复批次写回了同一 trial 目录，raw 日志被覆盖；rows.jsonl 与 shift.log 原始行仍在，但这些 trial 的失败原因只能引用 rows/summary 级证据，不能引用 raw。已写入 `ROUND4_SHIFT.md §3`。
- **reset 抖动**：s44 的 T1/B、T3/B 共 10 条因 `reset_verified` 失败判 INVALID_INFRA；加有限 reset 重试后 s45 同位置恢复 3/5。重试只重跑 reset，不改判据；收到第 2/3 次才成功的 trial 标 `reset_transient`。
- 栈守卫生效：guard 周期 before/after 均 HEALTHY，未重启栈；无 gz 僵死。

### 13.5 结论

路由组模型可以作为真实 author/action-chunk 后端跑完整实验，但它的程序质量低于 deepseek-flash；本轮**没有**产生“换模型带来更好演化”的证据。五小时班次的价值是拿到一组独立的模型外样本：C 的方向性优势在弱模型上仍存在，但绝对水平下降，且部分 trial 受 reset 抖动影响。
