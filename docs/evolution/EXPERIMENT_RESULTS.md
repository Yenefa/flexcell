# EXPERIMENT RESULTS — EvoBot 第一轮（2026-12-01）

> **状态更正**：E-C.1 的“未跑通”已被 E-C.2 与 Round II 真实运行推翻；independent_success 的判据已改为“最后一次 motion 调用 verified + task 级 object_at_zone verified”。Round II 原始证据见 scripts/round2/ 与 artifacts/round2/，汇总见 ROUND2_EXPERIMENT_DATA.md。

> 原则：只写**跑出来的**数字。没跑成的写"未完成"，不写推断。
> 全部原始证据在 `/mnt/f/flexcell-stage/setup/acceptance/sessions/week15_battery_89f5a40_*` 与 `/home/ros/evo_out/`。

## E-A. Baseline A（现有系统，静态 FSM 序列）— **已完成**

| 用例 | 结果 | 墙钟 | zone_1 误差 | zone_2 误差 |
| --- | --- | --- | --- | --- |
| happy（双物体全链） | SUCCEEDED | 29.17 s | 4.81 mm | 6.65 mm |
| recovery（注入 1 次抓取失败） | SUCCEEDED | 28.17 s | 8.17 mm | 3.51 mm |
| exhaust（持续注入） | FAILED `ERR_RECOVERY_EXHAUSTED`（类型化） | 0.31 s | — | — |
| invalid（place 到 (0.42,0)） | FAILED `ERR_SKILL_FAILED` / cause `ERR_MOTION_FAILED` | 8.49 s | — | — |
| repeat ×5 | **4/5 成功** | 27.9–29.2 s | 3.40–10.95 mm | 1.05–13.57 mm |

**Baseline A 点估计：双物体任务成功率 4/5 = 80%**（Wilson 95% CI 0.376–0.964，n=5，区间极宽）。

## E-B. 独立复核（G2 的关键一问）— **已完成**

问题是：Baseline A 自报的 `zone_a_error_m` 可信吗？
用仓库里**本来存在但不在主验收路径上**的独立裁判 `setup/92_referee.py` 重跑一次 demo，它从原始 gz 姿态流重算：

| 量 | 裁判重算 | 执行器自报 | 判定 |
| --- | --- | --- | --- |
| zone_error | 0.0025 m | 0.0025 m | CONSISTENT |
| box_rise | 0.0957 m | 0.0792 m | CONSISTENT（差异有 `rise_catchup_delta_m`=0.0165 m 解释） |

原始样本 **152 条**，`"verdict": "CONSISTENT"`，`failures: []`。

**结论（重要且对现有系统有利）**：Baseline A 的自报数值在这一次运行里与独立重算一致。
所以 G2 的缺口**不是"它撒谎"**，而是**验证与被验证在同一个代码库、同一个进程里，且不在主验收路径上**。
本轮新增的是**结构隔离**，不是拿它去纠正一个不存在的偏差。

## E-C. 新架构（Experimental C）— **部分完成，如实记录**

| 环节 | 状态 | 证据 |
| --- | --- | --- |
| 程序运行时 + 子进程沙箱 | 已实现，单测通过 | `flexcell_agent/test`（见各包 pytest 输出） |
| 能力注册表 + 参数校验 | 已实现 | `flexcell_agent/capabilities.py` |
| 独立安全层 admit/verify | 已实现，smoke 通过：observe/move_ee/pick/place/verify_at 全 ALLOW；backend=hardware → REJECT_HARDWARE_DISABLED | `flexcell_safety/` |
| 自演化闭环（诊断/提议/保留/回滚） | 已实现，**18/18 单测通过** | `flexcell_evolution/test` |
| **真仿真端到端跑通** | **已完成（1 次，见 E-C.2）** | /home/ros/evo_out/T1/episode_T1-C.json |

### E-C.1 真仿真集成到哪一步（**已被 E-C.2 推翻，仅作历史记录**）

`scripts/evo_lead/live_program_run.py` 已在在线栈上跑起：程序被生成、被沙箱执行、能力调用进入 broker、
broker 调用 `SafetyLayer.admit`。结果全部被拒：

```
REJECT_HARDWARE_DISABLED
detail: freshness: world snapshot is missing; sim_only: no world snapshot: cannot establish a simulated ground truth
```

根因：`RosBackend.snapshot()` 返回 None，安全层拿不到世界快照。
**这个拒绝本身是正确行为**（契约 I3：没有可信观测就不许动），说明 fail-closed 生效；
但它意味着 C 组**还没有任何一次真实运动**，因此：

- **不能**声称 C 组任务成功率、恢复率、安全干预率等任何数字；
- **不能**声称"自主诊断并恢复了注入故障"成立；
- 只能说：运行时、安全层、演化闭环三层的**单元级与契约级**行为已验证，端到端集成卡在一个明确的、已定位的接口缺口上。


### E-C.2 live run — 已完成（2026-12-01，runtime-engineer 补记）

命令（在线栈，本脚本不启停栈）：

    source setup/104_mainline_env.sh && python3 scripts/evo_lead/live_program_run.py \
      --task-id T1 --arm C --instruction "put target_box_a into zone_1" \
      --out /home/ros/evo_out/T1

最终代码下的实测结果（episode_T1-C.json）：

| 量 | 实测值 |
| --- | --- |
| program outcome | COMPLETED |
| independent_success（driver 按每步 accepted+executed+verified 判定） | true |
| 能力调用 | 4：observe / pick / place / verify_at，全部 safety_code=OK |
| motion calls | 2（pick、place） |
| rejected calls | 0 |
| 墙钟 | 14.048 s |
| 证据 | /home/ros/evo_out/T1/episode_T1-C.json；技能证据 ID 例如 target_box_a-23145c55（pick）、target_box_a-d7646dda（place） |

第一次运行曾全部被 REJECT_HARDWARE_DISABLED 拒绝：freshness: world snapshot is missing;
sim_only: no world snapshot: cannot establish a simulated ground truth。这是安全层正确的
fail-closed。修复的是数据通道，不是阈值，也不是绕过裁决：

1. RosBackend._client 改用 rclpy.action.ActionClient（原 node.create_client 建的是服务客户端）；
2. RosBackend.snapshot() 在首次/TTL 过期时主动发 /observe 取真实 WorldState 并缓存，
   连带把 WorldState.robot 转成 RobotSnapshot；
3. 样本年龄用服务端报告的 pose_age_s，只在两个时钟 plausibly 一致时才采信 header stamp
   （Gazebo sim time 与本机 system time 相差 years，直接相减会伪造成 stale）；
4. 每个改变世界的能力成功后由 adapter 再采一次 ground-truth 快照供 verify() 使用，
   技能自报的 SUCCESS 不进入裁决。

诚实限制：

- 这是 1 次成功运行，不足以给出 C 组成功率/恢复率/安全干预率的统计估计；没有做 A/B/C 配对对照。
- 未注入故障，因此真机上的诊断到恢复闭环未被验证；重试/诊断分支只在 FakeBackend 单测中覆盖。
- Episode JSON 的 verified_postconditions 仍为空，是 driver 复制字段时未搬运 verified_postcondition；
  逐调用的裁决仍在 CallRecord.verification 中，且上表四次调用均 verified=true、safety_code=OK。
- 程序运行时是能力边界（阻止生成的代码接触 ROS/文件/网络），不是对抗性安全边界；
  真正隔离需要 gVisor/wasm/容器。

## E-D. 未做的实验（明确列出）


1. A/B/C 三组配对对照（需要 E-C.1 打通）。
2. 故障注入下的诊断-恢复-独立验证闭环（同上）。
3. 长链条/位置变化/超时/通信异常等任务族。
4. WALL-API 后端（无凭据；且调研判定 OMX 与本机均不兼容，见 RELATED_WORK.md §5）。
   **本轮没有任何 Mock VLA 推理被当成真实 VLA 实验。**
