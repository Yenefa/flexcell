# ROUND3_T2 — T2 链式 step-scoped 执行（只数据与失败原因，不写结论）

> Round III 任务 1。真实仿真，串行，一次一个 trial；未启停仿真栈、未做 git 操作、未删除任何失败样本。
> 判据未变：成功 = driver `independent_success`（P=0.060 m，SafetyLayer.verify 判）；`INVALID_INFRA` 保留但不计成功。

## 1. 本轮改了什么（两条执行缺陷，不是判据）

| # | 改动 | 位置 | 证据 |
| --- | --- | --- | --- |
| 1 | **step-scoped instruction**：第 1 步只给 `target_box_a → zone_1`，第 2 步只给 `target_box_b → zone_2`（此前两步都拿到整条链指令） | `scripts/round2/round2_trial.py::step_instruction()` + `run_chain_inprocess` | 修复后第 2 步 preflight 的 `displacement_m=0`（`W_R2WIN4/T2/B/t01`），即第 1 步没有再动 box b；修复前同位置是 79 mm（`W_R2WIN3/T2/B/t02`） |
| 2 | **两步之间回到安全中间位**：`move_ee` 到 `HOME_POSE=(0.20, 0.0, 0.25)`，经 broker → `SafetyLayer.admit()` 准入 + `SafetyLayer.verify("pose_reached")` 判定 | `run_chain_inprocess` + `_return_home()`；落盘 `step1/return_home.json` | `safety_code=OK`、`status=EXECUTED`、`pose_reached verified=true`、实测误差 6.26 mm（tolerance 20 mm）、`world_revision` 记录（t01: 232） |
| 3 | **revision 闸门接线修正**（第一轮尝试暴露的 harness 缺陷）：第 ≥2 步的 `revision_advanced` 仍以**链首** revision 为基准；回家后的 revision 只记录、不作闸门 | `run_chain_inprocess` + `preflight_chain_step.previous_revision` | `step_criteria[]` 与 `step2/preflight.json` 记录 `previous_revision=229`、`revision_after_home=232`、`revision_delta_since_home`；判据本身未放宽 |

第一次尝试（tag=`round3`，23:17–23:25）在 B 上全部 `INVALID_INFRA`，原因是第 3 条接线错误：`revision_advanced=false`（把回家后的 revision 当基准，回家到第 2 步 preflight 之间没有可观测变化，revision 不前进）。该批行保留在 `rows.jsonl`（tag=round3）供审计，未删除；修正后用 tag=`round3b` 重跑 B/C，汇总按 tag 优先级（round3 < round3b）取最新。

## 2. 结果（W_R2WIN4，seed=21，N=5，真实仿真）

| arm | n | n_valid | success | TSR | 判据分布 | 说明 |
| --- | --- | --- | --- | --- | --- | --- |
| A | 5 | 5 | 5 | 100% | CHAIN_VERIFIED=5 | `/run_demo` FSM，同窗口重跑，与 B/C 配对 |
| B | 5 | 5 | 4 | 80% | CHAIN_VERIFIED=4, CHAIN_STEP_FAILED=1 | driver 链式（in-process，一次已验证 reset），LLM author |
| C | 5 | 5 | 5 | 100% | CHAIN_VERIFIED=5 | 同 B + `flexcell_evolution` 修复闭环；`repair_class=predefined_retry`、`rounds_used=1`（首轮即成功，无需修复） |

- 成功判定：`object_at_zone` 由 SafetyLayer.verify 在每步事后快照上判定；水平误差与 `displacement_m` 逐 trial 落在 `step_criteria[]`。
- 失败样本：B 的 1 个 trial 保留（`T2__s21__t01`，tag=round3b），失败原因见 §3。

## 3. 失败样本的原始原因（哪一步 / 哪个错误码）

| trial | 步 | 能力 | 错误码 | pick.jsonl 原始 detail |
| --- | --- | --- | --- | --- |
| `T2__s21__t01`（B, round3b） | step 2（`target_box_b → zone_2`） | `pick` | `ERR_GRASP_FAILED`(23) | `box did not follow the lift (rise=0.028m < 0.030m); carry release requested` |

同批日志里相邻尝试的 rise 为 `-0.003 m`、`0.027 m`（阈值 0.030 m），另有 1 条 `approach failed: IK pre-check failed: NO_IK_SOLUTION for link end_effector_link`（`ERR_MOTION_FAILED`=30，对象 `target_box_a`，属另一次尝试）。即：第 2 步的抓取在“抬升跟随”判据上偶发差 1–3 mm，属物理抓取可靠性问题，与判据无关，判据未放宽。

## 4. 落盘路径

- 窗口：`artifacts/round2/W_R2WIN4/`（`progress.log`、`rows.jsonl`、`window.json`、每 trial 的 `step1/`、`step2/`、`verdict.json`、`trial.json`、`step*/return_home.json`、`step*/preflight.json`、`step*/episode_*.json`）
- 机读汇总（新文件，不覆盖旧的）：`artifacts/round2/FINAL_SUMMARY_R4.json`
- 首轮（round3）行与 round3b 行并存于同一个 `rows.jsonl`，按 `tag` 区分。

## 5. 环境与合规

- 运行时间 23:15–23:39（本地 +0800），全程串行，一次一个 trial；未启停仿真栈。
- 未出现 gz-transport `/gazebo/worlds` 超时（本栈无 `/gazebo/*` 服务，走 gz sim + ros_gz_bridge）。
- 未修改 `live_program_run.py` / `flexcell_evolution` / `flexcell_safety`；未做 git 操作；失败样本未删除、未补跑替换。
