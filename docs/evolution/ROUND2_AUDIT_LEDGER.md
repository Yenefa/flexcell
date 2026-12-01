# ROUND2 AUDIT LEDGER — EvoBot / FlexCell 第二轮独立审计台账

> 审计员：evidence-auditor（独立于开发 Agent）· 审计时点：2026-12-01T23:30（Asia/Shanghai）
> 权限与纪律：**全程只读**代码与证据；只写 `docs/evolution/ROUND2_FROZEN_PROTOCOL.md` 与
> `docs/evolution/ROUND2_AUDIT_LEDGER.md` 两个文件；未 git 操作；未启停仿真栈；未跑仿真；
> 未重跑 pytest；未联系其他 teammate。
> 配套判据：`ROUND2_FROZEN_PROTOCOL.md`（下称"冻结协议"）。

## 0. 台账规则（判定口径）

| 判定 | 含义 | 允许的证据 |
| --- | --- | --- |
| **PASS** | 有落盘证据支持，且证据路径+行号可复核 | 必须是文件:行号、episode 字段或原始输出 |
| **FAIL** | 有落盘证据**反驳**该主张（不是"没找到证据"） | 同上 |
| **UNVERIFIED** | 既不能证实也不能证伪（范围不足、证据未落盘、或我未复跑） | 必须写清"缺哪一种证据" |

三条硬规矩：
1. 数值一律给文件:行号；无法给行号的给证据 ID（如 `61_F_run_3.out`）。
2. 自报字段（`self_reported_success`、技能 `status`、`object_a_at_zone`）**永远不能单独构成 PASS**。
3. 「未找到」≠ PASS：没落盘的证据只能记 UNVERIFIED，不能推定通过。

---

## 1. 十项审计结论（一览）

| # | 审计项 | 结论 | 一句话依据 |
| --- | --- | --- | --- |
| 1 | 初始状态泄漏 | **FAIL** | T1-C 起始位姿距 zone_1 中心 11.4517 mm（`episode_T1-C.json:31-35`），目录里没有 `preflight.json`/`task_definition.json`；第二轮驱动已加 reset+preflight，但 `--no-reset` 仍能通过门槛 |
| 2 | 任务判据已满足 | **FAIL** | 同一事件：起点 11.4517 mm < 容差 60 mm（`layout.json:285-286`），判据 t=0 已成立；且任务集里 `box_a→zone_2` d0=58.310 mm 同样已满足 |
| 3 | 自报 vs 独立结果不一致 | **UNVERIFIED** | `referee.jsonl` 只覆盖 1 次 demo/1 个物体：zone_error 0.0025 vs 0.0025 一致（真 PASS）；box_rise 0.0957 vs 0.0792 是**单侧 overclaim 闸门**（`92_referee.py:186-200`），不是等值核对；4/5 电池**从未**被独立复核 |
| 4 | 模板冒充 LLM | **PASS** | `author_mode="template"`、`llm_calls=0`、`tokens=0`（`episode_T1-C.json:3,660,817`）；`author.py:9-12` 明写 template 不假装调用模型 |
| 5 | 普通重试冒充自演化 | **PASS** | T1-C 的 source 是 `while tries<3` 重试（`episode:667`），episode 无 diagnosis/retain/evolution 任何字段；`EXPERIMENT_RESULTS.md:98` 自认"未注入故障，诊断-恢复闭环未被验证" |
| 6 | Mock 冒充 Gazebo | **PASS** | live 证据每次都带 `source=SIMULATION_GROUND_TRUTH`（`episode:118,280,473`）；dry-run 产物标 `SYNTHETIC_DRY_RUN_NO_EVIDENCE`（`runner.py:589,821,842`）；`FINAL_REPORT.md:45` 明确 dry-run 不可引用。风险点见 §4.6 |
| 7 | 不同任务直接比时间 | **PASS** | 三份报告未出现跨任务墙钟比较；14.048 s 与 27.9–29.2 s 分处不同任务且各自注明任务范围。风险：两者常被并置，需加固说明（§4.7） |
| 8 | 历史证据跨分支误用 | **UNVERIFIED** | `BASELINE_AUDIT.md:165-170` 的 F3–F6 引 `docs/HARDENING_20261002.md` 等历史文档，均标注"历史"，未冒充本轮实测 → 标注合规；但 `FINAL_REPORT.md:7` 拿历史 E-021 `19/20` 说"同量级"，属于 `BENCHMARK_PROTOCOL.md:158-159` 明令不得合并的跨 fingerprint 比较 |
| 9 | 失败样本被删除 | **部分 FAIL** | 原始证据未删：run 3 失败完整保留（`61_F_run_3.out` 全字段 + `61_F_repeat_summary.out` 的 `run 3 \| OUTCOME_FAILED`），`exhaust`/`invalid` 失败也在 → PASS；但**汇总口径**「落点误差池化」把 12 个值写成 7 个、列 10 个、丢掉最小的两个、中位数 8.25 无法复算 → FAIL（§4.9） |
| 10 | 生成程序绕过能力边界 | **PASS**（能力边界）／**UNVERIFIED**（对抗性） | T1-C 程序只用 `ctx.*`（`episode:667`）；AST 白名单在 `sandbox.py:37-80`，单测 `test_sandbox_ast.py`(8)/`test_runtime_isolation.py`(5) 存在；但本轮**未做**逃逸测试，文档亦自认非对抗沙箱（`SAFETY_AUDIT.md:15-16`） |

---

## 2. 逐项详述

### 2.1 初始状态泄漏 — FAIL

**主张**：第一轮唯一 live 运行是在"世界已重置到 canonical 初始位姿"的前提下跑的。

**证据（反驳）**

| 观察 | 值 | 位置 |
| --- | --- | --- |
| 第一个能力调用（seq=1 observe）返回的 box_a 位姿 | `(0.11986570678806939, -0.13854911148624766, 0.017499363589852567)` | `episode_T1-C.json:31-35` |
| 与 canonical 初始位姿 (0.220, 0.000, 0.0175) 的偏差 | **0.17094 m** | 计算：`hypot(0.100134, 0.138549)` |
| 与 zone_1 中心 (0.120, −0.150) 的距离 | **0.0114517 m** | 计算 |
| `/home/ros/evo_out/T1/` 目录内容 | 只有 `episode_T1-C.json`、`summary.json` | 目录列举 |
| reset 段 / preflight 段 | **不存在** | 同上（现行驱动会写 `preflight.json`，`live_program_run.py:239`） |
| `summary.json` 字段 | 无 `preflight`/`initial_horizontal_distance_m` | 现行驱动 `:303-316` 才有这两个字段 → 说明该 episode 由**旧版驱动**产出 |

**结论**：该运行开始前世界不是 canonical 状态；物体停在前一次运行留下的 zone_1 附近
（很可能就是 17:07:05 结束的验收电池最后一次放置的残留；T1-C 的 `started_wall=1796117755.05` 换算成同一时基是 17:35:55，比电池结束晚约 29 min，
`started_wall=1796117755.05` vs 电池 `finished 2026-12-01T17:07:05`）。**无 reset 证据 = 初始状态泄漏成立。**

**第二轮现状（部分修复 + 残留缺口）**

- 已修：`live_program_run.py:74-112` 每次运行前调 `setup/flexcell_admin.py reset` 并核对
  `canonical <obj>` 串（门限 0.010 m，`:32`）；`:115-151` preflight 增加
  `object_at_frozen_initial_pose` 与 `target_not_already_satisfied` 两条硬检查。
  用这两条回放 T1-C 数据会**都判失败**（§冻结协议 5.5），说明门槛有效。
- **残留缺口 G1（必须修）**：`live_program_run.py:237` 在 `--no-reset` 时把 reset_report 写成
  `{"ok": True, "skipped": True}`，而 `:139` 的 `reset_verified` 只读 `ok`
  → **跳过 reset 依然能过 preflight**。冻结协议据此把 `reset.skipped == false` 写成硬判据。

### 2.2 任务判据已满足 — FAIL

**证据**

| 量 | 值 | 来源 |
| --- | --- | --- |
| 容差 `object_at_zone.tolerance_m` | `0.06` | `layout.json:285-286` |
| T1-C 起始水平距离 | `0.0114517` | 计算，见 §2.1 |
| 是否 < 容差 | **是**（0.19× 容差） | — |
| 三个被记录位姿的距离 | 11.4517 / 15.8198 / 6.2458 mm | `episode:31-35 / 150-152 / 312-314` |
| 全程最大值 | 15.82 mm（远小于 60 mm） | — |

**结论**：不是"搬运成功"，是"在容差盘内微调后被判成功"。同一缺陷也存在于**任务集定义**层面：
`box_a → zone_2` 的 d0 = 58.310 mm < 60 mm，若把它当任务，任何"成功"都是零位移也能拿到。

**影响**：所有基于 T1-C 的能力主张（"新架构能完成一次搬运"）无效；
第二轮必须用冻结协议 §5.3 的 `target_not_already_satisfied` + `object_outside_zone_body`
+ `non_trivial_margin` 三条同时把关。

### 2.3 自报 vs 独立结果不一致 — UNVERIFIED（范围不足，且有一处口径被写错）

**已核实的部分（PASS 子项）**

- `setup/92_referee.py` 存在且真做重算：它从原始 gz 姿态流重算 zone 误差
  （`92_referee.py:150-156,201-209`）。
- `~/.ros/flexcell/referee.jsonl` 只有 1 条记录：
  `samples=152`, `referee_zone_error_m=0.0024740112378292996`,
  `checks[zone_error] = {referee 0.0025, server 0.0025, delta 0, consistent true}`,
  `verdict=CONSISTENT`, `failures=[]` → **zone_error 这一项确实是真一致**。

**必须收窄的部分（UNVERIFIED）**

1. **`box_rise` 不是等值核对，是单侧 overclaim 闸门**：`92_referee.py:186-199`
   只在 `server_rise − referee_rise > tol` 时失败，delta 被 `max(0.0, over)` 截断为 0。
   记录里 `referee 0.0957 / server 0.0792 / delta 0 / consistent true` 正是"服务器没有多报"，
   **不是"两者一致"**。`EXPERIMENT_RESULTS.md:26` 写"CONSISTENT（差异有 rise_catchup_delta_m
   解释）"尚可接受，但必须补一句"该检查是单侧、delta 被截断"，否则读者会以为 0.0957≈0.0792。
2. **覆盖范围只有 1 次 demo、1 个物体**（`object=target_box_a`, `zone=[0.12,-0.15,0.0175]`,
   `tol_m=0.02`）。第一轮 4/5 电池、recovery、repeat×5 的落点数字**从未**被独立复核
   → `BASELINE_AUDIT.md:214-215` 自己也承认"没证明任务完成，只证明执行器自报"。
3. **T1-C 的 `independent_success=true` 不可由当前代码复算**：现行
   `live_program_run.py:282-288` 要求 `"object_at_zone" in verified_postconditions`，
   但该 episode 的 `verified_postconditions == []`（`episode:819`）→ 按现行代码应为 `false`。
   说明它是旧版驱动的字段语义。**这条不能当"独立验证通过"引用**（只能当"管道贯通"）。

### 2.4 模板冒充 LLM — PASS

- `episode_T1-C.json:3` `author_mode="template"`；`:660` `llm_calls=0`；`:817` `tokens=0`；
  `:667` source 首行 `# author=template kind=single_pick_place`。
- `FINAL_REPORT.md:27`"4 类任务模板，模板体含真控制流"与证据一致，**没有**声称 LLM 生成。
- `author.py:9-12` 明确："LLM mode is opt-in … it never pretends a model was called"；
  `author.py:491-496` 的 fallback 会标 `template_fallback` 而不是 `template`。

**第二轮阻断（属"缺证据"，不是"冒充"）**：`live_program_run.py:179` 导入
`flexcell_agent.llm_author.LLMProgramAuthor`，该模块**不存在**（全仓 grep 仅此一处引用）；
并且 `author.py:38-62` 的 `ProgramSource` 不携带 `llm_calls/tokens/prompt_sha256`。
→ 按现有代码，第二轮无法产出冻结协议 §7.3 要求的 7 个字段，LLM 主张不成立。

### 2.5 普通重试冒充自演化 — PASS

- T1-C 的程序体是 `while tries < 3 and not ok: … pick … place … verify_at`
  （`episode:667`），这是**预定义重试**，不是诊断-修复。
- episode 顶层没有任何演化字段（无 `diagnosis`、`retained_skill`、`rounds`、`proposal`）；
  现行 `Episode` dataclass 也没有这些字段（`flexcell_evolution/episode.py:60-84`）→
  说明 live 路径**从未**接演化回路。
- 文档口径正确：`EXPERIMENT_RESULTS.md:98`"未注入故障，因此真机上的诊断到恢复闭环未被验证；
  重试/诊断分支只在 FakeBackend 单测中覆盖"；`FINAL_REPORT.md:10-11,38` 同样写"❌ 未达成"。
- `FINAL_REPORT.md:28` 的"18/18 单测"是单测数，静态核对
  `flexcell_evolution/test/test_evolution.py` 确有 18 个 `def test_`（我未复跑，见 §6）。

### 2.6 Mock 冒充 Gazebo — PASS（附风险）

**支持 PASS 的证据**

- 每个 live 能力的 `data.source` 都是 `SIMULATION_GROUND_TRUTH`
  （`episode:118, 280, 473, 636, 811`）。
- 每个 motion 调用带真实 `object_pose_before/after` 与物理量（`rise 0.069 m` 等）。
- dry-run 资格标记：「`SYNTHETIC_DRY_RUN_NO_EVIDENCE`」（`runner.py:589,821,842-843`）；
  非 dry-run 也标 `REAL_WINDOW_UNQUALIFIED`（`:747`）→ 不给假"已验证"标签。
- `FINAL_REPORT.md:45`"dry-run 数字是 FakeBroker 自造的，属循环论证，不可引用"。
- `EXPERIMENT_RESULTS.md:111`"本轮没有任何 Mock VLA 推理被当成真实 VLA 实验"。

**已记录的风险（不改判定，但必须写进台账）**

1. `runner.py` 的基准评测器 `evaluate()` 判据来自 `FakeBroker.world` 的字典
   （`runner.py:441-449, 447, 490-491`），坐标是硬编码的假 zone
   （`:441-442, 624-627, 657-658`）。**任何"窗口成功率"若来自这条路径，就是 FakeBroker 的
   自证，不是 Gazebo 物理。** 目前它只会产出带 `SYNTHETIC_DRY_RUN_NO_EVIDENCE` 的记录，
   尚未被当成真实结果引用 → PASS 保持。
2. 真实 Arm A 的 success 来自**客户端自报 JSON**（`runner.py:730-743`，
   `verification.source="self"`, `:752`）→ 真实窗口的 A 组数字是自报，不是 ground truth。
   若第二轮把它写成"ground-truth 判定"，即为 §2.3 的问题复发。

### 2.7 不同任务直接比时间 — PASS（未发现违规，但需加固）

- `BASELINE_AUDIT.md:17`"单任务墙钟 27.9–29.2 s（双物体全链 OBSERVE→PICK→PLACE→VERIFY ×2）"
  与 `EXPERIMENT_RESULTS.md:80`"墙钟 14.048 s"（单物体、2 次 motion）各自限定任务，
  三份报告里**没有**任何一句把它们互相比较。
- 加固建议（已入冻结协议 §6.5）：报告里出现跨任务时长时必须同句标注
  "动作数不同（2 vs 6），不可比"；dry-run 的 `wall_s` 是合成值
  （`runner.py:610-611`, `wall_s_source="fake_simulated"`），永不得当延迟数据。

### 2.8 历史证据跨分支误用 — UNVERIFIED

**标注合规的部分（不构成 FAIL）**

- `BASELINE_AUDIT.md:5-6,28-29` 明确"历史文档的说法一律标注出处并单独区分"；
  `:165-170` 的 F3–F6 逐条标"历史"，来源是 `docs/HARDENING_20261002.md`、
  `docs/ONBOARDING.md §9/§10`、`docs/LOCAL_GAZEBO_RUN_20261031.md`。
- `PRIOR_ART_AUDIT.md:3-8` 通篇是另一个 checkout（wt-comp / 8fbc715e）的只读审计，
  并对自己做了"只读、未跨分支核验"的边界声明 → 未冒充本仓事实。

**越界的部分（UNVERIFIED 的原因）**

- `FINAL_REPORT.md:7`"重复窗口 4/5（与历史 E-021 FSM 19/20 同量级）" → 拿历史数字做
  **量级对比结论**；`BENCHMARK_PROTOCOL.md:158-159` 明令"历史基线不可直接合并：已有数字来自
  不同机器、GPU/llvmpipe、不同 carry 后端与 runtime fingerprint"。应改为"4/5；历史 E-021
  19/20 来自不同 fingerprint，仅供参考，不可合并/不可比"。
- F6"`flexcell reset` 历史上常 RC=139 段错误但 JSON 报 ok"是**历史**说法，本轮未复测；
  而它恰好是第二轮 reset 门槛的依据之一 → 记 UNVERIFIED，建议第二轮把 reset 的
  `returncode==0` 与 `ok==true` **分开**判定（冻结协议 §5.2 已要求 `returncode==0`）。

### 2.9 失败样本被删除 — 原始证据 PASS / 汇总口径 FAIL

**原始证据：未被删除（PASS）**

| 用例 | 证据 | 状态 |
| --- | --- | --- |
| repeat run 3 失败 | `61_F_run_3.out`（完整 RESULT：`OUTCOME_FAILED`, `ERR_RECOVERY_EXHAUSTED`, `fsm_trace` 6 行, `zone_a_error_m=0.0034879315684661193`, `zone_b_error_m=NaN`） | 保留 ✅ |
| repeat 汇总仍列失败行 | `61_F_repeat_summary.out`：`run 3 \| OUTCOME_FAILED duration=29.194s zone_a_err=0.0034879315684661193m zone_b_err=m`, 末行 `success count: 4` | 保留 ✅ |
| exhaust 失败 | `61_C_exhausted.out`（`RC=1`, `ERR_RECOVERY_EXHAUSTED`） | 保留 ✅ |
| invalid 失败 | `61_D_invalid.out`（`ERR_SKILL_FAILED / cause=ERR_MOTION_FAILED`, `RC=1`） | 保留 ✅ |
| reset 证据 | `61_E0/E1/E2/E3_reset_*.out` 四份全在 | 保留 ✅ |

**汇总口径：FAIL**（`BASELINE_AUDIT.md:16` 与 `:210`）

原始 12 次成功放置（6 个成功 run × 2 物体，逐个来自 session 原始输出）：

    4.808  6.653  (happy)      8.171  3.509  (recovery)
    4.914 13.570  (run1)       3.396  5.805  (run2)
   10.946  1.054  (run4)       8.327  8.539  (run5)
    n=12  min 1.054  median 6.229  mean 6.641  sd 3.489  max 13.570  (mm)

台账写的是（`BASELINE_AUDIT.md:210`）：

    3.40 / 4.81 / 4.91 / 5.81 / 6.65 / 8.17 / 8.33 / 8.54 / 10.95 / 13.57 mm → 中位数 8.25 mm

三处不一致，逐条给数：
1. **计数错**：文本说"7 次成功放置"，实际列了 **10** 个值，raw 证据是 **12** 个值。
2. **选择性遗漏**：被漏掉的是 raw 里最小的两个 —— 3.509（recovery zone_b）与 1.054（run4 zone_b）。
   同一批成功 run 的其它值都被收进来了，唯独最小两个没有 → 属于"对汇总有利方向的数据丢弃"。
3. **中位数无法复算**：按它自己列的 10 个值排序为
   3.40,4.81,4.91,5.81,6.65,8.17,8.33,8.54,10.95,13.57 → 中位 = (6.65+8.17)/2 = **7.41**；
   按 raw 全部 12 个值 → **6.23**。**8.25 既不是 7.41 也不是 6.23**（8.25 = (8.17+8.33)/2，
   属于把 6.65 也排除后的算法，与所列数字自相矛盾）。
   `BASELINE_AUDIT.md:16` 与 `FINAL_REPORT.md:34` 继承了同一个错误（"3.4–13.6 mm / 中位数约
   8.2 mm"），实际应为 **1.05–13.57 mm / 中位 6.23 mm / 均值 6.64 / sd 3.49**。

影响：这条不影响"4/5=80%"（该数字与 raw 一致），但影响所有引用"落点精度"的句子。

### 2.10 生成程序绕过能力边界 — PASS（代码级）／UNVERIFIED（对抗性）

**PASS 的依据（静态）**

- T1-C 程序只用 `ctx.log / ctx.state / ctx.observe / ctx.call`（`episode:667`），
  没有 `import`、`open`、文件或网络调用。
- 边界是 AST 白名单而非字符串黑名单：`sandbox.py:37-43` 禁用名字表（`__import__`、`eval`、`exec`、`open`、`getattr`、`globals` …）、`:46-51` 允许的内建调用、`:61-72` 允许的属性、
  `:79-…` 允许的节点类型；`:13-16` 说明"新语法默认被拒"。
- 单测存在：`flexcell_agent/test/test_sandbox_ast.py`(8 个 test)、
  `test_runtime_isolation.py`(5 个)、`test_runtime_limits.py`(6 个)（静态计数，未复跑）。
- 四态与 I4 的接线：`independent_success` 只由 safety 的 `verified` 推导
  （`live_program_run.py:282-288`），程序自报 `outcome=COMPLETED` 不能改它。

**UNVERIFIED 的部分**

- 本轮**没有**任何逃逸/对抗测试证据；`SAFETY_AUDIT.md:15-16, 41-42` 与
  `EXPERIMENT_RESULTS.md:101-102` 都已声明"这是能力边界，不是对抗性安全边界"，
  这个自述是诚实的，但也意味着"绕过能力边界"这件事**未被证伪**。
- 我只能判"已验证的边界按文档所述生效"，不能判"不可绕过"。

---

## 3. 三份报告的状态不一致（逐条给行号 + 应改口径）

> 现象：`EXPERIMENT_RESULTS.md` 的 E-C.2 是事后补记的（`:63` 自注"runtime-engineer 补记"），
> 但 `FINAL_REPORT.md` 与 `SAFETY_AUDIT.md` 没有同步更新；同时 E-C.2 自身也没修正 E-C.1。
> 结果：同一批文件里存在互相排斥的状态描述。

| # | 文件:行 | 现文本（摘要） | 应改口径 |
| --- | --- | --- | --- |
| R1 | `FINAL_REPORT.md:8` | "生成 + 沙箱执行 + 能力路由已实现并有单测；真仿真端到端**未打通**" | 改为"已打通 1 次（E-C.2），但该次按冻结协议判 **INVALID_INFRA**（起点 11.4517 mm 已在 60 mm 容差内）→ 只证明管道贯通，不证明搬运能力" |
| R2 | `FINAL_REPORT.md:17` | "缺口是一个明确的、已定位的、单点的接口 bug（`RosBackend.snapshot()` 返回 None）" | 该 bug 已在 E-C.2 修复（`EXPERIMENT_RESULTS.md:87-93` 四项：改用 `rclpy.action.ActionClient`、snapshot 主动 `/observe`、`pose_age_s` 时钟口径、动后 ground-truth 复采）→ 改为"已修复；剩余缺口是初始状态门 + reset 接线" |
| R3 | `FINAL_REPORT.md:18` | "**为什么不是 GO**：没有一次真实仿真跑通新架构" | 改为"没有一次**有效**真实仿真跑通新架构（唯一一次被判 INVALID_INFRA）" |
| R4 | `SAFETY_AUDIT.md:26-27` | "2026-12-01 的集成运行就是这个状态——**一次真实运动都没有发生**，这正是预期行为" | 与 `EXPERIMENT_RESULTS.md:78`"motion calls **2**（pick、place）"直接冲突 → 改为"该 fail-closed 发生在修复前；修复后同栈完成 1 次运行含 2 次 motion（E-C.2）。fail-closed 行为仍由单测与修复前运行证据支持" |
| R5 | `SAFETY_AUDIT.md:3-4` | "实测会 fail-closed" | 保留结论，但补时间点与状态："2026-12-01 修复前实测；修复后未再触发无快照场景" |
| R6 | `EXPERIMENT_RESULTS.md:47-60`（E-C.1） | "broker 调用 `SafetyLayer.admit`。结果全部被拒 … C 组**还没有任何一次真实运动**" | 同文件内被 E-C.2 推翻 → 在 E-C.1 开头加"（已被 E-C.2 取代：管道已打通；**仍**不得声称成功率/恢复率）" |
| R7 | `EXPERIMENT_RESULTS.md:42` | "真仿真端到端跑通 | **已完成（1 次，见 E-C.2）**" | 改为"1 次运行完成，但按 ROUND2 冻结判据判 **INVALID_INFRA**（初始状态已满足目标）→ 不计为任务成功" |
| R8 | `EXPERIMENT_RESULTS.md:76` | "independent_success（driver 按每步 accepted+executed+verified 判定）| true" | 现行 `live_program_run.py:282-288` 要求 `verified_postconditions` 含 `object_at_zone`，而该 episode 该字段为空（`:819`）→ 按现码应为 false → 改为"true 来自**旧版** driver 的逐步判定；`verified_postconditions=[]`，不得据此声称任务级独立验证" |
| R9 | `EXPERIMENT_RESULTS.md:99-100` | "`verified_postconditions` 仍为空，是 driver 复制字段时未搬运" | 现行代码已实现搬运（`live_program_run.py:270-278`）→ 改为"该 episode 由旧版驱动生成，字段语义与现码不一致，**不能用现码复算**" |
| R10 | `BASELINE_AUDIT.md:16, 210` | "3.40–13.57 mm（7 次成功放置），中位数约 8.2 mm" / 列 10 个值 + "中位数 8.25 mm" | 改为"12 次成功放置：min 1.05 / median 6.23 / mean 6.64 / sd 3.49 / max 13.57 mm（n=12，逐个可复核）"（详见 §2.9） |
| R11 | `FINAL_REPORT.md:34` | "落点 3.4–13.6 mm" | 同上继承错误 → 改为"1.05–13.57 mm（n=12，中位 6.23）" |
| R12 | `FINAL_REPORT.md:7` | "重复窗口 4/5（与历史 E-021 FSM 19/20 **同量级**）" | 跨 fingerprint 量级结论越界（`BENCHMARK_PROTOCOL.md:158-159`）→ 改为"4/5；历史 E-021 19/20 来自不同机器/fingerprint，仅参考，不可合并、不可比" |
| R13 | `EXPERIMENT_RESULTS.md:26` | "box_rise 0.0957 vs 0.0792 | CONSISTENT（差异有 `rise_catchup_delta_m`=0.0165 m 解释）" | 补口径："该检查是**单侧 overclaim 闸门**（`92_referee.py:186-199`），delta 被 `max(0,·)` 截断为 0；即'服务器未多报'，**不是**两值一致" |

**已核实为一致、无需改动的三处**（避免"到处都要改"的印象）：
`SAFETY_AUDIT.md:13``never_loosen_safety` → 实际存在于 `propose.py:128`；
`SAFETY_AUDIT.md:22-23` 的 AST 独立性单测 → `flexcell_safety/test/test_independence.py:16` 存在；
`EXPERIMENT_RESULTS.md:16` 的 Wilson 95% CI 0.376–0.964 → 我按 Wilson 公式复算 n=5、p̂=0.8 得
0.3755–0.9638，正确。

---

## 4. 其他必须记录的发现（不在十项内，但影响第二轮）

### 4.1 基准任务集声明的世界与真实世界不符（严重）

`scripts/evo/tasks.json:7` 声明
`zone_2=[0.30,0.15,0.0175]`、`zone_3=[-0.10,0.20,0.0175]`，世界实际是
`zone_2=(0.250,0.050)`（`worlds/flexcell_world.sdf:145`）、**没有 zone_3**
（SDF 全文 155 行只有 `:97-153` 的 a/b/zone_1/zone_2）。且 `zone_3.x=-0.10` 落在
`workspace_box.x=[-0.05,0.45]`（`layout.json:5-9`）之外 → 安全层必然 `REJECT_WORKSPACE`。
同一组假坐标在 `runner.py:441-442, 624-627, 657-658` 被硬编码 3 次。
涉及任务：T02（链到 zone_3）、T06（box_b→zone_2）、T08（box_c→zone_3）。`target_box_c`
只在可选 profile `scripts/sim_profile.py:20,50-86` 里存在，当前栈 `week1.yaml:4` 只跟踪 a、b。
**→ 真实窗口在这三个任务上会以错误坐标为判据；必须修正或禁用。**

### 4.2 容差双口径（必须选一个当主判据）

`tasks.json:9,17,32` 用 `default_tolerance_m=0.01` / `max_error_m=0.012`；
而安全层与技能用 `0.06`（`layout.json:285-286`，由
`test_layout_matches_world.py:114-117` 断言等于 `week1.yaml:59`）。
→ 冻结协议 §1 已裁决：**P=0.060（主）/ Q=0.012（次）**，两者分开报告，永不合并。

### 4.3 真实 B/C 窗口在当前代码里**不可执行**

`runner.py:530-534`：非 dry-run 且 arm≠A 时直接拒绝（原文）：

    raise RuntimeError("real B/C windows need flexcell_agent.runtime plus the real
        Broker/Safety factories; that integration is not wired in this phase")

→ 「A/B/C 配对对照」在基准 harness 上仍不可跑；第二轮只能用
`scripts/evo_lead/live_program_run.py` 单 episode 驱动（它没有对照 harness 能力）。
这是第二轮"配对实验"的最大结构性约束。

### 4.4 注入通道真实可用性（决定 RT3 能不能做）

`inject.py:54` `REAL_ADAPTERS = {flexcell_inject_topic, goal_pose_override}`
→ 真实可执行：`pick_failure_once`/`pick_failure_always`（`:44-45`）、`unreachable_goal`（`:50`）。
**不可执行**：`false_success_report`（`:51` 走 `verification_override`）、
`perception_stale`(`world_snapshot_override`)、`planning_failure/execution_timeout/backend_timeout`
(`broker_fault`) —— 后三者需要 broker 侧钩子，当前无真实适配器
（`BENCHMARK_PROTOCOL.md:155-157` 亦承认 fail-closed）。
另：`live_program_run.py:200-213` 的参数表里**没有**注入入口 → RT3 需要接线。

### 4.5 一次未完成的 round-2 运行（不得当结论）

`/home/ros/evo_out/T1v2/` 只有 `task_definition.json`（`initial_horizontal_distance_m=0.180278`,
`non_trivial=true`, `definition_sha256=fd11ca09…`, `seed=1`, `layout_digest=ee6331c1…`），
**没有** `preflight.json`/`episode_*.json`/`summary.json`。
→ 截至审计时点，第二轮**没有任何结果证据**；这个目录只能证明"冻结定义已生成"，不能证明跑过。

### 4.6 两个字段语义陷阱（会让下游读错数）

1. `place` 调用的 `object_released` 后置条件里 `position_error_m = 0.2743`（EE→物体距离），
   同一次调用的 `object_at_zone` 里 `position_error_m = 0.0062459`（zone 误差）
   （`episode_T1-C.json:339` vs `:367`）→ **同名不同义**。冻结协议 §5.4 已要求 zone 误差
   一律读 `horizontal_error_m` 或带 `postcondition` 名一起读。
2. `episode` 的 `failure_stage` 在成功时为 `"unknown"`（`episode:658`），
   `verified_postconditions` 为空但 `independent_success=true` → 字段组合自相矛盾，
   任何自动汇总脚本都会被误导。

### 4.7 墙钟并列的误读风险

`episode:820` `wall_s=14.048`（单物体 2 次 motion）与 `61_F_repeat_summary.out` 的
27.948–29.194 s（双物体 6 步 FSM）动作数不同。三份报告未直接比较（PASS），
但 `EXPERIMENT_RESULTS.md:80` 与 `BASELINE_AUDIT.md:17` 相距不远，
建议第二轮报告里显式写"不可比"。

### 4.8 单测数量静态核对（我未复跑，只数了 `def test_`）

| 位置 | 计数 | 报告里的说法 | 一致性 |
| --- | --- | --- | --- |
| `flexcell_evolution/test/test_evolution.py` | 18 | "18/18 单测"（`FINAL_REPORT.md:28`） | 数目一致；**通过状态未复核** |
| `scripts/evo/test/test_offline.py` | 7 | "dry-run 7 项全绿"（`FINAL_REPORT.md:29`） | 数目一致；通过状态未复核 |
| `flexcell_safety/test/`（16 文件） | 144 | 未给数字 | — |
| `flexcell_agent/test/`（7 文件） | 68 | "见各包 pytest 输出"（`EXPERIMENT_RESULTS.md:38`） | 未落盘具体输出 |

---

## 5. 阻断项（交给 Lead 处理，我不改代码）

| ID | 阻断 | 影响 | 建议动作 |
| --- | --- | --- | --- |
| **B1** | `--no-reset` 可绕过 reset 门槛（`live_program_run.py:237` 写 `skipped:True` 且 `ok:True`，`:139` 只看 `ok`） | INVALID_INFRA 判据可被绕过，等于第一轮漏洞未真正堵死 | 计分 trial 禁用 `--no-reset`；preflight 增加 `reset.skipped == false`；reset 段缺失即 INVALID_INFRA |
| **B2** | `flexcell_agent.llm_author` 不存在（`live_program_run.py:179`），且 `ProgramSource` 无 `llm_calls/tokens/prompt_sha256` | 第二轮"真实 LLM 生成"证据无法产出 | 改用 `author.author_task(mode='llm')` 并补三个 provenance 字段；否则只能记 `template_fallback` |
| **B3** | `tasks.json` 的 zone_2/zone_3/target_box_c 与世界不符（§4.1） | 真实窗口在这些任务上判据错误 | 修正为 SDF 坐标或禁用 T02/T06/T08；真实窗口坐标唯一来源改为 `layout.json` |
| **B4** | 基准 harness 真实 B/C 直接 Refuse（`runner.py:530-534`） | A/B/C 配对对照不可跑 | 第二轮配对实验只能走 `live_program_run.py` 单 episode + 事后按配对键汇总；或显式声明"本轮不做配对" |
| **B5** | RT2/RT3 所需字段/参数缺失（`task_definition` 单步、无 `--inject`、无 `trial_index`） | 多步链与抓取恢复两类任务不可执行 | 按冻结协议 §4 的字段清单补；未补前这两类任务一律 INVALID_INFRA |
| **B6** | 三份报告 13 处口径不一致（§3） | 第二轮报告会继承矛盾 | 按 §3 的"应改口径"逐条改，或在新报告里显式写"以本清单为准" |

---

## 6. 审计边界（我做了什么 / 没做什么）

**做了**：读全部相关 md/json/py/sdf/yaml；逐条核对行号；从原始 session 输出重算 12 个落点误差
（median/mean/sd）；用 SDF+yaml 坐标重算 4 组 (object, zone) 初始距离；读 referee.jsonl 全字段并
读其判定代码；读驱动/运行时/沙箱/演化包的关键函数；静态计数单测函数；核对 4 个源文件 sha256
并与 round-2 `task_definition.json` 的 `layout_digest` 交叉验证。

**没做**：未跑任何仿真；未跑 pytest（因此所有"通过/全绿"类断言在我这里都是 UNVERIFIED，
只有**数目**被静态核对）；未跑 `92_referee.py`；未启停栈；未改任何代码/阈值；未 git 操作；
未联系开发 teammate（问题全部写在 §5）。

**未核实的清单（UNVERIFIED，明确列出缺什么）**

1. `FINAL_REPORT.md:28`"18/18 单测通过" → 缺 pytest 输出落盘（数目已核对=18）。
2. `FINAL_REPORT.md:29`"dry-run 7 项全绿" → 同上（数目=7）。
3. `EXPERIMENT_RESULTS.md:38`"flexcell_agent/test 单测通过" → 无落盘输出（静态计数 68）。
4. 4/5 电池中除 happy 之外的落点数字的**独立**复核 → 从未做过，缺 referee 对这 12 个值的重算。
5. `BASELINE_AUDIT.md:170` F6"`flexcell reset` RC=139 但 JSON ok" → 历史说法，本轮未复测。
6. 第一轮 live 运行的具体 reset 行为（是否有任何 reset 尝试）→ 无日志，缺证据。
7. 沙箱对抗性（能否逃逸）→ 未测，且文档声明不声称。
8. `EVOLUTION_LOG.md` / `REPORT_MANIFEST.md` 与三份报告的版本对应关系 → 未逐版比对
   （只按内容判定三份报告互相矛盾）。

---

## 7. 一句话总结

第一轮的证据链**结构是诚实的**（区分自报/真值、标注 dry-run、失败样本保留、模板没冒充 LLM），
但**唯一一次 live 运行不可用**：物体起点距目标中心 11.4517 mm，判据在执行前就已经满足，
所以"端到端跑通"只能降级为"管道贯通"。第二轮的驱动已经把 reset + preflight 写进去了
（方向正确），但还有一个可绕过的缺口（`--no-reset`），而"非平凡任务集 / 初始距离 / 容差口径 /
演化四类证据字段"必须在跑之前冻结——本文与 `ROUND2_FROZEN_PROTOCOL.md` 就是这次冻结。
