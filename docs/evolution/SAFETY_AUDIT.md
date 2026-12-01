# SAFETY AUDIT — EvoBot 本轮（2026-12-01）

> 结论先行：**安全层实现了"agent 提议 / 独立验证器裁决"的结构隔离，并且实测会 fail-closed；
> 但它不是形式化验证，也不是对抗恶意程序的沙箱。** 本轮没有、也不允许为提升成功率而放宽任何安全约束。

## 1. 威胁模型（本轮真正防的是什么）

| # | 威胁 | 是否本轮处理 | 机制 |
| --- | --- | --- | --- |
| T1 | Agent 生成越界/不可达/超时的动作 | ✅ | `SafetyLayer.admit` 9 项检查，拒绝而非夹紧 |
| T2 | Agent 在观测过期/缺失时仍动作 | ✅ | `freshness` + `sim_only`，无快照即拒（实测生效，见 EXPERIMENT_RESULTS E-C.1） |
| T3 | Agent 把"我完成了"当成完成 | ✅ | `verify()` 只用 ground-truth 快照；四态 ACCEPTED/EXECUTED/VERIFIED/COMPLETED 分离 |
| T4 | Agent 通过自修改放宽安全层提升成功率 | ✅（结构） | `propose.py` 无任何放宽安全阈值的策略；`never_loosen_safety` 标记；安全层不 import agent 包（有单测扫 AST 断言） |
| T5 | 真机被误驱动 | ✅ | `sim_only` 硬编码：`backend != 'sim'` 一律 `REJECT_HARDWARE_DISABLED` |
| T6 | Agent 程序读写文件/网络/任意 ROS | ⚠️ **部分** | 子进程 + AST 白名单 + 禁 import + 能力 RPC；**这是能力边界，不是对抗性安全边界** |
| T7 | 恶意构造的代码逃逸 CPython 沙箱 | ❌ 不防 | 需要 gVisor/wasm/容器，本轮未做，也不声称做到 |
| T8 | 侧信道 / 拒绝服务 | ❌ 不防 | 仅有 wall_s / max_calls / 输出大小等资源限额 |

## 2. 独立性的实现方式（可检查，不是口号）

1. **包依赖方向单向**：`flexcell_safety` 不得 import `flexcell_agent`；`flexcell_evolution` 不 import 二者。
   仓库内生成了断言该方向的单测（safety 侧 `test/` 内 AST 扫描）。
2. **数据模型冻结**：`flexcell_safety/model.py` 是唯一跨层结构，agent 侧只读。
3. **判定不来自被判定者**：`Episode.independent_success` 只由 safety 的 `verified` 标记推导；
   程序自报 `outcome=COMPLETED` 不能改变它（`loop.py` 与 driver 均如此实现）。
4. **失败关闭（fail-closed）实测**：无世界快照时 safety 返回 REJECT，broker 不派发动作。
   2026-12-01 的首次集成运行就是这个状态——那一次真实运动未发生，这正是预期行为；随后 RosBackend 快照缺陷修复，同一安全层放行了 T1 的 observe/pick/place/verify（2 次 motion，见 EXPERIMENT_RESULTS E-C.2），安全层本身未改动。

## 3. 已实测的安全行为

- `observe / move_ee / pick / place / verify_at` 在合法请求下全部 ALLOW（safety-verifier smoke）。
- `backend='hardware'` → `REJECT_HARDWARE_DISABLED`，且 `checks` 中点名 `sim_only`。
- `verify(object_at_zone)` 返回 `measured.position_error_m` 与 `object_at_zone` 布尔，容差取自 `layout.json`。
- 无快照 → REJECT（见上）。

## 4. 安全层没有覆盖的范围（必须披露）

- 不做形式化/模型检验；规则是人写的，可能有漏项。
- 碰撞检查是 `layout.json` 的 AABB 近似，不是真实网格碰撞。
- 不校验 MoveIt 自己的规划结果（那是 `ERR_*_COLLISION_FREE_PLAN` 路径）。
- 不防 Replay/重放攻击、（除 rate_limit 外）不防资源耗尽。
- 速率限制是"每程序每 10 s 的 motion 调用数"，不是系统级配额。

## 5. 红线遵守情况

| 红线 | 状态 |
| --- | --- |
| 不以关闭安全机制换成功率 | ✅ 未做，且 `propose` 里没有这种策略 |
| 不把 LLM 声称当成功证据 | ✅ `independent_success` 只认 safety |
| 真实硬件默认关闭 | ✅ `sim_only` 硬编码，无开关 |
| Mock 不当作真实实验 | ✅ 本轮无任何 Mock VLA 被描述为真实推理 |
| 不改成功判据 / 不剔除不利样本 | ✅ Baseline A 的 4/5 与 invalid 用例的类型化失败都照实记录 |
