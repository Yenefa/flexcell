# 前作审计 — EvoBot / Self-Evolving Agentic Robotics（只读）

**审计日期** 2026-12-01 · **审计对象** B = `C:\Users\fuker\Desktop\workspace\project-033-flexcell\wt-comp`，branch `autonomous/flexcell-remediation`，HEAD `8fbc715e2cbe9bccad3fbf0ee70f923f16afeb6c`，`git status --porcelain -uall` 为空。
**交付目标** A = WSL `/home/ros/agentic_workcell_ws`，branch `evolution/embodied-coding-agent`（基线 `89f5a40`）。
**引用约定** 下文 `B/path:line` 指 wt-comp 内相对路径及行号；`A/path` 指 WSL 旧基线内路径；裸 hash 为 wt-comp 内可解析的 commit。所有行号均取自本次实际读取，未复述宣传口径。

**纪律声明**：全程只读。对 B 只做了文件读取、目录列举和只读的 `git log/status/branch/cat-file/show/merge-base`，未改文件、未提交、未切分支、未跑仿真、未跑 pytest。对 A 只做了文件读取与目录列举。文中凡"文档说 X 但代码/证据看不出来"处均显式标注矛盾。

---

## 1. 一句话结论

前作把 EvoBot 从"没有可判定证据"推进到"T08 推送能产出完整物理证据链并在个别试次拿到 `passed=true`"（B/docs/FACT_STATE_20261112.md:84-92、:400-411），同时把验收器、基线 A′ 标签、泛化分母、"物理上不可能"等一批结论逐一撤回（同文件 :790-812、:868-913、:1701-1766）；但它**卡在三个地方**——证据链的两个阈值（夹爪 0.002、抬升 0.005）把正确推动判成失败（:1548-1594）、规划器在归档中从不犯错导致 L7/L4 没有任何可学的样本（:917-928、:988-1010）、以及最新一条"已修复、9/9 独立验证"的证据**根本不在当前分支上**（:1701-1766 引用的 `develop/physical-capabilities-20261113` 及 commit `3c6292f8` 均非 HEAD 祖先，见 §8）。**L4 Develop 始终未跨过；T08 在 wt-comp 本分支上仍应表述为"Simulation Tested，最多 2 个干净 held-out 试次"，不得写成已解决。**

---

## 2. 能力阶梯 L1–L8 的真实状态

阶梯定义见 B/docs/EVOBOT_NORTH_STAR_MISSION_S8_S14_AUTHORITATIVE.md:229-269 与 B/docs/EVOBOT_VISION.md:38-53；下表以自动生成的 B/docs/CAPABILITY_LADDER.md:74-84 为主判定，逐条对照撤回记录。注意这是**机器人能力阶梯**，与证据阶梯 Designed→…→Generalization Tested（B/docs/EVOBOT_MASTER_GOAL_20261112.md:183-200）不是同一把尺。

| 级 | 名称 | 前作"声称" | 证据等级（可核实） | 是否被撤回 / 修正 | 证据路径 |
| --- | --- | --- | --- | --- | --- |
| L1 | Execute | "已验证：T01–T06 回归 6/6→6/6"；A-v2 71/72=98.6%，False Success 0 | **Simulation Tested**（仿真内，非真机、非跨环境）；A-v0 的 44/72 明确无效 | A-v0 数字撤销（进程泄漏 136 孤儿）；A-v2 的 72 verdict 混用 evaluator 0.2/0.3/0.4，但 v0.5.0 重评 72/72 一致 | B/docs/CAPABILITY_LADDER.md:76；B/docs/FACT_STATE_20261112.md:277-280；B/docs/PROJECT_STATUS.md:57-70 |
| L2 | Compose | "部分：T05 中转 6/6" | **Simulation Tested，单类组合** | 无撤回；但不得写成通用组合能力 | B/docs/CAPABILITY_LADDER.md:77 |
| L3 | Recover | "已验证（有界）：合并 32 例 R=32 > B=30"；另测 P1 recover 18/24=75% | **Simulation Tested**。30/32 与 32/32 的 Wilson95 区间**高度重叠**；75% 来自归档、零新增 Gazebo 运行 | 部分撤回：round-17/19 的 ±3.44 mm "能力上限"被 round 34–38 撤回；round-19 的 n=53/arm 被 round 20 的配对设计取代；"恢复提升通过率"始终未获统计支持 | B/docs/CAPABILITY_LADDER.md:30-36,78；B/docs/FACT_STATE_20261112.md:748-758,777-786；B/setup/acceptance/evobot_lead_paired_audit_20261112/README.md:33-43 |
| L4 | Develop | 曾声称"Agent 自主开发新技能" | **未达成**：无 agent 自建新技能；唯一修复提案 `PROPOSED - awaiting human approval` | 未撤回，但从未成立；不得把 skill curator 的 42 个单元测试算作成果 | B/docs/CAPABILITY_LADDER.md:79,85-90,118-123；B/docs/FACT_STATE_20261112.md:338-346 |
| L5 | Improve | "提案已预注册、依据已更正" | **待人工批准，未实施**；`approved: false`，改动位置结论只到 `place_server.py` | 未撤回；"释放状态修复已实施"从未成立 | B/docs/CAPABILITY_LADDER.md:80,89-90；B/docs/CAPABILITY_REPORT_20261112.md:182-201；B/docs/FACT_STATE_20261112.md:317-323 |
| L6 | Learn | "骨架：经验库+诊断+回归门，Unit Tested" | **Implemented/Unit Tested**；7 条记录、2 条 provenance-verified、**0 条 review-grade**、检索 0 条 lesson | 多项撤回：4 条种子记录因溯源造假被拒（round 13）；"可检索"从未成立；word denylist 两次被同义词绕过 | B/docs/CAPABILITY_LADDER.md:81,85-90；B/docs/FACT_STATE_20261112.md:688-728,988-1010 |
| L7 | Transfer | "未观察到（原因已查明）" | **未观察到**：64 次运行中 0 次可归因于规划；8/32 实例两次结果翻转（25%） | 不是撤回而是根因判定：规划层零错 ⇒ 没有可迁移的规划经验；`EVOLUTION_ADVANTAGE_NOT_DEMONSTRATED` | B/docs/CAPABILITY_LADDER.md:45-68,82,92-107；B/docs/FACT_STATE_20261112.md:917-928 |
| L8 | Generalize | 曾声称 T08 "Generalization Tested, n=3" → n=2 | **仅 Simulation Tested**（独立复核推翻标签）；族内规则==LLM 64/64、跨族规则 0/16 vs LLM 16/16 属"部分成立" | **明确撤回**：n=3→n=2→标签降级；分母两臂都跑三个种子、事后选臂；同实例两分钟给出相反裁决 | B/docs/FACT_STATE_20261112.md:836-913；B/docs/CAPABILITY_LADDER.md:83；B/docs/STATUS_AND_EVIDENCE_20261112.md:51 |

**跨表矛盾（低优先但需知道）**：B/docs/EVOBOT_VISION.md:51-53 仍写 "Level 1 is not yet claimed"，而同一仓库的 generated ladder 已判 L1 已验证；B/docs/CAPABILITY_REPORT_20261112.md:28 把 held-out n=6/5/6 标为 "Generalization Tested（有界）"，与 L8 的"仅部分成立/未测"是不同任务族，不可互相引用。

---

## 3. 被撤回 / 不得引用的结论清单（最重要）

> 依 B/docs/FACT_STATE_20261112.md（append-only，后条覆盖前条）逐条列出。"最终裁决"是当前唯一可引用口径。

| # | 原文 / 声称 | 撤回理由 | 出处（文件:行） | 最终裁决 / 可引用说法 |
| --- | --- | --- | --- | --- |
| 1 | "no task in this benchmark has ever been instantiated at its declared pose"（B/CAPABILITY_REPORT_20261112_R2.md:144-147 同款） | **过宽**。实测 train 0/72、val 0/36、held_out/public 0/36 受影响；只有 t08_dev 2/3、t08_unseen 3/3 受影响 | B/docs/FACT_STATE_20261112.md:75,393,419；B/docs/CAPABILITY_REPORT_20261112_R2.md:144-147 | 仅 T08 dev/unseen 有 spec-vs-world 位姿偏移，已由 `inject_instance_poses.py` 修复（11 测试，B:395） |
| 2 | "blue block moved 0.030/0.010/0.050 m" | Lead 自己的错误：`target_box_b` 世界位移六次全为 **0.000000 m**；子句距离其实是 spec 起点与世界终点的差 | B/docs/FACT_STATE_20261112.md:78；B/docs/CAPABILITY_REPORT_20261112_R2.md:134-136 | 不得引用；位移数字也被双向扭曲（147.45 vs 155.32；54.82 vs 19.85 mm，R2:137-139） |
| 3 | "0/6 unseen" / "T08 fails to generalise" | 六次"未见"跑的是 dev 世界，按未见几何评分 ⇒ INVALID_INFRA，从未测过 | B/docs/FACT_STATE_20261112.md:73,79；B/docs/CAPABILITY_REPORT_20261112_R2.md:115-149 | 表述为"当时未测"，不是"失败" |
| 4 | "any task in this benchmark" 的 held-out 泛化结果被污染 | 担忧本身无效：held_out/public 36 个 spec 均正确实例化 | B/docs/FACT_STATE_20261112.md:394（与 B/docs/STATUS_AND_EVIDENCE_20261112.md:105 仍写 "never checked" **矛盾**） | held-out n6 的污染指控撤销；但 STATUS 页面该行是陈旧陈述 |
| 5 | "恢复策略把 T08 从 2/5 提升到 4/5" | n=5，Fisher 双侧 **p=0.5238**，Wilson95 大幅重叠；且 2/5 与 4/5 来自**两个不同实验** | B/docs/FACT_STATE_20261112.md:71,262-270,777-786；B/setup/acceptance/evobot_lead_statistical_audit_20261112/README.md:18-39；.../evobot_lead_paired_audit_20261112/README.md:45-60 | 只能说：配对内 3/5→4/5，**1 例改善、0 例恶化，McNemar exact p=1.0**；分布下界 2.6→74.0 mm 是真实的分布性结论 |
| 6 | "n≈22/arm 即可检出效果" | 循环论证：80% vs 40% 来自同一 n=5 样本；后续又发现配对设计更省 | B/docs/FACT_STATE_20261112.md:762-773；B/docs/HANDOFF_20261112_R31.md:25-28 | round-19 的"14.7%/38% 每抽率、n=53/arm"也撤回；不要以此排期 |
| 7 | "这条臂做不了 T08 / ±3.44 mm 重复度撞 2.5 mm 悬崖 / 请求字段路线关闭" | 测的是**扣掉 trajectory 的 harness**；`evaluate.py:227` 缺轨迹即 fail-closed，所有试次被强制判 False | B/docs/FACT_STATE_20261112.md:732-744,790-812；B/docs/HANDOFF_20261112_R31.md:36,54-56 | "机器人不能做"撤回；真正的阻塞是证据管线。±3.44 mm/20.37 mm 这个**测量值**本身仍在 :736，但不得当能力上限 |
| 8 | "0/26 次尝试成功" | 状态文件没有 `trajectory` 键，子句对所有试次失败；测的是评分调用 | B/docs/FACT_STATE_20261112.md:802,827-832；B/docs/MISSION_UPDATE_20261112_R22.md:44 | 作废；不得引用 |
| 9 | "T08 Generalization Tested, n=3" | 分母事后选择（两臂都跑三个种子，保留通过的臂）；无预注册 primary | B/docs/FACT_STATE_20261112.md:868-884,911-913；B/docs/MISSION_UPDATE_20261112_R22.md:45-48 | 先降 n=2，再降级标签 |
| 10 | "Generalization Tested（n=2）" | 同实例两次相隔两分钟得 121.7/147.1 mm 相反裁决；两实例同族、几何仅差约 30 mm；臂是结果出来后选的 | B/docs/FACT_STATE_20261112.md:868-913 | **正确表述**："Simulation Tested — T08 push，2 个干净 held-out 实例，zero false success" |
| 11 | "18/18 in-zone / 12/12 / 6/6 成功" | 用的是自己的判据（盒心进区），不是冻结评测器；同一批 `terminal_passed 7/18, passed 0/18` | B/docs/FACT_STATE_20261112.md:1464-1495,1548-1560,1603-1608；commit `2549f260`/`44fce358` 的消息仍写着旧数字 | **WITHDRAWN**；不可引用任何 rounds 81–82 成功率 |
| 12 | R/t1 有"弧度/米单位错误，应为 0.040 rad" | URDF 该关节为 **prismatic**，位置单位就是米，0.002=2 mm | B/docs/FACT_STATE_20261112.md:133-148,409；B/docs/CAPABILITY_REPORT_20261112_R2.md:80-84 | 单位错误说法**被推翻**；字段命名 `aperture_travel_rad` 错但值对，冻结未改名 |
| 13 | R/t1 的夹爪门失败是"UNRESOLVED" | 后续 G1/G3 标定证明 3.057 mm 落在推动总体内，是**假拒绝** | B/docs/CAPABILITY_REPORT_20261112_R2.md:80-84（陈旧）；B/docs/FACT_STATE_20261112.md:404-408 | 裁定为 FALSE REJECTION；**限值未改**，仍保持 `passed=false` |
| 14 | "夹爪门能区分抓取与接触（手指抵住物体宽度停下）" | G1 抓 35 mm 方块与 G3 空抓终点 −0.001272 / −0.001692，仅差 0.42 mm，且两者 `reached_goal=True, stalled=False`；门量的是驱动完成度 | B/setup/acceptance/.../verify.py:302；B/docs/FACT_STATE_20261112.md:404-409 | 前提被 REFUTED；强可观测量是**抬升**（G1 97.4 mm vs 推动 0.02–2.37 mm） |
| 15 | "box tips 92° / 7.25 mm 是几何不变量 / lift bound 算术上不可满足 / 任务物理矛盾 / 必须抬阈值或加宽底座" | 从**一个失败姿态**推广成任务不变量；另一分支用同一冻结评测器得到 9/9、`max_lift_m=2e-05`，盒体是滑移不是翻滚 | B/docs/FACT_STATE_20261112.md:1619-1696,1701-1766 | **整体 WITHDRAWN**；仅可作为"我的 harness 的观察"，永远不可作为任务限制 |
| 16 | "round 68：retreat lift 是修复" | 重复实验显示 lift 只消除 mode A，同时放开 mode B/C，成功率 4/6 vs 4/6；且后来 staging race 修复证明三种 mode 是**起始姿态错误**的产物 | B/docs/FACT_STATE_20261112.md:1406-1413,1497-1509 | 撤回"修复"与"三 mode 是推动机制属性" |
| 17 | "evaluator 漂移 = 未授权修改，尺子不可问责" | 每个改动都有提交说明；`capability_baseline.json` 停在旧 commit `8e1ba83b` 未刷新 | B/docs/FACT_STATE_20261112.md:932-984 | 降级为**陈旧 pin 的簿记缺陷**；但仍未 re-pin |
| 18 | "A′/B 配对执行已完成（12 同/5 异）" | "A′"列其实读 `expected_goal` 的 **oracle**；`evobot_p0_paired.sh` 的 heredoc 无法编译，全仓无 `paired.tsv` | B/docs/FACT_STATE_20261112.md:286-291；B/docs/CAPABILITY_REPORT_20261112_R2.md:155 | MISLABELLED / NOT_RUN；goal §6.4 门未关 |
| 19 | "A-v0 44/72 是能力" | 136 孤儿进程，load_after 2.48→19.89，模板顺序与执行位置完全混淆 | B/docs/FACT_STATE_20261112.md:278；B/docs/PROJECT_STATUS.md:57-75；B/docs/CAPABILITY_REPORT_20261112.md:38-45 | INVALID as capability measure；T05/T06 的因果故事同样撤回 |
| 20 | "false_failure=true 说明执行器有缺陷" | 无 agent claim 时该字段退化为 `== passed`，所有 9 个 B 运行都是 true，包括 8 个干净运行 | B/docs/FACT_STATE_20261112.md:329-334；B/docs/CAPABILITY_REPORT_20261112.md:42-45 | 它测的是 claim calibration，不是执行正确性 |
| 21 | "Development Skill 提升了开发效率 / 42 测试是成果" | 全历史 295 分支/819 commits/2104 个 .py/206 个 .sh，**0 次调用**；42 个测试只测形式良好 | B/docs/FACT_STATE_20261112.md:988-1010；B/AGENTS.md；B/development_skills/USAGE_LEDGER.jsonl:1-22（只有注释、无记录） | 未尝试 ≠ 无效；不得宣称效果 |
| 22 | "17/18 across six seeds" | 只在 commit `7bbe590b` 的消息里；`git diff --name-only 7bbe590b^ 7bbe590b` 为 0 文件 | B/docs/STATUS_AND_EVIDENCE_20261112.md:70-78 | 只能写作"commit message 声称，不可独立核验"；11/15 与 7bfb14fd/9268af8b 同样空提交且已撤回 |
| 23 | "8 of 15 T08 failures" | 分母含 6 次作废的 unseen 试次 | B/docs/FACT_STATE_20261112.md:106-108 | 撤回；有效分母为 9 个 dev 试次，1 次 passed |
| 24 | ROS domain 241–246 失败 ⇒ "harness 确定性地坏了" | ROS 2 domain 只支持 0–232；`ROS_DOMAIN_ID=183` 一直可用 | B/docs/FACT_STATE_20261112.md:1083；B/docs/HANDOFF_20261112_R31.md:44-47；B/docs/MISSION_UPDATE_20261112_R22.md:42 | 基础设施误判，撤回 |
| 25 | round 25 "grip holds/grips slips / carried drag"、round 22 "approach_clearance 0.02 < finger offset 0.021 解释反向" | 推动时夹爪**从未被下发闭合命令**；真正原因是 ee frame 比手指前 44.3 mm，手指在盒顶上方 21.7 mm，摩擦拖拽无确定方向 | B/docs/FACT_STATE_20261112.md:1079-1097,1102-1145,1129-1135 | 保留 round-24 视觉机制 + round-27 量化；两种旧说法 WITHDRAWN |
| 26 | "T07 算术不可行 / T09/T10 有具体不可行结论" | 这些任务**没有 spec 文件**，只能标 NOT_RUN | B/docs/CAPABILITY_REPORT_20261112.md:265-278；B/docs/CAPABILITY_REPORT_20261111.md:35-38 | 旧结论不作为现有能力引用 |
| 27 | "MISSION §8–§14 仍缺失 ⇒ BLOCKED_MISSION_TEXT_MISSING" | 仓库副本已含 §8–§14（412–695 行），由 commit `a1d70946`（2026-11-12 11:29）恢复；而 STATUS 页最后修改于 17:42（`fcd50478`） | B/docs/EVOBOT_NORTH_STAR_MISSION.md:8-15,398,402-411,412-695；B/docs/STATUS_AND_EVIDENCE_20261112.md:23；B/docs/FACT_STATE_20261112.md:10；commit `a1d70946` | **陈旧阻塞标签**。正文可读；未核实的是它与作者原仓库文件是否逐字一致（作者自己声明不保证，S8_S14_AUTHORITATIVE.md:5-6）。D 仍为 `D_UNDEFINED_IN_AVAILABLE_SOURCES`（MISSION_TEXT_STATUS:19-33） |

---

## 4. 前作已实现、可复用的模块（**只评估，不搬运**）

所有列出的文件本次只读取了头部注释与 import；未运行。判定"纯 Python"=头部仅标准库 import、无 `rclpy/rospy`（已逐文件核对）。

| 模块（B 路径） | 作用 | 依赖性质 | 搬到 A（WSL 旧基线）的可行性 |
| --- | --- | --- | --- |
| `runtime/planner/run_baseline_a_prime.py`（83 行） | 任务→观察→规则计划；明确不读 `expected_goal`，零模型调用 | 纯 Python + 同目录 `public_observation` | **高**：整目录拷贝即可；A 无 `runtime/` 目录，需新建。但只产出 plan.json，不证明机器人能力 |
| `runtime/planner/run_baseline_b.py`（187 行） | 只用 instruction+observation 生成 agent 计划；自带"不读 held_out/evaluators"守卫与预算门 | 纯 Python；模型调用走预算门 | **中**：逻辑可复用；A 无预算门与任务 spec 目录，需替换凭据/输入层 |
| `runtime/planner/verify_baseline_b.py`（262 行） | 变异测试：证明验证器**能失败**；含"空输出不算通过"守卫 | 纯 Python + subprocess | **高**：无 ROS 依赖，可直接用于 A 的验证器自检 |
| `runtime/recovery/recovery_driver.py`（164 行）+`goal_check.py`（91 行） | 从执行证据（非评测器）触发有界重试；goal_check 用计划自带容差判断"是否已达成"，多段同物拒判 | 纯 Python，读 task.out/plan.json | **中高**：模式值得复用；A 已有自己的 `src/flexcell/flexcell_skills/contracts/recovery.py` 与 `flexcell_evolution/retain.py`，建议对齐接口而非整搬 |
| `runtime/verifier/claim.py`（99 行） | 双条件 claim 检查（计划目标容差 + zone 半径）；多阶段同物返回 None 而非猜 | 纯 Python（json/math） | **高**：可作为 A 的 `flexcell_safety` 独立裁决器参考；无 ROS |
| `evolution/experience/store.py`（131 行）+`verify_provenance.py`（166 行） | append-only 哈希链经验库；证据字符串/数值按类型结构校验，fail-closed | 纯 Python | **中**：机制可复用；但注意 word denylist 被同义词绕过两次（文件头注释），且 provenance≠lesson 正确（B/FACT_STATE:726）。A 已有 `flexcell_evolution/{diagnose,propose,retain}.py`，先对接口 |
| `evolution/validation/gate_differential.py`（153 行） | 只拒绝**新增**失败；并还原验证器运行期间弄脏的归档文件 | 纯 Python + subprocess | **中**：依赖 B 特有的 109 个 `setup/acceptance/*/verify.py` 与 `known_failures.json`，A 无同形资产 |
| `benchmark/evaluators/evaluate.py`（361 行，`EVALUATOR_VERSION=0.5.0` at :20） | 纯函数独立终态评测；push 子句缺 trajectory 即 fail-closed（:221-241） | 纯 Python（json/math） | **高（作为参考）/低（作为冻结件）**：逻辑可移植；但 pin 陈旧且 :328 的 0.002 "calibrated" 无出处、:327 把 `max_vertical_m` 当 `max_lift_during_m` 传入——搬前必须先解决这两处 |
| `benchmark/evidence/schema.py`（339 行）+`verify.py`（499 行） | t08-evidence/1.0 证据 schema 与 9 门验证 | 纯 Python；**数据契约绑 Gazebo 插件** `flexcell::PhysicsTrace/v1` | **中**：A 已有 `flexcell_gazebo/src/{ContactTrace.cc,PhysicsTrace.cc}`（本次确认存在），插件侧基础在；但 3 门依赖产出方自报、manifest 封印无门校验（B/FACT_STATE:219-249），不可原样当"防伪" |
| `setup/acceptance/evobot_t08_instance_pose_20261112/inject_instance_poses.py` | 在世界**副本**中注入 spec 声明的物体位姿，含拒绝路径与回读断言 | 纯 Python（XML 改写） | **高**：A 当前无 T08 spec/世界集（本次确认），所以没有立即可用对象；但机制是修复泛化测量前置条件的关键 |
| `setup/acceptance/evobot_lead_t08_calib_20261112/{t08_timeline.py,candidate_staged_push.py}` | 物理时间线采样、候选推动；staging 前等 action server 30 s 的 race 修复 | Python + **ROS action** `/arm_controller/follow_joint_trajectory` | **低中**：race 修复思路可借鉴；脚本本身是 B 专用 harness，且它正是 round 88–91 被撤回的那一套，不能当基准 |
| `experiments/baselines/capability_ladder.py`（341 行） | 从证据索引**重算**能力阶梯文档，防文档漂移 | 纯 Python + subprocess(pytest) | **中**：可读性高；依赖 `setup/acceptance/evobot_evidence_index.json`（B 中 67 批/60 live/7 superseded/0 verifier_fail，本次核对），A 无此索引 |

**最重要的否定性结论**：A（可运行工作区）中**根本没有 push skill**——全仓搜索 `push.py` 无结果；`src/flexcell/flexcell_skills` 只有 pick/place/carry/move_to_pose/verify 等。因此 T08 这条线**不能在 A 上原样复现**；"研究最新但不可运行"的 B 与"可运行但无 T08"的 A 是两个不同状态，合并前不要承诺 T08 验证。

---

## 5. 前作遇到的真实失败模式（按类别）

| 类别 | 失败模式（附数值） | 证据路径 |
| --- | --- | --- |
| **感知** | 相机证据是唯一推翻"接触面解释"的手段：夹爪跨在盒两侧，盒子在**两指之间下方**；两帧来自**一次**反向运行，不是比例样本 | B/docs/FACT_STATE_20261112.md:1044-1077 |
| **感知** | `contact_height_m` 命令的是 `end_effector_link`（无碰撞几何），手指在 ee frame 后 44.3 mm；实测手指高于盒顶 21.7 mm；204 个归档 approach 中 90% 在顶面之上 | B/docs/FACT_STATE_20261112.md:1102-1127,1178；B/docs/STATUS_AND_EVIDENCE_20261112.md:46-48 |
| **规划** | 归档里规划器**从不犯错**：64 次 0 次可归因规划、41 计划 vs 120 spec 全对、211 次运行 0 真缺陷；唯一可疑的 T05 计划带 `"via":["zone_1"],"stages":2`，读对即消解 | B/docs/FACT_STATE_20261112.md:921-927；B/docs/MISSION_UPDATE_20261112_R22.md:19-34 |
| **规划** | 真正失败是 `agent_plan: null` / `raw_reply: ""`（2625 token 计费、零字符），1/18 次 | B/docs/FACT_STATE_20261112.md:924 |
| **控制** | 44% 单发反向（7/16，cos≈−1，`contact_made=True`）；sweep 0.015–0.025 m 每点都同时出现成功与反向，10 mm 扫描补不上 26.7 mm 补偿 | B/docs/FACT_STATE_20261112.md:1060-1067,1150-1171；B/docs/STATUS_AND_EVIDENCE_20261112.md:48-49 |
| **控制** | 三个 failure mode：drag-back（1500–1900 contacts，盒后退）、no-push（~950 contacts，+2 mm）、no-op（0 contacts，ee z 冻结 0.1872）；后证明是 staging 未到达造成的起始姿态错误 | B/docs/FACT_STATE_20261112.md:1386-1404,1464-1509 |
| **控制** | 抬升门：7/18 因 `max_lift 5.3–7.3 mm > 5 mm` 被拒，实测抬升是盒体倾覆（另分支证伪为 harness 特例） | B/docs/FACT_STATE_20261112.md:1564-1594,1701-1737 |
| **执行** | 释放谓词只看夹爪开口，而释放由 carry pin 完成；T04 从 release 到 final 的 XY 浮点值**逐位相同**， Lateral=0.000e+0 m，目标早 1.10 s 已满足 ⇒ 假失败 | B/docs/FACT_STATE_20261112.md:295-323 |
| **执行** | staging move 只规划并转发给 action server；harness 在 server 启动前发 goal，`error_code 31` / `execution_send_status: unavailable`；修复前 0/N 到达，修复后 18/18 | B/docs/FACT_STATE_20261112.md:1464-1489 |
| **执行/运行时** | A-v0 136 孤儿 `parameter_bridge`/`robot_state_publisher`，load_after 2.48→19.89，通过率按执行四分位 100/94/50/0% | B/docs/PROJECT_STATUS.md:57-70 |
| **执行/运行时** | 同输入位移 135–155 mm 方差；固定步进对照方差更大（154.9 mm）⇒ "墙钟调度是唯一原因"被推翻 | B/docs/CAPABILITY_REPORT_20261112.md:91-127 |
| **通信/基础设施** | ROS_DOMAIN_ID 233+ 节点创建失败，241–246 被误诊为"模拟器死"；183 一直有效 | B/docs/HANDOFF_20261112_R31.md:44-50；B/docs/FACT_STATE_20261112.md:1083 |
| **验证** | 验收器对**诚实但损坏的记录器** fail-closed，对**伪造产出方**不是：`rest_height_m` 自报可造出 carry-as-push 的 `passed=true`；bundle 可跨 5 次重放；`bundle_sha256` 只查 isinstance | B/docs/FACT_STATE_20261112.md:219-255；B/docs/CAPABILITY_REPORT_20261112_R2.md:86-103 |
| **验证** | 单步接触（一个 5 ms 物理步）被写成 `[t,t]`，schema 拒绝，9 门全红——干净运行被记成机器人失败 | B/docs/FACT_STATE_20261112.md:105-111；B/docs/CAPABILITY_REPORT_20261112_R2.md:105-111 |
| **验证** | 夹爪门把正确的推动判成抓取：推动 0.0040–0.0136 vs 限 0.0020，**全部 18 次被拒**；两次方向正确的推动（144.0/121.7 mm、垂直 0、0 attachment）只因此门被拒 | B/docs/FACT_STATE_20261112.md:1575-1594；B/docs/MISSION_UPDATE_20261112_R22.md:62 |
| **验证/工具** | `verify.py` 对原始字节做 sha256，CRLF/LF 差异导致失败；W5 动作计数被重复累加 2–5×；`judge.evaluate()` 每迭代触发；`run_execution` 覆盖 `verdict.json` 只剩两字段 | B/docs/FACT_STATE_20261112.md:1040（压缩行，含六条审计确认项） |
| **经验/溯源** | 4 条经验记录中 3 条引用的证据在被引用目录下不存在（README 叙述冒充机器可读证据）；修好后 0 接受/4 拒绝；再修数值校验后才 2 条真记录，但 provenance 证明"错误发生过"不证明"lesson 正确" | B/docs/FACT_STATE_20261112.md:688-728；B/setup/acceptance/evobot_lead_paired_audit_20261112/README.md 外的 `evobot_lead_numeric_provenance_20261112/` |

---

## 6. 测量过但没有定论的数字（含样本量与区间是否重叠）

| 数字 | n | 区间 / 检验 | 是否定论 | 出处 |
| --- | --- | --- | --- | --- |
| B 首试 30/32=93.8% vs R 最终 32/32=100% | 32 | Wilson95 [79.9,98.3] vs [89.3,100] — **完全重叠** | **无定论**：阶梯却据此写 L3"已验证（有界）"，属统计口径不一致 | B/docs/CAPABILITY_LADDER.md:30-36,78 |
| T08 2/5 vs 4/5 | 5+5 | Fisher 双侧 p=0.5238；Wilson95 [0.118,0.769] vs [0.376,0.964] — **大幅重叠** | **无定论**；只有分布下界 2.6→74.0 mm 成立 | B/docs/FACT_STATE_20261112.md:71,264-270；B/setup/acceptance/evobot_lead_statistical_audit_20261112/README.md:18-54 |
| 同一实验配对 3/5→4/5 | 5（1 对不一致） | McNemar exact p=1.0 | **无定论**：一次试次变化 | B/setup/acceptance/evobot_lead_paired_audit_20261112/README.md:33-43 |
| 单次推动成功率（各配置） | 10–12/配置 | 0/10 @ request 0.10；3/4 @ 0.040；4/6 vs 4/6（lift 对照） | **无定论**：同一配置同时出现成功与三种失败；round-68 修复被重复实验推翻 | B/docs/FACT_STATE_20261112.md:1181,1397-1413 |
| 反向推动 7/16=44% | 16 单发 | 未给 Wilson 区间（约 [22,66]）；相机只有 2 帧、来自 1 次反向运行 | **机制有证据、比例无定论** | B/docs/FACT_STATE_20261112.md:1053-1077 |
| 位置重复度 sd 3.44 mm / 全距 20.37 mm | 197 次成功 move | 对 2.5 mm 行为悬崖；`position_error_m` 均值 6.53/p95 9.16/max 19.43（n=3426） | 数字真实，但"能力上限"解释**已撤回** | B/docs/FACT_STATE_20261112.md:736-744,790-796 |
| 有界单次重试 18/24=75% | 24 个首试失败剧集 | 未给置信区间；零新增 Gazebo 运行 | **未定论为可推广率**；这些 held-out 实例曾用于开发 | B/docs/FACT_STATE_20261112.md:748-758 |
| 夹爪门假拒绝率 2/9（22%）→ 4/10（40%） | 9 → 10 terminal-passing | 间隔 (1.287,3.057) mm 无任何测量 ⇒ 任何新阈值都是事后选择 | **限值无法从数据定出**；标定 G1=11.71 mm、G3=12.13 mm、最大推动 4.824 mm 只证明"存在可分性" | B/docs/FACT_STATE_20261112.md:190-210,403-407 |
| T08 held-out 干净通过 | 6 次运行 / 3 实例 / 2 臂 | 最终 2 次有效；两臂都跑三个种子，事后选臂；同实例两分钟 121.7 vs 147.1 mm | **不得当泛化率** | B/docs/FACT_STATE_20261112.md:836-913 |
| False Success 0/48 vs False Failure 5/48 | 48 | 无区间；同一文档承认"区间上界不为 0，无声明时不可测量" | **样本内成立、上界未定** | B/docs/CAPABILITY_LADDER.md:21-28 |
| 两次运行都失败的实例 | 32 个实例各 2 次 | 0 个双失败、8 个翻转（25%） | **失败是 run 属性而非 instance 属性**：单次 A/B 无法分离效应与噪声 | B/docs/CAPABILITY_LADDER.md:45-55 |
| Development Skill 采用率 0 | 295 分支/819 commits/2104 .py | 无对照实验；检测 50%→10% 需 n=14/臂，历史仅 9 个该类剧集 | **不可判定效果**，只判定"从未被使用" | B/docs/FACT_STATE_20261112.md:995-1007 |
| held-out n6 = 5/6 = 83%，False Success 0 | 6 | 未给区间；污染担忧已撤销（36 个 spec 均正确实例化） | 可作为有限证据引用；不得跨族推广 | B/docs/CAPABILITY_REPORT_20261112.md:121-127；B/docs/FACT_STATE_20261112.md:394 |

---

## 7. 对本轮的 5 条硬建议

1. **别再调 `contact_height_m`、staging x/y、`distance_m`、retreat lift 这些"外部旋钮"。** 前作已用算术（需 −26.7 mm 补偿而可行范围只有 10 mm）、26 次运行和 12 次重复分别排除；retreat lift 消除一类失败却打开两类，成功率 4/6 vs 4/6 不变；四次杠杆扫描还建立在 staging 从未到达的错误基线上（B/docs/FACT_STATE_20261112.md:1150-1171,1423-1431,1503-1509）。
2. **别再用单臂 n=5 数字宣布"策略有效/无效"。** 32 个实例中 8 个（25%）两次运行翻转、0 个双失败（B/docs/CAPABILITY_LADDER.md:45-55）；2/5 vs 4/5 的 Fisher p=0.5238、配对 McNemar p=1.0。要先固定实现、固定 harness、预注册 primary arm 和分母，再做配对设计；任何"改善"必须附区间与检验。
3. **不要相信任何 `passed=true/` `false_failure`/`status=SUCCESS` 摘要位。** 必须回到证据文件：`evidence_status=COMPLETE`、9 门逐项、`rest_height_m` 是否由 spec 绑定、bundle 是否绑定 run_id。前作把 `COMPLETE_EVIDENCE_CONTRADICTS_PUSH` 计成通过、把 9 个 verdict 的 true 当成 9 个独立通过、把自报 `passed:true` 当成有效样本，各被纠正一次（B:843-854,801,1552-1560）。**验证器对伪造产出方不 fail-closed**（B:219-255），所以"评测器说了算"也要附"评测器输入来自哪里"。
4. **必然重现的坑（按优先级设预检）**：① Gazebo action server 启动竞态 → 等待 `/arm_controller/follow_joint_trajectory` 再发 staging（B:1464-1489）；② ROS_DOMAIN_ID 必须 ≤232（B/docs/HANDOFF_20261112_R31.md:44-50）；③ 进程泄漏与单仿真 `flock` 锁（B:354-360；A 的 BASELINE_AUDIT.md:0-12 记录开箱 "gz world not ready"）；④ 接触传感器缺失会让 `component_present=False`，不能靠 `contacts_entity_names=true` 绕过（B:1336-1340）；⑤ 单步接触被写成零长区间会静默摧毁整个证据包（B:105-111）；⑥ 脚本 `SyntaxError` 仍返回 shell 0、"空输出看起来像通过"（B/docs/runtime/planner/verify_baseline_b.py 头注释）。
5. **别把 A 的"可运行"当成 B 的"研究进度已落地"，也别把 B 的文档当代码事实。** A 无 `benchmark/`、`runtime/`、`evolution/`、T08 spec，也**没有 push skill**（本次确认）；B 的 `contracts/push.py` 实际在 `src/flexcell/flexcell_skills/flexcell_skills/contracts/push.py`，且 HEAD 上 `register_reachable_finger` 不存在、9/9 证据目录不存在（见 §8）。按顺序先做"读得到证据的闭环"，再谈 T08 成功率；把"0 of 64 规划失败"当作 L7 的根因约束，而不是继续造 planning 类 lesson（B:921-928 与 negative control）。

---

## 8. 未核实清单（含最严重的三处前后矛盾）

### 8.1 未核实

- **B 的 HEAD  retract 所引用的 9/9 独立验证**：证据目录 `setup/acceptance/physical_repetition_20261113/`、`offline_verification.json` 在 `develop/physical-capabilities-20261113` 上（commits `9550aaac`,`c0ed8b27`,`81eed33c`，CI 43421358107/43455056965/43461083976），**不在 wt-comp 工作树**，本次只读审计未跨分支核验其 9 门内容（B/docs/FACT_STATE_20261112.md:1701-1744）。
- **是否真的"push.py 已修复"**：commit `3c6292f8` 只改 `flexcell_capabilities/contact_geometry.py`、`contact_executor.py` 和测试，**未改** `contracts/push.py`；`flexcell_capabilities` 目录和 `contact_executor.py` 都不在 wt-comp。该分支不是 HEAD 祖先（`merge-base --is-ancestor` exit=1）。
- **evaluator 那次 01:04:34 修改（`4fd36cd6`）是否有人类批准**：B/docs/FACT_STATE_20261112.md:1037-1038 明言"找不到任何记录"。
- **`capability_baseline.json` 是否 re-pin**：文本仍列 9 个不能描述当前 evaluate.py 的哈希；live `441903f1…` vs pinned `ed4a6332…`（B:1030）。
- **`evobot_heldout_n6_20261111` 早期具体 verdict**：污染担忧已撤销（B:394），但本次未逐条重评。
- **验收器 3 个薄弱门是否已修**：`rest_height_m`/`pusher_links` 自报、`bundle_sha256` 无门校验（B:219-255）；`verify.py v1.1.0`+`evaluate.py v0.6.0` 仍"补丁准备中"（B/CAPABILITY_REPORT_20261112_R2.md:199）。
- **测试数字**：`benchmark/evidence/ 75 passed`、`test_evaluator_integration.py 10 passed`、`capability_ladder 352`、实例位姿 7/11 测试——本次**未运行**任何测试，仅转录文档；`INTEGRATION_PROCEDURE.md` 的 73/8 已判陈旧（B:49-50）。
- **17/18 / 11/15 的实际数据**：空提交，无法核验（B/docs/STATUS_AND_EVIDENCE_20261112.md:70-78）。
- **MISSION §8–§14 与作者原始仓库文件是否逐字一致**：权威副本自带"不保证逐字匹配"声明（B/docs/EVOBOT_NORTH_STAR_MISSION_S8_S14_AUTHORITATIVE.md:5-6）；D 的定义仍 `UNDEFINED`（MISSION_TEXT_STATUS:19-33）。
- **A 侧真实可达性**：A 的 `flexcell start` 首次失败、修 DDS 后 19/19 健康检查通过（A/docs/evolution/BASELINE_AUDIT.md:9-12）；本次未重启、未验证该修复是否仍有效。

### 8.2 我发现的最严重的三处前后矛盾

1. **"Mission §8–§14 缺失 / BLOCKED_MISSION_TEXT_MISSING"与仓库实际内容矛盾。** B/docs/EVOBOT_NORTH_STAR_MISSION.md:398 与文件头 :8-15 仍写截断，B/docs/FACT_STATE_20261112.md:10、B/docs/STATUS_AND_EVIDENCE_20261112.md:23、B/docs/EVOBOT_MASTER_GOAL_20261112.md:56-60 据此阻塞；但同一文件 :402-695 已有完整 §8–§14，由 commit `a1d70946`（11:29）恢复，而 STATUS 页最后修改于 17:42（`fcd50478`）。**后果**：本轮不必再等人类补mission 正文；仍未知的是逐字一致性，以及 D 的定义。
2. **最新撤回条目引用了本分支根本不存在的"修复与证据"。** B/docs/FACT_STATE_20261112.md:1701-1766 以 `register_reachable_finger`/`3c6292f8` 和 9/9 记录为由撤回 rounds 88–91；实际 `3c6292f8` 不在 HEAD 祖先、不碰 `contracts/push.py`，改的是本工作树没有的 `flexcell_capabilities/`，证据目录 `physical_repetition_20261113` 也不在本工作树。**后果**：当前分支的"最新事实"是一个无法在本分支复核的断言；T08 是否已解，取决于另一分支。
3. **同一份 CAPABILITY_REPORT_20261112_R2 自相矛盾，且与 FACT_STATE 的定稿矛盾。** R2:47 与 :238 写"项目史上第一个 `passed=true`（S/t3）/dev 9 试次 1 次 passed"，:229 的"不得宣称"清单却写"任何 T08 `passed=true`（本轮一个都没有）"；R2:144-147 写"本 benchmark 中任何任务都从未按声明初始位姿实例化"，FACT_STATE:75/393/419 已把该说法撤回为过宽；R2:80-84 的 R/t1 "UNRESOLVED"也被 FACT_STATE:408 改写为"FALSE REJECTION"。**后果**：R2 不能单独作为引用源，必须先过 FACT_STATE 的最后一条相关 addendum。
