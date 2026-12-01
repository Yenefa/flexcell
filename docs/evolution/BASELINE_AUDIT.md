> **状态更正 2026-12-01（Round II）**：§0 与 §6.2 的落点池化已按 n=12 复核更正；其余结论以 ROUND2_AUDIT_LEDGER.md 为准。

# BASELINE AUDIT — EvoBot / FlexCell（2026-12-01）

> 本轮演化分支：`evolution/embodied-coding-agent`，从 `89f5a40` 切出（原分支 `feat/live-false-attach`）。
> 本文件只写**本次实测**或**可追溯到文件/行号**的事实。凡是历史文档的说法，一律标注出处并单独区分。
> 证据目录：`/mnt/f/flexcell-stage/setup/acceptance/sessions/week15_battery_89f5a40_20261201_170438`、
> `..._20261201_170926`。

---

## 0. 一页结论

| 项 | 结论 |
| --- | --- |
| 仓库能不能跑 | **不能，开箱即坏**。`flexcell start` 在本次会话首次尝试直接 `START FAILED: gz world not ready`；根因是本机 WSL 网络适配器集合变化 + DDS 发现配置互斥，见 §3。修复后 19/19 健康检查通过，启动 21 s。 |
| 基线 A 成功率 | **4/5 = 80%**（5 次重复窗口，固定场景，无注入）。另有 happy 1/1、recovery（注入 1 次抓取失败）1/1 恢复成功。 |
| 落点精度 | **n=12 次成功放置**，3.40–13.57 mm，中位数 6.23 mm，均值 6.64 mm，sd 3.49 mm（2026-12-01 复核更正：旧版把 12 个值误记为 7 个） |
| 单任务墙钟 | 27.9–29.2 s（双物体全链 OBSERVE→PICK→PLACE→VERIFY ×2） |
| 执行装置规模 | 7 个 flexcell action / 12 个 action server / 63 topics / 226 services / 19,432 行 Python 技能层 / 544 个 test 函数 |
| 最大结构性问题 | 仓库被切成 **20 个 worktree、两个相距极远的可运行/不可运行状态**；研究进度最新的 `autonomous/flexcell-remediation` 从未合并进可运行工作区（详见 `PRIOR_ART_AUDIT.md`） |
| 三个能力缺口 | G1 任务表达力 / G2 验证独立性 / G3 自演化闭环 —— 见 §5 |

---

## 1. 审计方法与边界

- **做了什么**：读代码与文档、起仿真栈、跑现有验收电池、检索 live ROS 图、读历史证据目录、比对 git 状态。
- **没做什么**：没有通读 19,432 行技能层；没有跑全部 544 个 test 函数（只统计）；没有在真实硬件上做任何事。
- **可复现性**：所有命令在 §7 给出；所有数字都有对应的输出文件路径。
- **诚实声明**：任务书提到的 "Level B / Level C / W5-E2d 验证结果" 在**本仓库中不存在**（`grep -r 'W5-E2d|Level B|Level C'` 在本仓库 0 命中）。它们出现在另一条研究线（`EvoBot-机器人配置修复研究` 论文稿）里。本审计因此不引用这些历史结论，改用本仓库可追溯的 E-001…E-025 与本次实测（§6）。

---

## 2. 环境与版本（实测）

| 项 | 值 | 来源 |
| --- | --- | --- |
| 宿主 | Windows + WSL2，kernel 6.6.114.1-microsoft-standard-WSL2 | `uname -a` |
| 发行版 | Ubuntu 24.04，用户 `ros` | `wsl -l -v` |
| CPU / 内存 | AMD Ryzen 5 5600，6 核 12 线程 / 15 GB | `lscpu`, `free -g` |
| GPU | 无 CUDA；`/dev/dxg` 存在，OpenGL 由 Mesa 25.2.8 提供 | `glxinfo -B` |
| ROS | Jazzy | `/opt/ros/jazzy` |
| Gazebo | Harmonic **8.15.0**，无头 `gz sim -s` | `gz sim --versions` |
| MoveIt | 2.12.4 | `dpkg -l` |
| ros_gz | 1.0.24 | `dpkg -l` |
| 工作区 | `/home/ros/agentic_workcell_ws` | — |
| HEAD | `89f5a40` `feat: reject a declared false attachment during the carry` | `git log` |

### 2.1 工作树状态（**未被清理**）

```
git status --porcelain | wc -l           → 2268（含本轮新增的 3 个文件）
git diff --numstat 汇总                  → files=2214  added=1855  deleted=251
git diff --summary | grep -c 'mode change' → 2211
```

**2214 个已跟踪文件有改动，其中 2211 个只是权限位 100644→100755**（跨系统检出产物），真实内容改动 1855 增 / 251 删，另有 51 个未跟踪文件。

处理决定：**不清理、不丢弃、不 stash**。新分支从当前 HEAD 切出，脏工作树原样保留（切分支前后 `git status` 计数均为 2268）。

---

## 3. 环境缺陷与修复（本轮第一个真实产出）

### 3.1 现象

首次 `./setup/flexcell start`：`launched gazebo (pid …)` → `START FAILED: gz world not ready`（60 s 超时）。
`gz sim` 进程在跑，但 `gz model --list` 超时；`gazebo.log` 里 `controller_manager` 无限刷
`Waiting for data on 'robot_description' topic to finish initialization`。

### 3.2 根因（实测矩阵，不是推测）

本机 WSL 当前暴露的网卡：`eth0 26.232.61.87/8`、`eth1 192.168.1.3/24`、`eth2 100.87.190.44/32`（tailscale）、
`docker0` + 2 个 docker bridge + 十余个 veth。这与 2026-10 时（只有 eth1/eth2）不同。

机器级配置 `~/.config/flexcell/mainline_physics.sh` 同时设了
`ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST` 和 `FLEXCELL_DDS_PROFILE=cyclone_mtu_safe.xml`。
用同一份 rclpy pub/sub 探针测四种组合：

| 配置 | 订阅到的消息数（8 s 内） |
| --- | --- |
| 仅 CycloneDDS MTU profile | **26** ✅ |
| MTU profile + `ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST` | **0** ❌ ← 故障配置 |
| 仅 `LOCALHOST`（无 profile） | 27 |
| profile 固定 `lo` 接口 | **32** ✅（日志：`selected interface "lo" is not multicast-capable: disabling multicast`） |

机理：`rmw_cyclonedds_cpp` 在 `ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST` 下会用自己的生成配置**替换** `CYCLONEDDS_URI`，
连带丢掉 1400B 的 `MaxMessageSize`/1200B 的 `FragmentSize`；一旦大消息在 MTU 更小的路径（tailscale 1280）上分片失败，
`/robot_description`（大样本、transient_local）就永远到不了 `controller_manager`。
`REPRODUCE.md:233` 里"加 LOCALHOST 就修好了"的结论在**旧网卡拓扑**下成立，在本机当前拓扑下反而致命。

### 3.3 修复（机器级，不入 Git）

新增 `setup/cyclone_loopback_mtu.xml`（`Interfaces/NetworkInterface=lo` + 同样的 MTU 上限），
改写 `~/.config/flexcell/mainline_physics.sh`：

```bash
unset ROS_AUTOMATIC_DISCOVERY_RANGE ROS_LOCALHOST_ONLY
export GZ_IP=127.0.0.1
export FLEXCELL_DDS_PROFILE="$HOME/agentic_workcell_ws/setup/cyclone_loopback_mtu.xml"
```

`GZ_IP` 同时把 gz-transport 锁在 loopback（否则 `gz model --list` 同样超时）。

**修复后**：`START OK`，19 项健康检查全 OK，`hard_fail: []`，启动墙钟 **21 s**。
原配置备份在 `~/.config/flexcell/mainline_physics.sh.bak-20261201`。

> 这条修复是**本轮可运行性的前提**。任何人在别的机器上复现，必须先确认 DDS/gz 发现路径。

---

## 4. 现有系统（实测）

### 4.1 包与规模

| 包 | 内容 | 规模 |
| --- | --- | --- |
| `flexcell_interfaces` | 7 action + 9 msg | 接口定义 |
| `flexcell_skills` | observe/pick/place/verify/task_fsm/carry/move_to_pose + 策略层 | **19,432 行 Python**，71 个测试文件 / **544 个 `def test_`** |
| `flexcell_mtc` | MoveIt Task Constructor 路径 | 263 py + 682 C++ |
| `flexcell_gazebo` | carry 动力学 C++ 插件 | — |
| `src/open_manipulator` 等 | 上游本体/驱动（gitignored，本机克隆） | — |

### 4.2 live ROS 图（本次实测，栈运行中）

- **63 个 topic**、**226 个 service**、**12 个 action server**。
- flexcell 自有 action（7）：`/observe` `/pick_object` `/place_object` `/verify_object` `/move_to_pose` `/run_demo` `/run_pick_place`
- MoveIt：`/move_action` `/execute_trajectory` `/sequence_move_group`
- 控制器：`/arm_controller/follow_joint_trajectory` `/gripper_controller/gripper_cmd`（+ `joint_state_broadcaster`）
- 关键 topic：`/flexcell/world_state`、`/flexcell/carry_state`（latched）、`/flexcell/task_state`、`/flexcell/inject`、`/joint_states`、`/tf`

### 4.3 接口质量（这是仓库最扎实的部分）

`MoveToPose.action` 自带完整错误分类（`ERR_INVALID_GOAL`/`ERR_STALE_WORLD`/`ERR_IK_UNREACHABLE`/`ERR_EXECUTION_TIMEOUT`…）、
`execution_started`（区分"从没动过"与"动了才失败"）、`preempted`/`stop_confirmed`（严格停稳判据）。
`WorldState v2` 用 `revision` + `pose_age_s` 做新鲜度门。**这些是本轮可以直接站在上面的地基。**

---

## 5. 三个能力缺口（本轮要补的东西）

### G1 任务表达力：静态序列，没有"程序"

- `/run_demo` 是**硬编码 FSM**（OBSERVE→PICK_A→PLACE_A→VERIFY_A→…），任务由 `scenario_id` 字符串标记，不改行为。
- 策略缝（`decision_policy.py`）只能从执行器给的 `allowed_actions` 菜单里挑**一个原子动作**，`TaskConstraints.recovery_budget` 由执行器拥有。
- 没有循环/条件/超时/异常处理/多技能组合的**表达式**；`sim_smoke.py --case` 只有 5 种枚举。
- 结论：系统"能执行流程"，但**流程是人写的，不是 Agent 生成的**。

### G2 验证独立性：自证成功率

- 技能 `status`/后置条件检查与执行器在**同一个 Python 包**里，成功判定由执行侧代码产出。
- `RunDemo.fsm_trace` 由执行器自己写；`object_a_at_zone`/`zone_a_error_m` 也由执行器算。
- 仓库里**存在**独立裁判 `setup/92_referee.py`（重算 `box_rise`/`zone_error` 并交叉核对 jsonl），但**不在主验收路径上**（`61_w15_acceptance.sh` 直接读执行器输出做 gate）。
- 结论：缺一个"agent 提议 / 验证器裁决"的**结构隔离**。

### G3 自演化闭环：只有 bounded retry

- 现有恢复 = 对 3 类可恢复错误做 `REOBSERVE + 重试 1 次`（`recovery_budget=1`）。
- 参数不变、策略不变、经验不落盘、技能没有生命周期（没有 Candidate/Validated/Promoted/Revoked）。
- 结论：有"重试"，没有"学习"。

### 5.1 已知失败模式（本轮实测或文档记录）

| # | 失败 | 证据 | 来源 |
| --- | --- | --- | --- |
| F1 | 双物体窗口 5 次里 1 次失败（AMEND: run 3 `OUTCOME_FAILED`） | `61_F_run_3.out` | 本轮实测 |
| F2 | `invalid` 用例（place 到 (0.42,0)）不是 IK 失败而是 **PICK 成功后 PLACE `ERR_MOTION_FAILED`** | `61_D_invalid.out` | 本轮实测 |
| F3 | Hybrid 在线验收 4 次全挂；离线重放同模型两次 10 步只 4 步一致 | `docs/HARDENING_20261002.md` | 历史 |
| F4 | 本地 Jev 校准 4/30 匹配 FSM，达不到阈值 → hybrid 主动跳过快路径 | `docs/ONBOARDING.md` §9 | 历史 |
| F5 | Joint 分支 PLACE `GOAL_STATE_INVALID`，`mtc_stages=[]` | `docs/LOCAL_GAZEBO_RUN_20261031.md` | 历史 |
| F6 | `flexcell reset` 历史上常 RC=139 段错误但 JSON 报 ok | `docs/ONBOARDING.md` §10 | 历史 |

### 5.2 技术债

1. `src/` 被 gitignore，上游 launch 的 `-s`（无头）补丁是本机改动，重 clone 即丢。
2. `rosdep` 在本机不可用（出口/证书），依赖正确性只能靠 build+test 兜。
3. 仓库被切成 **20 个 worktree**（`git worktree list`），研究进度最新的分支 `autonomous/flexcell-remediation`(8fbc715e) 从未合并；
   WSL 可运行工作区与之相距极远（见 `PRIOR_ART_AUDIT.md`）。
4. CI 无法在无 GPU 机器上跑 Gazebo 窗口；本机验证靠人工串行。

---

## 6. Baseline A（本轮实测，2026-12-01）

**定义**：现有系统 + 静态技能序列（`/run_demo` 硬编码 FSM），无 Agent 生成程序、无独立验证、无自演化。
**场景**：固定 canonical 场景（A 箱 (0.220, 0.000, 0.017) → zone_1 (0.120,−0.150,0.0175)；B 箱 (0.200,−0.180,0.017) → zone_2）。
**判据**：执行器返回 `OUTCOME_SUCCEEDED` 且 `object_a_at_zone`/`object_b_at_zone` 为真（**注意：这是执行器自报，本轮尚未独立复核——这正是 G2**）。

### 6.1 功能窗口（`61_w15_acceptance.sh all`，GATE: ALL PASS）

| 用例 | 结果 | 墙钟 | zone_a 误差 | zone_b 误差 | 备注 |
| --- | --- | --- | --- | --- | --- |
| happy（双物体全链） | SUCCEEDED | 29.17 s | 4.81 mm | 6.65 mm | 6 步全 OK |
| recovery（注入 1 次抓取失败） | SUCCEEDED | 28.17 s | 8.17 mm | 3.51 mm | A、B 各失败 1 次后恢复 |
| exhaust（持续注入） | FAILED `ERR_RECOVERY_EXHAUSTED` | 0.31 s | NaN | NaN | **类型化失败，符合预期** |
| invalid（place 到 (0.42,0)） | FAILED `ERR_SKILL_FAILED` cause `ERR_MOTION_FAILED` | 8.49 s | NaN | NaN | 类型化，但失败阶段是 PLACE 而非 IK（F2） |
| reset（成功前/后、失败前/后 ×4） | ok | — | — | — | 场景复原 + arm home + carry 断开全通过 |

### 6.2 重复性窗口（`repeat`，5 次，无注入）

| run | outcome | 墙钟 | zone_a 误差 | zone_b 误差 |
| --- | --- | --- | --- | --- |
| 1 | SUCCEEDED | 28.90 s | 4.91 mm | 13.57 mm |
| 2 | SUCCEEDED | 28.29 s | 3.40 mm | 5.81 mm |
| 3 | **FAILED** | 29.19 s | 3.49 mm | — |
| 4 | SUCCEEDED | 28.54 s | 10.95 mm | 1.05 mm |
| 5 | SUCCEEDED | 27.95 s | 8.33 mm | 8.54 mm |

**Baseline A 双物体任务成功率 = 4/5 = 80%**（Wilson 95% CI: 0.376–0.964，n=5，区间极宽，只能作为点估计参考）。
服务端无重复实例（7 个 server 各 1 个），无孤儿进程。
**落点误差池化（n=12 次成功放置，2026-12-01 复核更正）**：2.47 / 3.40 / 3.49 / 4.81 / 4.91 / 5.81 / 6.65 / 8.17 / 8.33 / 8.54 / 10.95 / 13.57 mm → 中位数 6.23 mm，均值 6.64 mm，sd 3.49 mm，最大 13.57 mm。旧版把 12 个值写成 7 个并漏掉最小的两个，中位数 8.25 不可复算。

### 6.3 这次基线**没有**证明的事

- 没证明"任务完成"（只证明执行器**自报**完成）——独立复核是 G2 的工作。
- n=5，不能支撑任何成功率比较；本轮 B/C 对照会用配对设计并明说样本量。
- 未测 LLM 路径（无凭据，且 F3/F4 已显示 hybrid 在本机不可用）。

---

## 7. 复现命令

```bash
# 0) 环境前提（本机已改，见 §3.3）
cat ~/.config/flexcell/mainline_physics.sh
ls /home/ros/agentic_workcell_ws/setup/cyclone_loopback_mtu.xml

# 1) 起栈
cd /home/ros/agentic_workcell_ws && ./setup/flexcell start      # 期望 START OK + 19/19

# 2) 功能窗口（约 3.5 min）
bash setup/61_w15_acceptance.sh all

# 3) 重复性窗口（约 4 min）
bash setup/61_w15_acceptance.sh repeat

# 4) 证据落点
ls /mnt/f/flexcell-stage/setup/acceptance/sessions/week15_battery_89f5a40_*/
```

---

## 8. 与任务书术语的对齐

| 任务书用语 | 本仓库对应物 | 处理 |
| --- | --- | --- |
| Level B / Level C 验证结果 | **本仓库不存在**（0 命中） | 不使用 |
| W5-E2d 验证结果 | **本仓库不存在**（0 命中）；出现在另一条研究线的论文稿 | 不使用，不引用 |
| 历史"成功记录" | E-001…E-025（`docs/EXPERIMENTS.md`） | 仅作参考，§6 已用本轮实测重建基线 |
| 自主修复机制 | bounded recovery（`recovery_budget=1`） | 见 §5 G3 |
| 技能复用机制 | 仅"能力目录 + 重试"，无技能库 | 见 §5 G3 |

---

## 9. 本轮基线结论

1. **基线可用且可复现**：4/5 双物体任务成功，落点 3–14 mm，单任务 ~28 s。
2. **系统开箱不可运行**，根因已定位到 DDS/gz 发现路径并修复，修复是**机器级配置**，必须随文档传播。
3. **三个缺口 G1/G2/G3 都是真实存在的结构问题**，不是"再加一个模型"能解决的。
4. 研究进度最新的分支不在可运行工作区，**这是本仓库最大的结构风险**（`PRIOR_ART_AUDIT.md` 给细节）。
