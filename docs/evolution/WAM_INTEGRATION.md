# WAM Integration — 接口、Shadow/Mock 边界与不可行性（2026-12-02）

> **声明（必须放最前面）：本轮没有任何真实 WAM 推理发生。**
> 仓库里不存在 WAM 权重、不存在 CUDA 推理路径、没有调用过任何模型服务。
> 本包提供的是**经过单测的扩展接口** + **明确标注来源的 Shadow 固定回放** + **可编程 Mock** +
> **不伪造响应的 HTTP 适配器骨架**。任何把 `fixture_sha256` 的 chunk 说成"模型输出"的表述都是错的。

## 0. 契约出处（先澄清一件事）

`docs/evolution/ARCHITECTURE.md` v0 里**没有**单独的 "Backend" 小节（它冻结的是 L3 能力契约、
L2 `SafetyLayer.admit/verify` 签名、L4 `run_program` 与四态）。因此本包不发明新契约，只做两件事：

1. **复用** §1 的分层与不变量 I3/I4：任何会动的东西必须先过 L2 裁决，技能/模型自报不算成功；
2. **复用** §3.2 的 `SafetyLayer.admit(ActionRequest, WorldSnapshot, RobotSnapshot) -> Verdict`
   作为唯一安全门，不新增旁路。

如果后续要为 WAM 冻结一份正式 Backend 契约，应改 `ARCHITECTURE.md` 并记入 `EVOLUTION_LOG.md`（Lead 负责），
本文件不擅自修改契约。

## 1. 可得模型 / 许可（一手来源：`docs/evolution/RELATED_WORK.md` §2.2）

| 模型 | 许可 | 代码/权重可得性 | 本轮能否真跑 |
| --- | --- | --- | --- |
| AW-0 (arXiv:2610.30136) | 论文 **CC BY** | GitHub 仅见项目网站仓库（MIT），**未见权重/训练代码** | 否（无权重） |
| DreamZero (arXiv:2602.15922) | 论文 CC BY；代码 **Apache-2.0** | 代码开放，14B 量级（B 级旁证） | 否（显存不足，本机无 CUDA） |
| Cosmos Policy (arXiv:2601.16163) | **CC BY** | 需目标平台示范数据做后训练 | 否（无数据/无 GPU） |
| LingBot-VA / 2.0 | **CC BY** | 权重/许可细节未逐一核实 | 否 |
| WALL-WM (arXiv:2606.01955) | **CC BY-NC-ND**（禁商用/禁演绎） | — | **不得**纳入产品链路，只能作论文对照 |
| Wall-OSS-0.5 (`wall-x`) | 代码 **Apache-2.0** | 基于 Qwen2.5-VL-3B；单卡微调 **≥48 GB VRAM**，CUDA 12.x + FlashAttention 2.8.3 | 否（本机 VRAM=0） |

来源：`docs/evolution/RELATED_WORK.md:125-169`、`:199-202`、`:431-438`、`:465-466`。

## 2. 本机不可行的量化理由

| 项 | 实测/一手值 | 出处 |
| --- | --- | --- |
| CUDA GPU | **无**（`/dev/dxg` 存在但无 CUDA 驱动，OpenGL 由 Mesa llvmpipe 提供） | `BASELINE_AUDIT.md:42` |
| 内存 | **15 GB** | `BASELINE_AUDIT.md:41` |
| 单卡微调门槛 | **≥48 GB VRAM** | wall-x README（`RELATED_WORK.md:431`） |
| 官方推理路径 | **CUDA 前向，未提供 CPU 路径** | `RELATED_WORK.md:432` |
| DreamZero 规模 | 14B 量级 | `RELATED_WORK.md:147` |

结论：不做"把 14B/3B 权重塞进 15 GB 无 GPU 机器"的表演；本轮的交付物是**接口 + 门 + 影子回放**，
并把"真跑需要什么"写进 §7。

## 3. 接口（`src/flexcell/flexcell_wam/`）

### 3.1 Observation — 明确 frame / 时间戳 / 字段来源

```python
@dataclass(frozen=True)
class Observation:
    world: WorldSnapshot        # flexcell_safety.model（ground truth，不含模型自造感知）
    instruction: str            # 调用方自然语言，非后端生成
    frame: str = "world"        # 所有笛卡尔量所在坐标系；未知 frame 直接拒绝
    captured_wall_s: float      # time.monotonic() 采样时刻（非 wall clock 日期）
    source: Mapping[str, str]   # 逐字段来源，例如 world.objects/world.robot/instruction
    schema_version: int = 1
```

`Observation.to_dict()` 是唯一跨进程（HTTP）表示，JSON 安全，且**先**校验：
`WorldSnapshot.age_s <= max_age`、`captured_wall_s` 新鲜、frame 合法、instruction 非空。
字段来源写进 `source`，例如：

- `world.objects` → `flexcell_safety.model.WorldSnapshot.objects (SIMULATION_GROUND_TRUTH)`
- `world.robot` → `WorldSnapshot.robot`（关节、EE pose、gripper）
- `instruction` → 调用方文本（后端不得改写）

### 3.2 ActionChunk — horizon / dt / representation / frame 显式

```python
@dataclass(frozen=True)
class ActionChunk:
    actions: tuple[WamAction, ...]
    horizon: int            # 必须等于 len(actions)，不匹配即 WamContractError
    dt_s: float             # 必须 > 0；每个 action 的 dt_s 必须与 chunk 一致
    frame: str              # 默认笛卡尔 frame
    source_backend: str     # 必填：谁产生的（shadow_fixture / mock_backend / http_adapter）
    source_kind: str        # 必填：hand_written_fixture / mock_injected / http_response
    instruction: str
    created_wall_s: float
    fixture_sha256: str     # shadow 回放时必带，用于证据链
```

`WamAction.representation` 是**显式枚举**，绝不按向量长度猜：

| representation | 长度 | 含义 | 投影结果 |
| --- | --- | --- | --- |
| `eef_se3` | 7 | x,y,z + 单位四元数 | 允许（四元数须单位；朝向须接近 identity） |
| `eef_se3_rpy` | 6 | x,y,z + roll,pitch,yaw | **REJECT `ERR_WAM_RPY_NOT_SUPPORTED`** |
| `eef_delta_se3` | 7 | 世界系位移 + 旋转增量 | 允许（旋转增量必须为 0） |
| `joint_positions` | 4 | joint1..4 | 允许，但必须带 `metadata.target_position` 做工作空间检查 |
| `gripper_aperture` | 1 | 夹爪开合 | **REJECT `ERR_WAM_GRIPPER_REQUIRES_SKILL`** |

**为什么 rpy 必须拒绝而不是"静默转四元数"**：OMX 只有 4 个 revolute joint + 1 个 prismatic 夹爪，
没有腕部；把 rpy 当成可执行朝向就是伪造能力。同理，非 identity 朝向、非单位四元数、
超出 0.392 m 可达半径的目标，全部是**类型化 REJECT**，不是 clamp、不是丢弃。

### 3.3 WamBackend Protocol

```python
@runtime_checkable
class WamBackend(Protocol):
    def predict(self, observation: Observation, instruction: str) -> ActionChunk: ...
    def capabilities(self) -> Mapping[str, object]: ...
    def close(self) -> None: ...
```

三个实现：

| 实现 | 来源 | 是否推理 | 行为 |
| --- | --- | --- | --- |
| `ShadowWamBackend` | 固定 fixture（见 §4） | **否**（`inference=False`, `model=None`） | 回放同一 chunk，带 `fixture_sha256` 与 disclaimer |
| `MockWamBackend` | 可编程脚本 | **否** | 成功 / 失败 / 超时 / rpy / 越界 / 过期 / 自定义异常 |
| `HttpWamBackend` | 显式 endpoint | **未声称**（`inference=False`, `verified_inference=False`） | 无 endpoint 构造即 `WamEndpointNotConfigured`；不重试伪造、不本地回退、不编造响应 |

## 4. Shadow fixture（可复核）

- 文件：`src/flexcell/flexcell_wam/fixture.py`
- 名称：`shadow_omx_approach_v1`，horizon=3，dt=0.1 s，frame=`world`
- **SHA-256 = `ddac8151dca3d12cfa7d18da83a27625d4edc48800fe0d438ecf0d53caf6adb8`**
- 三个动作：`eef_se3` 接近位 (0.18, 0, 0.24) → `eef_delta_se3` 世界 -Z 0.06 m → `gripper_aperture` -0.011（关闭）
- 每个动作带 `source`（`fixture:shadow_omx_approach_v1[i]:...`）与 `metadata.semantic`
- 派生来源：`flexcell_safety/layout.json:zones.zone_1`、`week1.yaml:pick_server.approach_hover_m=0.22`、
  `week1.yaml:pick_server.gripper_close_position=-0.011`

复核命令：

```bash
PYTHONPATH=src/flexcell python3 scripts/wam/check_fixture.py
PYTHONPATH=src/flexcell python3 scripts/wam/shadow_admit.py
```

## 5. 安全门：`AdmissionBridge`

`src/flexcell/flexcell_wam/bridge.py` 不做执行，只做**逐动作准入**：

1. **未知 backend** → `ERR_WAM_UNKNOWN_BACKEND`（stage=`backend`，安全层都不会被调用）；
2. **过期** observation/chunk → `ERR_WAM_STALE`（stage=`freshness`）；
3. **投影失败**（rpy / 非单位四元数 / 非 identity 朝向 / 越界 / 夹爪直令）→ 类型化 code（stage=`projection`）；
4. 通过后构造冻结模型 `ActionRequest(capability="move_ee", resolved=..., backend="sim")`，
   **只**调用 `SafetyLayer.admit()`；`REJECT_*` 原样落记录（stage=`safety`）；
5. `on_allowed` 回调只对 ALLOW 的动作触发（测试里计数 = 2），**默认 None**：本包不派发任何动作。

`bridge.py`/`backends.py`/`types.py`/`projection.py` 均不 import rclpy、`geometry_msgs`、
`flexcell_interfaces`（`test/test_no_ros.py` 用 AST + 子进程双重断言）。

## 6. 实测：Shadow → 现有 SafetyLayer 的 ALLOW / REJECT 明细

命令：`PYTHONPATH=src/flexcell python3 scripts/wam/shadow_admit.py`（离线，无仿真/无 ROS 节点）。

| # | capability | 结果 | code | stage | 检查 |
| --- | --- | --- | --- | --- | --- |
| 0 | `move_ee` | **ALLOW** | `OK` | `none` | 9/9 通过（workspace_box 目标 [0.18, 0, 0.24]；freshness age 0.05 s / revision 21；sim_only backend=`sim`；collision 无交；rate_limit 0 次） |
| 1 | `move_ee` | **ALLOW** | `OK` | `none` | 9/9 通过（delta 后目标 [0.18, 0, 0.18]） |
| 2 | — | **REJECT** | `ERR_WAM_GRIPPER_REQUIRES_SKILL` | `projection` | 夹爪直令不是可准入能力，须走 pick/place |

`fixture_sha256 = ddac8151dca3d12cfa7d18da83a27625d4edc48800fe0d438ecf0d53caf6adb8`；
`world_source = SIMULATION_GROUND_TRUTH`；证据为 `records[i].checks` 的逐项 (name, passed, observed, limit)。

## 7. 若要真跑：Blocker 清单

| # | Blocker | 量化门槛 | 现状 |
| --- | --- | --- | --- |
| B1 | 模型权重 | AW-0 无权重；DreamZero 需 14B 级显存；Wall-OSS-0.5 需 ≥48 GB VRAM | 本机 VRAM=0、15 GB RAM |
| B2 | 推理运行时 | 官方仅 CUDA 前向；FlashAttention 需 GPU 编译 | WSL2 无 CUDA |
| B3 | 观测适配器 | WAM 期望 RGB-D 视频流；本仓库只有 ground-truth WorldSnapshot + `/flexcell/camera` 桥 | 未接（本包只消费 ground truth） |
| B4 | 动作空间 | 需目标平台示范数据后训练，且 26 维 padding 到 OMX 4+1 | 无数据、无映射训练 |
| B5 | 6-DoF 朝向 | 需要腕部；OMX 只有 4 DOF | 硬件不存在 |
| B6 | 许可 | WALL-WM 为 CC BY-NC-ND（禁商用/禁演绎） | 产品链路不可用 |
| B7 | 独立评测 | 需要与 Baseline A 同协议的成功率/误差对照 | 本轮无真实推理，无法给数字 |

## 8. 诚实边界（不要过度声称）

1. **本轮没有任何真实 WAM 推理**；`ShadowWamBackend` 是固定回放，`MockWamBackend` 是故障注入器，
   `HttpWamBackend` 只是适配器骨架（单测里用 mock 的 `urlopen`，未连真实服务）。
2. 没有 WAM 成功率、没有与 Baseline 的对照、没有泛化性结论。
3. `AdmissionBridge` 是**准入门**，不是执行器：它不派发 ROS goal，也不改变 `flexcell_agent` 的路径；
   真接下游必须由 integrator 显式接线（`on_allowed` 留了钩子，默认关闭）。
4. 沙箱/接口安全的表述仍是"能力边界"级别；本包没有新增对抗性安全保证。
5. `ARCHITECTURE.md` 未定义 Backend 契约；本包复用 §3.2，不擅自扩大冻结接口。

## 9. 测试与复现

```bash
PYTHONPATH=src/flexcell python3 -m pytest src/flexcell/flexcell_wam/test -q
# 79 passed

PYTHONPATH=src/flexcell python3 scripts/wam/check_fixture.py
PYTHONPATH=src/flexcell python3 scripts/wam/shadow_admit.py
```

覆盖：契约/frame/horizon（`test_types.py`）、6-DoF→4-DoF 投影与 rpy 拒绝（`test_projection.py`）、
三后端与 HTTP 失败语义（`test_backends.py`）、三种拒绝 + ALLOW 明细（`test_bridge.py`）、
fixture hash 与"无 rclpy import"（`test_no_ros.py`）。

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

### 11.5 路由组模型作为 action-chunk proposer（Round IV）

新增 `flexcell_wam/llm_chunk_backend.py`：同一个 `WamBackend` 契约，后端是 Magpie 路由组的 `group/group`（OpenAI 兼容，`http://127.0.0.1:3425/v1`），不是世界模型。

- 真实调用实测：prompt 321 tokens / completion 476 / total **797**，延迟 **5.03 s**，返回 2 个 `eef_se3` 路点（0.22,0,0.15 → 0.22,0,0.045），provenance 含 prompt/response sha256；
- `capabilities()` 明确 `kind=llm_action_chunk`、`is_world_action_model=False`；
- 纯 Python 测试 4 个（合法 chunk、HTTP 错误、schema 错误、缺端点），全套 WAM 测试 **83 passed**；包内仍无 ROS import（live 脚本只允许函数内延迟 import）。

边界：它是“让通用模型提议路点”，没有动力学/世界模型，不得称为 WAM，也不得报告 WAM 成功率。
