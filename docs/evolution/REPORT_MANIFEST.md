# EvoBot 演化报告包 — 清单

- 生成时间： 2026-12-01T23:12:40+08:00
- 仓库分支： evolution/embodied-coding-agent
- 提交历史：
b018fc8 docs(evolution): record live Gazebo run and final test totals
c8a7099 feat(evolution): live Gazebo run of authored control-flow program; RosBackend action client fix
c87f2e8 test(safety): complete 144-case suite and post-audit robustness fixes
27d9121 docs(evolution): add prior-art audit with retracted-claim ledger
d86e7df feat(evolution): embodied program runtime, independent safety layer and evolution loop
89f5a40 feat: reject a declared false attachment during the carry

## 包内内容
- reports/ — docs/evolution/ 全部报告（审计/架构/相关工作/前作审计/基准协议/实验/安全/最终报告/演化日志/来源台账）
- evidence/week15_170438 — Baseline A 功能窗口原始输出（GATE ALL PASS）
- evidence/week15_170926 — Baseline A 5 次重复窗口原始输出（4/5）
- evidence/live_T1 — 新架构真仿真运行 episode 与 summary

## 关键数字（可追溯）
- Baseline A 双物体成功率 4/5；落点 3.40–13.57 mm；单任务 27.9–29.2 s
- 独立裁判 92_referee：zone_error 0.0025 m 自报与重算一致，152 样本，CONSISTENT
- 新架构 live T1：COMPLETED / independent_success=true / 4 calls / 2 motion / 0 rejected / 14.048 s
- 单测：agent 142 + safety 144 + evolution 18 = 304 passed
- 判定：CONDITIONAL GO（注入故障恢复闭环与 A/B/C 配对对照尚未完成）

## 复现命令
source setup/104_mainline_env.sh && ./setup/flexcell start
bash setup/61_w15_acceptance.sh all && bash setup/61_w15_acceptance.sh repeat
python3 scripts/evo_lead/live_program_run.py --task-id T1 --arm C --instruction "put target_box_a into zone_1" --out /home/ros/evo_out/T1
