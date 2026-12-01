# EvoBot / FlexCell 演化架构契约 v0（2026-12-01）

> 本文件是**本轮演化的唯一接口契约**。所有并行工作必须按此实现，不得各自发明接口。
> 一旦需要修改本契约，由 Lead 修改并在 EVOLUTION_LOG.md 记录原因。

## 0. 本轮要解决的三个缺口

审计结论（详见 `BASELINE_AUDIT.md`）：

| 缺口 | 现状 | 本轮目标 |
| --- | --- | --- |
| **G1 任务表达力** | `/run_demo` 是硬编码 FSM；策略层的 Decision 只能从执行器给的 action menu 里挑一个原子动作，无循环/条件/重试表达式 | 引入 **Embodied Program Runtime**：Agent 生成带控制流的程序，经能力注册表调用技能 |
| **G2 验证独立性** | 技能自报 `status=SUCCESS` 与执行器自己的后置条件检查**同进程/同代码库**；`RunDemo.fsm_trace` 由执行器自己写 | **独立安全与验证层**：agent 提议，独立验证器裁决；成功必须由 ground-truth 观测判定 |
| **G3 闭环自演化** | 有 bounded recovery（reobserve + 重试 1 次），但只对 3 类可恢复错误生效、参数不改、经验不沉淀 | **Observe→Diagnose→Propose→Validate→Execute→Verify→Retain/Rollback** 闭环 + 技能生命周期 |

## 1. 分层（自上而下，箭头是唯一允许的调用方向）

```
  自然语言任务
        │
   ┌────▼─────────────────────────────────────────────┐
   │ L5  Agent / Program Author  (flexcell_agent.author)│  可替换：模板 / LLM / 人
   └────┬─────────────────────────────────────────────┘
        │ 生成受限 Python 程序文本（不接触 ROS）
   ┌────▼─────────────────────────────────────────────┐
   │ L4  Program Runtime (flexcell_agent.runtime)      │  子进程沙箱 + 能力 RPC
   │     control flow / state / retry / timeout        │
   └────┬─────────────────────────────────────────────┘
        │ CapabilityCall(name, params)  ← JSON lines over pipe
   ┌────▼─────────────────────────────────────────────┐
   │ L3  Capability Broker (flexcell_agent.broker)     │  注册表校验 + 参数 schema
   └────┬─────────────────────────────────────────────┘
        │ ActionRequest
   ┌────▼─────────────────────────────────────────────┐
   │ L2  Independent Safety & Verification             │  ★ 不 import L4/L5
   │     (flexcell_safety)                             │
   │     admit() → ALLOW/REJECT    verify() → Verified  │
   └────┬─────────────────────────────────────────────┘
        │ ROS2 action goal
   ┌────▼─────────────────────────────────────────────┐
   │ L1  Robot skills (既有, 不改契约)                  │
   │  /observe /pick_object /place_object /verify_object│
   │  /move_to_pose /run_demo /run_pick_place           │
   └──────────────────────────────────────────────────┘
```

**硬不变量**

- **I1** L4/L5 永远拿不到 ROS 句柄、文件句柄、网络。它们只能产生 `CapabilityCall`。
- **I2** L2 只依赖 L1 的 action 接口和 `flexcell_interfaces`，**不得 import `flexcell_agent`**。
- **I3** L3 只有在 L2 返回 `ALLOW` 时才向 L1 派发。
- **I4** 任务成功 = L2 的 `verify()` 返回 `Verified=True` 且基于 ground-truth 采样。技能自报成功不算。
- **I5** 任何真实硬件执行路径默认关闭（`sim_only=True` 硬编码为真），本轮不提供开关。

## 2. 模块与写作用域（并行工作分工）

| 模块 | 路径 | 所有者 |
| --- | --- | --- |
| Program Runtime + Broker + Author | `src/flexcell/flexcell_agent/` | runtime-engineer |
| Independence Safety & Verification | `src/flexcell/flexcell_safety/` | safety-verifier |
| Benchmark harness / 故障注入 / 指标 | `scripts/evo/`, `infra/evo-*.json` | benchmark-runner |
| 演化闭环 + 技能生命周期 + 集成 | `src/flexcell/flexcell_agent/evolution.py` | Lead |
| 文档 `docs/evolution/*` | 见各文件名 owner | Lead / 各自 |

## 3. 接口定义（**冻结**，实现方不得改签名）

### 3.1 `flexcell_agent.capabilities`

```python
@dataclass(frozen=True)
class CapabilitySpec:
    name: str                 # 程序里写的名字
    action: str               # ROS action: observe|pick_object|place_object|verify_object|move_to_pose
    params: Mapping[str, ParamSpec]   # 参数名 -> 类型/范围/必填
    preconditions: tuple[str, ...]    # 语义前置条件名（由 L2 检查）
    postconditions: tuple[str, ...]   # 语义后置条件名（由 L2 verify 判定）
    timeout_s: float                  # 该能力允许的最大执行时间
    safety_class: str                 # "motion" | "sensing"

@dataclass(frozen=True)
class CapabilityCall:
    name: str
    params: Mapping[str, object]      # 只允许 JSON 标量/列表/字典
    request_id: str                   # 由 runtime 生成，用于证据链

@dataclass
class CapabilityResult:
    ok: bool
    status: str                       # "ACCEPTED"|"EXECUTED"|"REJECTED"|"FAILED"|"TIMEOUT"|"ERROR"
    error_code: int                   # 0 = none
    error_name: str                   # 类型化名字，如 ERR_GRASP_FAILED
    data: Mapping[str, object]        # 技能返回的结构化字段（pose/error m/...）
    evidence_id: str
    elapsed_s: float
```

**首批能力（必须实现且语义固定）**

| name | action | params | postconditions |
| --- | --- | --- | --- |
| `observe` | Observe | `{}` | `world_fresh` |
| `pick` | PickObject | `{object_name: str, deadline_ms?: int}` | `object_carried` |
| `place` | PlaceObject | `{object_name: str, zone: str}` | `object_released`, `object_at_zone` |
| `verify_at` | VerifyObject | `{object_name: str, zone: str}` | （判定型，返回 verified） |
| `move_ee` | MoveToPose | `{x,y,z,qx,qy,qz,qw,profile?}` | `pose_reached` |

> `place` 的 `zone` 由 L3 解析成实际 `place_pose`（zone 名 → 世界坐标，配置在 `flexcell_safety/layout.json`，**不在程序里硬编码坐标**）。

### 3.2 `flexcell_safety.layer`

```python
@dataclass(frozen=True)
class ActionRequest:
    capability: str
    resolved: Mapping[str, object]   # zone 已解析、单位已规范化
    request_id: str
    program_id: str
    simulated_s: float               # 程序侧时钟

@dataclass(frozen=True)
class Verdict:
    allowed: bool
    code: str        # OK / REJECT_<REASON>
    detail: str
    checks: tuple[CheckRecord, ...]   # 每项检查的名字/是否通过/观察值

class SafetyLayer:
    def admit(self, req: ActionRequest, world: WorldSnapshot, robot: RobotSnapshot) -> Verdict
    def verify(self, postcondition: str, *, object_name: str, zone: str | None,
               world_before: WorldSnapshot, world_after: WorldSnapshot,
               tolerance_m: float) -> VerificationResult
```

`VerificationResult`: `{verified: bool, postcondition: str, measured: dict, tolerance_m: float, evidence_id: str, reason: str}`

**必须实现的检查（每条都要有单元测试，可用伪造快照离线跑）**

1. `workspace_box` — 目标 EE 位置在 `layout.json` 声明的工作空间盒内
2. `joint_limits` — 目标关节角在 URDF 限位内（从 `open_manipulator_description` 读，缺省用 `layout.json`）
3. `velocity_accel` — 目标速度/加速度不超过 profile 上限
4. `collision_aabb` — EE 轨迹与 `layout.json` 中的障碍/桌面 AABB 无交
5. `freshness` — `WorldSnapshot.age_s <= max_age_s`
6. `deadline` — 请求的 `deadline_ms` 在允许区间且未超程序剩余预算
7. `object_known` — 目标物体在 snapshot 里 `available`
8. `rate_limit` — 单程序单位时间内 motion 调用数上限
9. `sim_only` — 硬件后端未启用（本轮恒真，写死并测试它拒绝 hardware 后端）

### 3.3 `flexcell_agent.runtime`

```python
run_program(source: str, broker: Broker, *, limits: RunLimits) -> ProgramResult
@dataclass
class ProgramResult:
    outcome: str          # COMPLETED|FAILED|TIMEOUT|REJECTED|ABORTED
    state: dict           # 程序自己设置的变量（用于诊断）
    calls: tuple[CallRecord, ...]   # 每次能力调用的请求/裁决/结果
    trace: tuple[TraceEvent, ...]   # 控制流轨迹（分支/循环/重试/异常）
    failure: Failure | None         # {stage: "perception|planning|control|execution|verification|safety|communication", code, detail}
```

**语言子集（受限 Python）**

允许：赋值、`if/elif/else`、`for ... in range(...)`、`while`（必须带 `iters()` 或显式计数器上限）、`try/except/finally`、`break/continue/return`、`def`（嵌套层数 ≤1）、比较与布尔运算、算术、f-string、list/dict/tuple/set 字面量与推导式、`len/min/max/abs/round/sum/sorted/enumerate/zip/str/int/float/bool`、
`import math`（只允许 math）**或**内置 `math` 命名空间。

禁止（AST 层拒绝，**不是**字符串黑名单）：`import` 除 math 外、`__*` 任意属性、`eval/exec/compile/open/input/getattr/setattr/delattr/globals/locals/vars/__builtins__`、`class`、`async/await/yield`、`with`、`lambda` 只要 arg 数 ≤2 允许否则拒绝、`raise` 只允许 `RuntimeError/ValueError/TimeoutError`。

**程序可见的唯一外部 API**（都是普通对象，不是 ROS）：

```python
ctx.call(name, **params) -> CapabilityResult     # 能力调用
ctx.observe() -> WorldView                       # = ctx.call('observe').data 的便捷视图
ctx.log(msg)                                     # 写 trace，不落盘任意路径
ctx.now() -> float                                # 程序侧单调秒
ctx.state                                       # dict，跨轮持久保存用
```

**资源限额** `RunLimits`: `wall_s=120`（默认）、`max_calls=40`、`max_motion_calls=12`、`max_loop_iters=200`、`max_output_bytes=64k`。

### 3.4 四态区分（L2 与 L3 联合产出，**必须**出现在每次调用的记录里）

| 态 | 判定依据 | 谁写 |
| --- | --- | --- |
| `ACCEPTED` | L2 `admit()→ALLOW` 且 goal 已发出 | broker |
| `EXECUTED` | action result 返回且 `execution_started`/有实测位移 | broker |
| `VERIFIED` | L2 `verify()` 基于 ground-truth 返回 true | safety layer |
| `COMPLETED` | 程序级后置条件全部 VERIFIED | runtime |

## 4. 测试与验收要求

- 每个新包必须有 pytest 单测，**不依赖 Gazebo**（用 fake broker / fake snapshot）。
  `python3 -m pytest src/flexcell/flexcell_agent/test src/flexcell/flexcell_safety/test -q` 必须全绿。
- 仿真侧实验只认 `scripts/evo/` 产出的 JSON 证据；不得手写结论。
- **禁止**为了让指标好看而降低安全阈值、改成功判据或无限重试。

## 5. 并行纪律

- 严格在自己写作用域内改文件。跨域需求 → 发消息给 Lead。
- 不 `git commit`（Lead 统一提交）；不 push；不删别人文件。
- 不启动/停止 `flexcell` 栈（仿真栈由 Lead 独占调度）。
