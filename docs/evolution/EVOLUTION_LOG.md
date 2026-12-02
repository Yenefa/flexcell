# EVOLUTION LOG — EvoBot 本轮演化日志（2026-12-01）

> 循环：Audit → Hypothesis → Implementation → Test → Evidence → Review → Commit。
> 每条记录：时间 / 假设 / 动作 / 结果 / 判断。失败也记录，不删。

---

## R0 — 环境审计与基线（16:32 – 17:15）

**H0**：仓库处于"可运行"状态，只需重跑测试即可建立基线。
**结果：证伪**。首次 `setup/flexcell start` 直接失败。

- A0.1 观察：`START FAILED: gz world not ready`；`gz model --list` 超时；`controller_manager` 反复等 `/robot_description`。
- A0.2 诊断：写 rclpy pub/sub 探针跑 4 组 DDS 配置矩阵（见 BASELINE_AUDIT §3.2）。
  **根因**：`ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST` 会让 `rmw_cyclonedds_cpp` 用自己的配置覆盖 `CYCLONEDDS_URI`，
  丢掉 1400B MTU 上限；本机现有多张网卡（docker/br-*/veth/tailscale）导致分片路径失败，`/robot_description` 到不了 `controller_manager`。
- A0.3 修复：`setup/cyclone_loopback_mtu.xml`（固定 lo + MTU）+ `GZ_IP=127.0.0.1`，去掉 discovery-range 变量。
- A0.4 结果：`START OK`，19/19 健康检查，21 s。

**判据**：修复不是猜的 —— 矩阵里 26/0/27/32 四个数字可复现（BASELINE_AUDIT §3.2）。

- A0.5 基线实测：功能窗口 GATE ALL PASS；重复窗口 **4/5 成功**，落点 3.40–13.57 mm，单任务 ~28 s。
- A0.6 结构发现：仓库被切成 20 个 worktree；研究进度最新的 `autonomous/flexcell-remediation`(8fbc715e) 从未合并进可运行工作区。
  → 派 prior-art-auditor 专门审计，结论见 `PRIOR_ART_AUDIT.md`。
- A0.7 术语核对：任务书的 "Level B / Level C / W5-E2d" 在本仓库 0 命中（属另一条研究线），本审计不使用它们。

---

## R1 — 架构契约先冻结，再并行（17:00）

**H1**：三个人同时改代码而不冻结接口，会产生不可集成的碎片。
**动作**：先写 `docs/evolution/ARCHITECTURE.md`（分层 + 不变量 I1–I5 + 冻结签名）与 `flexcell_safety/model.py`（共享数据模型），再分派写作用域：
`flexcell_agent/`（runtime-engineer）、`flexcell_safety/`（safety-verifier）、`scripts/evo/`（benchmark-runner）、`flexcell_evolution/`（Lead）。
**结果**：并行 5 小时后无文件冲突（写作用域不重叠）。

**H1b**：外部调研（research-analyst）会给"不要做 LLM 直跑 Python"的建议。
**结果：成立且有用**。RestrictedPython 官方措辞是 trusted environment，不是安全边界。
→ 决定把程序执行定义为**能力边界**（子进程无 import、能力走 RPC、父进程裁决），并在所有文档里拒绝把它说成"安全沙箱"。

---

## R2 — 自演化闭环（Lead，18:00 – 18:40）

**H2**：诊断必须由**证据字段**驱动，而不是由程序自报的文字驱动；否则 recovery 会修错东西。
**动作**：`flexcell_evolution/{episode,diagnose,propose,retain,loop}.py`，
诊断把失败映射到 10 个阶段（authoring/safety/perception/planning/control/execution/verification/communication/budget/unknown），
修复只改**任务 spec**（不改安全阈值、不改验证容差），并用 `never_loosen_safety` 硬约束堵死"用放宽安全换成功率"这条路。

**测试**：18 个单测，首轮 3 红：
1. 程序级 TIMEOUT 且无失败调用 → 被误判成 verification 阶段（应为 budget）；
2. `max_calls` 夹紧只作用于 patch 的键，spec 里已有的超大值原样存活；
3. `register_candidate` 计算了 version 却没写进记录；`latest()` 在"同版本状态迁移"下取错行。
**修复后**：`18 passed`。
**判断**：这三个都是"测试先发现"的真实缺陷，不是凑数 —— 尤其 (2) 会让"预算上限"这个安全约束失效。

---

## R3 — 待续

（后续轮次在本文件追加：集成真仿真运行、A/B/C 对照、安全审计、最终结论。）

## R4 — 前作审计（并行收尾，提交后追加）

**H4**：前作已经跑过同一使命，其"成功结论"可以直接引用。
**结果：强烈证伪**。`docs/evolution/PRIOR_ART_AUDIT.md`（168 行）逐条给出撤回证据：
- 『恢复把 T08 从 2/5 提到 4/5』Fisher p=0.5238、McNemar p=1.0，**不显著**；
- 『18/18 成功』是自有判据，同一批冻结评测器给 `terminal_passed 7/18、passed 0/18`；
- 『位置泛化失败/几何不变量/算术不可满足』整组撤回；
- 『A′/B 配对完成』是 oracle 误标，`paired.sh` 从未编译。
**硬约束（已吸收进本轮）**：n=5 只能作点估计；不引用 `passed=true`/`status=SUCCESS` 摘要位；
`C-no-verify` 一类对照必须回到独立判据。本轮 FINAL_REPORT 因此给 CONDITIONAL GO，且明确不引用 dry-run 数字。

## R5 — Round II：真实 LLM、真实注入恢复、真实配对窗口（2026-12-02）

**H5**：第一轮的架构能在真实 Gazebo 上产生可归因的能力差异。
**结果：部分成立。** REAL_WINDOW seed=21 trials=5：
- T1 非平凡单物体：A 5/5、B 4/5、C 5/5；
- T3 注入故障：**A 0/5、B 4/5、C 5/5**（C 的恢复经独立验证）；
- 但 B/C 的 Verified Completion 只有 61.5%/66.7%——自报成功多于独立确认，这是本轮最重要的负面发现；
- T2 链式 B/C 因冻结 preflight 拒绝而 PENDING；P4 复用无收益（NOT_DEMONSTRATED）。
**判断**：LLM 程序 + 运行时修复在注入恢复上明显优于固定 FSM；但“自演化优于预定义重试”未被单变量隔离，不能宣称。

## R6 — 追加验证 + WAM 适配器（2026-12-02 下午）

**H6**：Round II 的 T3 结果能否归因于“自演化”而不是“普通重试”？
**结果：不能。** 单变量消融（同 template 程序、同 seed、N=5）：no_retry 0/5、predefined_retry 4/5、evolution_repair 4/5；(b)(c) 最终程序 sha256 完全相同 → EVOLUTION_ADVANTAGE_NOT_DEMONSTRATED。
**H7**：WAM 能否接进现有安全层而不破坏边界？**接口层面成立**：79 单测全绿，shadow chunk 经 SafetyLayer 全 ALLOW、夹爪直令 REJECT；但**没有任何真实 WAM 推理**（无 GPU/权重），仅适配器 + 回放。
**环境**：长窗口后 gz-transport 会僵死；stop→start 恢复。

## R7 — WAM shadow 真机执行 + 集成修复（2026-12-02 下午）

**H8**：WAM 动作块能否经独立安全层安全地驱动真实（仿真）机械臂？**链路成立**：shadow fixture 两条 move_ee 经 admit→broker→MoveToPose 执行并实测通过（7.35/6.99 mm），夹爪直令与陈旧块被拒。
**修复**：RosBackend 的 expected_world_revision 默认发 0（部署的 MoveToPose 世界门关闭，否则每次都 ERR_STALE_WORLD）；freshness 仍由安全层把关，179 tests 全绿。
**边界**：仍无任何真实 WAM 推理。

## R8 — Round III：T2 多步链打通 + WAM hybrid + 栈守卫（2026-12-02 夜）

**H9**：T2 的失败是判据问题还是执行问题？**执行问题**：step-scoped instruction + 步间回安全位后，A 5/5、B 4/5、C 5/5；B 的唯一失败是物理抬升 28mm<30mm。
**H10**：WAM 动作块能否与经典技能共用一道安全门完成抓放？**能**：hybrid shadow 两条 move_ee 经 admit 执行（2.80/6.71 mm），pick/place/verify 通过（10.83 mm）。仍非模型推理。
**工程**：stack_guard 分类/修复 gz-transport 僵死，4 单测 + 在线 HEALTHY。

## R9 — Round IV：路由组模型接入（2026-12-03 凌晨）

**H11**：路由组 group/group 能否作为 LLM author 与 action-chunk proposer 的真实后端？**能**：author 一次 6,700 tokens 生成合法程序；action-chunk 797 tokens / 5.03 s 返回 2 路点。
**边界**：action-chunk 不是 WAM（is_world_action_model=False），不得报 WAM 成功率。
**进行中**：五小时班次用 group/group 跑 T1/T2/T3/T4 的 B/C 窗口，04:45 自动关栈。

## R10 — Round IV：五小时路由组模型班次（2026-12-03 凌晨）

**H12**：把 author 换成路由组 group/group 后，A/B/C 结论是否保持？**部分保持**：C>T1/T2/T3 在组模型下仍成立（T1 81.0 vs 66.7、T3 69.2 vs 43.5），但绝对水平显著低于 deepseek-flash；组模型 T3 的 C 只有 69.2%，deepseek 为 5/5。
**H13**：五小时班次是否产生新证据？**是，但主要是模型差异与工程可靠性**：777,415 tokens、9 窗口、136 trial；harness bug 12 条已修并重跑；reset 抖动经有限重试消除；栈守卫未触发重启。
**结论**：模型选择的影响大于本轮演化差异；不能把组模型结果当作演化优势。
