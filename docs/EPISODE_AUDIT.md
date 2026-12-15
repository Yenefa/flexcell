# 执行记录对账：重放决策，也检查动作之后发生了什么

从仓库根目录运行。只读历史记录，使用 Python 3.10+ 标准库，不连接 ROS、Gazebo、模型或机械臂。

```bash
export PYTHONPATH="$PWD/src/flexcell/flexcell_skills"
sample=setup/acceptance/m3_deepseek_20261001/confirmed_release_s1/episodes
python3 setup/93_replay.py --audit "$sample/week1_demo_v1_week1_demo_v1-e00aee26.json"
python3 setup/93_replay.py --audit --json "$sample"
```

这份历史记录中，第 6 步从第 5 步的观察取输入，抓 B 失败，错误码 23。第 8 步用的是第 7 步的观察。
两次输入的世界版本号都是 5，但仿真时间戳从 2421.870 秒变成 2432.145 秒。第 10 步是 VERIFY，
终态自报误差 7.921521 mm，记录的容差为 60 mm。可以说**重试使用了重新观察后的输入**。
不能据此说抓点变了、视觉识别生效、模型独自完成了每一步，或重新仿真也会成功。

## 三个互相独立的结果

| 字段 | 回答的问题 |
|---|---|
| `chain` | 记录能否按当前 TaskFsmServer 的输入、执行、下一步历史和终态规则对上？ |
| `terminal` | 当时记下的是核验通过、跳过核验、失败还是取消？失败和取消也能有一致的证据。 |
| `replay.status` | 当前同版本 FSM/FSM+resume 是否产生完全相同的决策？非本地策略显示 `NOT_RUN`。 |

`--audit` 直接检查目录下的 `*.json`，不递归。按原始字节输出 SHA-256，检查重复 run_id 和终态 evidence_id。
退出码 0 表示所请求的检查都通过，1 表示损坏、决策漂移或缺少强制要求的重放，2 表示参数错误或目录无候选。
加 `--require-replay` 后，模型等不能离线复现的记录也会退出 1。默认不加 `--audit` 时仍是策略输入比较，
不做几何或执行核验；空文件、空步骤、未结束步骤、未知顶层版本不会获得空集 PASS。
`--policy MOD:CLS` 会导入用户指定的 Python 代码，只用于明确选择的可信策略，不与 `--audit` 同用。

## 检查内容

- 读取顶层 JSON 与内嵌 canonical world 时拒绝重复键、非有限数和错误版本。检查连续序号、目标与限制恒定、动作/来源、回执 ID、预算、门禁计数。
- 从已完成动作重建整段 history 前缀，逐字段核对；`False` 不是整数 `0`。普通 OBSERVE 失败在历史中是 255/-1，原始失败码仍可见。复核失败后的特殊 OBSERVE 沿用执行器的旧世界和错误处理规则。WAIT 不产生历史项。
- 只有成功 OBSERVE 替换世界；PICK/PLACE 只能改执行器拥有的携带状态和已释放目标的位置。检验已用观察的序号、时间戳、结果和下一条 history 索引，不以世界版本号单调增加为前提。
- 成功终态需有对应目标的 VERIFY、真值标志和容差内的有限非负测量；显式跳过验收单列为 `PLACED_WITHOUT_VERIFICATION`。
- `warnings` 单列缺失的旧元数据，以及不满足重试前置条件或仍处于携带状态时就尝试验证的历史动作。记录完整不代表策略正确。
- 运行中的 EpisodeRecorder 每次新事件后刷新快照；早期快照不再漏掉之后的动作或终态，调用方修改旧字典不能回写记录。中断提案保留为可选 `incomplete_step`，不伪造成已完成动作。

## 两个对照

```bash
# 60 份归档全部可对账。其中 20 份 FSM 的 163 步完全一致，40 份混合策略未重放。
python3 setup/93_replay.py --audit --json setup/acceptance/e021_native_recovery_20261024/episodes

# 预期退出 1：S4 的 ABORT 解释文字变化。仍保留原来的严格失败，不把文字漂移算成正式通过。
python3 setup/93_replay.py --audit setup/acceptance/m3_online_v2_20260930/fsm_s3_s4/episodes/pick_place_v1_pick_place_v1-16d5aa87.json

# 标准库回归
python3 src/flexcell/flexcell_skills/test/test_episode_snapshots.py
python3 src/flexcell/flexcell_skills/test/test_episode_audit.py
```

`EpisodeSchemaVersion=1` 是文件格式，不能和基准协议的 v1/v2 混淆。E-011 属于旧协议；
它的 80 份 FSM 决策都可以重放，但用当前执行规则校对，63 份的重复 PICK 次数不符，
另 17 份的成功终态未确认目标。此处按首个不一致处计数，**不改写历史证据，也不计入 v2**。
模型输入 fixture 和合成空步骤样例不属于执行记录。

源文件哈希只能与另存的可信摘要比对，不能证明来源。旧记录没保存独立测量坐标时，`reported_error_m`
仅表示终态自报值，不能仅凭它复算距离。新代码会改变运行指纹；线上资格需要重新验证。

## 95 号批次报告：不让缺失行抬高成功率

完整批次和指定目录的含义不同。新批次需一起保存 `<批次>.jsonl`、
`batch_plans/<批次>.json` 和所有同名原生记录。运行 `python3 setup/95_metrics_report.py --batch <批次>.jsonl --require-plan`。
它从协议重建场景顺序、种子和槽位，核对计划哈希、记录哈希、终态回执、运行指纹、策略、标签与动作历史。
S4 要同时满足批次标签、指定目标和放置坐标、实际 PLACE 失败；计划内的 hybrid 组还从每一步重算路由统计。
这是**文件之间的一致性检查**。计划不是时间戳签名，不能靠它证明归档没被整套替换、随机种子实际用于物理扰动、
或者某个后端当前仍可用。基线准入仍由 94 号流程负责。

```bash
export PYTHONPATH="$PWD/src/flexcell/flexcell_skills"

# 旧记录按显式目录重定位。整批 5 条都有记录；3/5 是当时的执行结果，不是模型重现率。
# 没有固定后端重放，预期 REPORT: INCOMPLETE，退出 1。
p=setup/acceptance/m3_deepseek_20261001/confirmed_release_s1
python3 setup/95_metrics_report.py --store "$p/episodes" --batch "$p/batch_original.jsonl"

# 原始批次第 3 行是客户端超时，没有对应执行记录。预期退出 1，
# 可预览 2 条，整批不生成成功率、置信区间或延迟分位数。
p=setup/acceptance/m3_online_v2_20260930/fsm_s3_s4
python3 setup/95_metrics_report.py --store "$p/episodes" --batch "$p/batch_original.jsonl"

python3 src/flexcell/flexcell_skills/test/test_episode_batch.py
```

- 一次真实失败计入分母；`HARNESS_ERROR`、行数不足、重复身份、同一槽位重复、散列或终态不符、
  内容损坏则整批 `scores withheld`。完整的执行失败也可以有完全一致的 FSM 重放。
- 历史汇总没有计划时只能做描述；`--require-plan` 禁止这种降级。只指定 `--store` 看到的是人为选择的文件集合，
  不保证筛选前的批次完整。不要用它绕过缺失行。旧汇总不再跨目录跟随任意绝对路径。
- 冻结模型的输入样例单列，不算机器人执行。仅接受同一冻结身份、文件哈希和逐步决策匹配的重放来源；
  反事实结果不能充当同模型重放。安全拒绝单列，不把没有可重放样本的集合判成通过。
- 95 的退出码：0 表示报告完整性通过，不表示每次任务成功；1 为失败或不完整；2 为没有可读候选或参数错误。
  自测中的计划是包裹历史记录的临时测试夹具，不是新执行批次。
