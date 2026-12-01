# RELATED WORK — EvoBot（flexcell）四条研究线的证据核查版

> 文档性质：调研/对照，不改动机器人与仿真代码。  
> 核查时间：2026-12-01（当日在线核查完成）。  
> 核查人：Research Analyst（EvoBot evolution mission）。  
> 证据规则：每条断言附可点击链接；凡未取得一手页面者一律标注 **未核实**，并在 §6 集中列出；
> 不以"业界众所周知"替代证据。与 EvoBot 现状相关的判断引用仓库内一手文档：
> [ARCHITECTURE.md](../ARCHITECTURE.md)、[HYBRID_BATCH_GATE_20261007.md](../HYBRID_BATCH_GATE_20261007.md)、
> [Q8_PILOT_20261005.md](../Q8_PILOT_20261005.md)、[ROS_MCP.md](../ROS_MCP.md)、
> [BACKEND_ADMISSION_20261027.md](../BACKEND_ADMISSION_20261027.md)、[ROADMAP.md](../ROADMAP.md)。

---

## 1. 方法与可信度分级

### 1.1 分级定义

| 级别 | 定义 | 判定门槛（本文实际执行） |
| --- | --- | --- |
| **A** | 官方一手可核实 | 我本人抓取到该作品的官方页面并读到标题/作者/日期/许可等字段：arXiv abs 页、官方项目页、官方 GitHub 仓库 API、官方产品站。二手站点的复述不算 A。 |
| **B** | 二手转述 | 内容来自第三方仓库、比赛工程或聚合元数据（OpenAlex/搜索索引），且无法在一手页面复核该细节。B 级只用于"存在性/工程细节旁证"，不作为性能结论依据。 |
| **C** | 未核实 / 传闻 | 命名系统在 arXiv 标题、arXiv 全字段、OpenAlex、GitHub、官方站点中均未定位到，或仅有间接指涉。**不描述为存在**。 |

### 1.2 本次核查的技术手段与限制（透明记录）

| 手段 | 结果 |
| --- | --- |
| web_search 工具 | **不可用**：返回 HTTP 401（API key 无效）。全部检索改用下列替代路径。 |
| arXiv 检索页 arxiv.org/search（title / all 两种 searchtype） | 可用，用于系统性地"证伪"命名系统是否存在。 |
| arXiv abs 页抓取 | 可用，逐条取标题、作者、提交日期、CC 许可、项目页外链。 |
| OpenAlex API（select= 精简字段） | 可用，用于定位候选标题与 DOI；其元数据仅作线索，结论回到一手页确认。 |
| GitHub REST API（repos / search / contents / readme） | 可用，取仓库许可（SPDX）、星数、README 原文。 |
| huggingface.co 与 raw.githubusercontent.com | **被网络阻断**（fetch failed）；HF 权重卡/许可未能一手核实（见 C11）。 |
| Bing 中文站（cn.bing.com） | 可抓取但对引号短语检索质量差（返回词典类噪声），**未作为任何结论的依据**。 |

> 口径：A 级条目是"我读到的官方页面"，不是"我记住的事实"。若 arXiv 页未给出 CC 许可，许可列写
> "未核实（arXiv 页未见 CC 链接）"，不臆测为 Apache/MIT。

### 1.3 分级统计（本文实际引用）

计数规则：按"唯一来源条目"计，表格中一行算一条；同一作品的论文页与代码仓库不重复计数（以论文页为准）。

| 等级 | 条目数 | 说明 |
| --- | --- | --- |
| A | **49** | 表格内 43 条外部作品（arXiv abs 页 / 官方项目页 / 官方 GitHub 仓库）+ 6 篇 EvoBot 仓库内一手文档（ARCHITECTURE、HYBRID_BATCH_GATE、Q8_PILOT、ROS_MCP、BACKEND_ADMISSION、ROADMAP） |
| B | **3** | ①Natural-Language Agent Harnesses（仅经 OpenAlex 元数据定位）；②第三方比赛工程 bright2026-x2robot-harness（WALL MaaS 协议细节）；③第三方 DreamZero 微调样例（14B 规模旁证） |
| C | **11** | §6 的 C1–C11；其中作为"命名系统"直接嵌入表格的是 6 个（The Harness、WALL-API-1.0、XR Harness、RAP、Reallm、Failsafe） |

---
## 2. 逐条技术档案

### 2.1 研究线一：Embodied Coding Agent（代码即策略）

#### 2.1.1 总表

| 作品（核实标题） | 作者 / 机构 | 时间 | 官方链接 | 许可 | 等级 |
| --- | --- | --- | --- | --- | --- |
| Code as Policies: Language Model Programs for Embodied Control | Jacky Liang, Wenlong Huang, Fei Xia, Peng Xu, Karol Hausman, Brian Ichter, Pete Florence, Andy Zeng（Google Research） | v1 2022-09，v4 2023-05-25 | [arXiv:2209.07753](https://arxiv.org/abs/2209.07753) · [项目页](https://code-as-policies.github.io) | 未核实（arXiv 页未见 CC 链接） | A |
| ProgPrompt: Generating Situated Robot Task Plans using Large Language Models | Ishika Singh, Valts Blukis, Arsalan Mousavian, Ankit Goyal, Danfei Xu, Jonathan Tremblay, Dieter Fox 等 | v1 2022-09-22 | [arXiv:2209.11302](https://arxiv.org/abs/2209.11302) · [项目页](http://progprompt.github.io) | 未核实 | A |
| VoxPoser: Composable 3D Value Maps for Robotic Manipulation with Language Models | Wenlong Huang, Chen Wang, Ruohan Zhang, Yunzhu Li, Jiajun Wu, Li Fei-Fei（Stanford） | v1 2023-07，v2 2023-11-02 | [arXiv:2307.05973](https://arxiv.org/abs/2307.05973) · [项目页](https://voxposer.github.io) | 未核实 | A |
| Do As I Can, Not As I Say: Grounding Language in Robotic Affordances（SayCan） | Michael Ahn, Anthony Brohan, Noah Brown, Yevgen Chebotar 等（Google Robotics） | v1 2022-04，v2 2022-08-16 | [arXiv:2204.01691](https://arxiv.org/abs/2204.01691) · [项目页](https://say-can.github.io/) | 未核实 | A |
| Text2Motion: From Natural Language Instructions to Feasible Plans | Kevin Lin, Christopher Agia, Toki Migimatsu, Marco Pavone, Jeannette Bohg（Stanford） | 2023-03 | [arXiv:2303.12153](https://arxiv.org/abs/2303.12153) | 未核实 | A |
| LLM+P: Empowering Large Language Models with Optimal Planning Proficiency | Bo Liu, Yuqian Jiang, Xiaohan Zhang, Qiang Liu, Shiqi Zhang, Joydeep Biswas, Peter Stone | v1 2023-04，v3 2023-09-27 | [arXiv:2304.11477](https://arxiv.org/abs/2304.11477) · [代码](https://github.com/Cranial-XIX/llm-pddl) | **CC BY** | A |
| RoboGen: Towards Unleashing Infinite Data for Automated Robot Learning via Generative Simulation | Yufei Wang, Zhou Xian, Feng Chen, Tsun-Hsuan Wang, Yian Wang 等 | v1 2023-11 | [arXiv:2311.01455](https://arxiv.org/abs/2311.01455) | 未核实 | A |
| RoboCodeX: Multimodal Code Generation for Robotic Behavior Synthesis | Yao Mu, Junting Chen, Qinglong Zhang, Shoufa Chen 等 | 2024-02 | [arXiv:2402.16117](https://arxiv.org/abs/2402.16117) | 未核实 | A |
| Creative Robot Tool Use with Large Language Models（外部常称 RoboTool，**昵称未核实**，见 C7） | Mengdi Xu, Peide Huang, Wenhao Yu, Shiqi Liu 等 | 2023-10 | [arXiv:2310.13065](https://arxiv.org/abs/2310.13065) | 未核实 | A |
| Harness^2: Recursive Agent Harnessing for an Open World | Ruiyao Xu, Yanfei Chen, Zhongying CuiZhu, Bhavana Dalvi Mishra 等 | 2026-10 | [arXiv:2610.14224](https://arxiv.org/abs/2610.14224) | **CC BY** | A |
| Agentic Harness Engineering: Observability-Driven Automatic Evolution of Coding-Agent Harnesses | Jiahang Lin, Shichun Liu, Chengjun Pan, Lizhi Lin, Shihan Dou 等 | 2026-04 | [arXiv:2604.25850](https://arxiv.org/abs/2604.25850) | 未核实 | A |
| Harness²: Building Robotic Harnesses with a VLM Harness for Fine-Grained Manipulation | Zekai Li, Jiayi Yu, Jinlu Zhang, Leyao Wei, Xinze Liu 等 | 2026-11 | [arXiv:2611.41846](https://arxiv.org/abs/2611.41846) | **CC BY** | A |
| Natural-Language Agent Harnesses | Linyue Pan, Lexiao Zou, Shuo Guo | 2026-03 | [DOI:10.48550/arxiv.2603.25723](https://doi.org/10.48550/arxiv.2603.25723) | 未核实 | B（仅经 OpenAlex 元数据定位） |
| **"The Harness: One Agent Harness for Anything that Acts"** | — | — | 见 C1 | — | **C（未核实）** |

#### 2.1.2 机制说明（每条 3–8 行）

**Code as Policies（2209.07753）**
- 机制：把"写代码的 LLM"当作策略网络，用自然语言指令 + 少量示例**直接生成可执行的 Python 策略代码**，而不是生成动作序列。
- 关键点：生成物里可调用感知 API 与控制原语，并写条件/循环，因此获得组合性与可读性；论文展示了分层代码生成与"用语言反馈迭代修代码"的用法。
- 能做：在给定 API 文档与示例的前提下，把开放式指令编译成可复现的脚本化策略。
- 不能做：依赖手写 API 语义；无执行反馈闭环时无物理可行性保证；**代码执行安全不在论文范围内**（执行环境被视为受控）。
- 对 EvoBot 的意义：EvoBot 的"确定性 action 菜单 + 类型化 Decision"正是其缺失安全边界那一层的反面——有安全边界，但没有代码级组合性。

**ProgPrompt（2209.11302）**
- 机制：把提示词组织成"伪 Python 程序"（import 语句、函数签名、assert 式后置条件），并把当前场景对象列表**就位化**写进提示。
- 能做：提升 LLM 对场景对象与前置条件的接地能力；无需训练。
- 不能做：计划是一次性文本，不含运行时反馈，也没有物理可行性检查。

**VoxPoser（2307.05973）**
- 机制：LLM 不直接输出动作，而是生成 **3D 体素价值图/约束图**（affordance / avoidance），再由采样式运动规划器在图上求解轨迹。
- 能做：把语言语义转成连续空间的可组合约束，零样本操作新物体。
- 不能做：需要可靠开环视觉接地与标定；闭环重规划代价高；**不提供任务级成功验证**。

**SayCan（2204.01691）**
- 机制："LLM 说能做" × "价值函数说当前确实可做" 的乘积打分，逐步选技能（I can, not as I say）。
- 能做：把长程指令分解到固定技能库，并用地基可行性抑制幻觉步骤。
- 不能做：技能库固定；无法生成新技能；长程误差累积。

**Text2Motion（2303.12153） / LLM+P（2304.11477）**
- 机制：LLM 产出任务级序列或 PDDL 问题，再交给经典规划/几何可行性检查（Text2Motion 用技能序列 + 运动可行性；LLM+P 用 PDDL 求解器保证最优性）。
- 能做：符号/几何可行性上有硬保证，可解释、可复现。
- 不能做：需要人工给领域模型（PDDL domain / 技能前后置条件）；符号抽象与感知之间仍需人工桥接。

**RoboGen（2311.01455） / RoboCodeX（2402.16117）**
- 机制：RoboGen 用 LLM 在生成式仿真里持续提出任务、生成奖励代码并训练技能；RoboCodeX 做多模态代码生成，把行为合成拆成面向对象的子任务并用树搜索选代码。
- 能做：技能/数据自动化生产，缓解示范数据稀缺。
- 不能做：RoboGen 主要停在仿真；RoboCodeX 依赖结构化对象表示与仿真验证。

**Creative Robot Tool Use with LLMs（2310.13065）**
- 机制：让 LLM 生成"使用工具"的操作代码（含工具选择与参数），在多个工具使用任务上做验证。
- 注意：外部资料常以 RoboTool 指代该文；本文**未核实该昵称**（C7），因此只按论文标题引用。

**Harness 系（2610.14224 / 2604.25850 / 2611.41846 / 2603.25723）**
- 共同前提（2610.14224 摘要要点）：LLM agent 的能力不仅取决于底层模型，也取决于其**执行 harness**。
- Harness^2（2610.14224）：把 harness 的**递归自我改进**形式化为开放世界下的 RSI 问题，处理异构可编辑动作空间与轨迹数据量爆炸两类挑战。
- Agentic Harness Engineering（2604.25850）：以**可观测性驱动**的方式自动演化编码 agent harness。
- Harness²（2611.41846）：机器人侧 harness——VLM agent 通过改写 prompt/程序/技能库攻克精细操作（毫米级对位与稳定接触）。
- **对 EvoBot 的直接映射**：TaskFsmServer + 确定性 gate + routing audit + batch audit + episode JSON 就是一套 harness，且已经做过一次 harness 缺陷修复（[HYBRID_BATCH_GATE](../HYBRID_BATCH_GATE_20261007.md)：fast 提议缺失仍可通过路由审计）。这是与上述文献同构但**更可审计**的工程实践。

---
### 2.2 研究线二：World Action Models（世界动作模型）

#### 2.2.1 总表

| 作品（核实标题） | 作者 / 机构 | 时间 | 官方链接 | 许可 | 等级 |
| --- | --- | --- | --- | --- | --- |
| **Agentic World Action Models（AW-0）** | Zhuoyang Liu, Dantong Niu, Botong Zhang, Boning Shao, Jing Wang, Ruijie Zheng, Yuvan Sharma, Runyu Lu, Jiaming Liu, Renrui Zhang, Roei Herzig, Yutong Bai, Ken Goldberg, Danfei Xu, Yuke Zhu, Guanzhi Wang, Linxi "Jim" Fan, Trevor Darrell | 2026-10-21 | [arXiv:2610.30136](https://arxiv.org/abs/2610.30136) · [项目页](https://agentic-wam.github.io/) | **CC BY** | A |
| **World Action Models are Zero-shot Policies（DreamZero）** | Seonghyeon Ye, Yunhao Ge, Kaiyuan Zheng, Shenyuan Gao … Yilun Du, Yevgen Chebotar, Scott Reed, Jan Kautz, Yuke Zhu, Linxi "Jim" Fan, Joel Jang（NVIDIA 等，共 43 位作者） | 2026-02-17 | [arXiv:2602.15922](https://arxiv.org/abs/2602.15922) · [项目页](https://dreamzero0.github.io/) · [代码](https://github.com/dreamzero0/dreamzero) | 论文 **CC BY**；代码仓库 **Apache-2.0** | A |
| **Cosmos Policy: Fine-Tuning Video Models for Visuomotor Control and Planning** | Moo Jin Kim, Yihuai Gao, Tsung-Yi Lin, Yen-Chen Lin, Yunhao Ge, Grace Lam, Percy Liang, Shuran Song, Ming-Yu Liu, Chelsea Finn, Jinwei Gu（NVIDIA + Stanford） | 2026-01-22 | [arXiv:2601.16163](https://arxiv.org/abs/2601.16163) | **CC BY** | A |
| **Causal World Modeling for Robot Control（LingBot-VA）** | Lin Li, Qihang Zhang, Yiming Luo, Shuai Yang, Ruilin Wang 等（RobbyAnt） | 2026-01 | [arXiv:2601.21998](https://arxiv.org/abs/2601.21998) · [项目页](https://technology.robbyant.com/lingbot-va) | **CC BY** | A |
| **Native Video-Action Pretraining for Generalizable Robot Control（LingBot-VA 2.0）** | Qihang Zhang, Lin Li, Luyao Zhang, Shuai Yang … Nan Xue, Xing Zhu, Yujun Shen, Yinghao Xu | v1 2026-07-09，v2 2026-07-16 | [arXiv:2607.08639](https://arxiv.org/abs/2607.08639) | **CC BY** | A |
| **WALL-WM: Carving World Action Modeling at the Event Joints** | Shalfun Li, Victor Yao, Charles Yang, Truth Qu, Regis Cheng, Ryan Yu 等（X Square Robot） | v1 2026-05，v2 2026-09-06 | [arXiv:2606.01955](https://arxiv.org/abs/2606.01955) | **CC BY-NC-ND**（禁商用/禁演绎） | A |
| Genie: Generative Interactive Environments | 作者未逐位核实（标题/日期已核实） | 2024-02 | [arXiv:2402.15391](https://arxiv.org/abs/2402.15391) | 未核实 | A（存在性） |
| Mastering Diverse Domains through World Models（DreamerV3） | Danijar Hafner, Jurgis Pasukonis, Jimmy Ba, Timothy Lillicrap | 2023-01 | [arXiv:2301.04104](https://arxiv.org/abs/2301.04104) | **CC BY** | A |
| V-JEPA 2: Self-Supervised Video Models Enable Understanding, Prediction and Planning | Mido Assran, Adrien Bardes, David Fan, Quentin Garrido 等（Meta） | 2025-06 | [arXiv:2506.09985](https://arxiv.org/abs/2506.09985) | **CC BY** | A |

#### 2.2.2 机制说明

**AW-0（2610.30136）— 研究线二的旗舰对照**
- 机制：把 **code、未来视频、机器人动作**当作三条耦合生成流，在统一 mixture-of-transformers 中联合建模；其中 **code expert 生成参数化技能例程与控制逻辑**，video/action 流负责物理预见。
- 摘要定位（原文要点）：现有 WAM 有视觉预见但**缺少可组合的技能复用**；agentic robotics 有代码规划但**缺少物理动力学接地**；AW-0 试图同时补两块。
- 能做：理论上同时拿到"代码级技能组合"与"视频级物理预见"。
- 不能做（可核实的边界）：截至核查日 GitHub 上仅见**项目网站仓库** [Agentic-WAM/agentic-wam.github.io](https://github.com/Agentic-WAM/agentic-wam.github.io)（MIT），**未发现公开的模型权重或训练代码**；规模/算力需求未公开（C9）。
- 对本项目含义：是"EvoBot 已有代码式技能 + 加一个世界模型"的最强叙事参照，但**代码不可得**，不能作为工程依赖。

**DreamZero（2602.15922）**
- 机制：在**预训练视频扩散骨干**上训练 World Action Model，联合预测未来视频与动作；摘要称相对 SOTA VLA 在新任务/新环境泛化上 **>2×** 提升，且能从异构机器人数据学到多样技能而不依赖重复示范。
- 能做：零样本策略（标题即主张 WAMs are Zero-shot Policies）；在**物理动作层面**的泛化优于以语义泛化见长的 VLA。
- 不能做：视频扩散推理成本高；需要大规模机器人数据；规模属 14B 量级（B 级旁证：[第三方微调仓库](https://github.com/aws-samples/sample-dreamzero-finetuning-on-sagemaker) 自述 14B）。
- 工程可用性：**代码开源、Apache-2.0、2787 星、2026-04 仍在更新**——四者里唯一"代码路径明确"的。

**Cosmos Policy（2601.16163）**
- 机制：不改架构，把 NVIDIA 的 **Cosmos-Predict2 视频模型单阶段后训练**成机器人策略；摘要强调"避免多阶段后训练与新架构组件"的复杂度。
- 能做：复用视频模型时空先验，流程短；同一模型兼做策略与规划。
- 不能做：需要在**目标平台**采集机器人示范数据做后训练；底座是大型视频模型，推理重。Cosmos-Predict2 的独立论文本文未定位到（C8）。

**LingBot-VA（2601.21998）→ LingBot-VA 2.0（2607.08639）**
- 机制（v1）：自回归扩散框架，把"动作→视觉动力学"的因果建模作为**独立于 VLM 预训练**的新基座，学习帧预测并据此控制。
- 机制（2.0）：提出**语义视觉-动作 tokenizer**（对齐语义与动作，而非传统重建型 VAE），从零为"具身"设计，而非改造内容生成模型。
- 能做：视频-动作原生预训练，兼顾指令跟随与动作精度。
- 不能做：仍属大型预训练模型范式；权重/许可细节本文未逐一核实。

**WALL-WM（2606.01955）**
- 机制：以"语义一致的动作事件"为原子学习单元（event-grounded VLA 预训练），把视频-动作学习从 chunk 中心化改为**事件接缝处**建模。
- **许可风险（关键）**：**CC BY-NC-ND**——禁商用、禁演绎。若 EvoBot 有商业化路径，不得把该模型/权重纳入产品链路，只能作论文对照。

**Genie / DreamerV3 / V-JEPA 2（经典世界模型参照）**
- Genie（2402.15391）：从无标注视频生成**可交互环境**，代表"世界模型即环境"路线。
- DreamerV3（2301.04104）：潜空间想象 rollout 的 model-based RL，跨域通用；状态预测与动作预测同体，但不以像素视频为输出。
- V-JEPA 2（2506.09985）：自监督视频表征 + 预测 + 规划，代表"表征空间世界模型"。
- 三者共性：世界模型服务于**决策/规划**；与 AW-0/DreamZero 的差别在于后者直接输出**动作流**并与视频联合生成。

---
### 2.3 研究线三：VLA 与混合控制

#### 2.3.1 总表

| 作品（核实标题） | 作者 / 机构 | 时间 | 官方链接 | 许可 | 等级 |
| --- | --- | --- | --- | --- | --- |
| Igniting VLMs toward the Embodied Space（WALL-OSS） | Andy Zhai, Brae Liu, Bruno Fang, Chalse Cai, Ellie Ma, Ethan Yin, Hao Wang, Hugo Zhou 等（X Square Robot） | 2025-09-15 | [arXiv:2509.11766](https://arxiv.org/abs/2509.11766) · [代码 wall-x](https://github.com/X-Square-Robot/wall-x) | 论文 **CC BY**；代码 **Apache-2.0** | A |
| Wall-OSS-0.5 Technical Report | Ryan Yu, Pushi Zhang, Starrick Liu, Brae Liu, Miracle Kang, Shalfun Li, Lights Shi, Ellie Ma 等 | v1 2026-05-29，v2 2026-05-31 | [arXiv:2605.30877](https://arxiv.org/abs/2605.30877) | 未核实（arXiv 页未见 CC 链接） | A |
| **WALL-OSS-1.0**（官方博客，非 arXiv） | X Square Robot（自变量机器人，深圳） | 2026（官方博客） | [官方博客](https://x2robot.com/blog/wall-oss-1) · [模型页](https://x2robot.com/en/models) | 未核实（博客未声明） | A（官方一手） |
| XRZero-G0: Pushing the Frontier of Dexterous Robotic Manipulation with Interfaces, Quality and Ratios | James Wang, Primo Pu, Zephyr Fung, Alex Wang, Sam Wang, Bender De 等（X Square Robot） | 2026-04-16 | [arXiv:2604.13001](https://arxiv.org/abs/2604.13001) · [代码](https://github.com/X-Square-Robot/XRZero-G0) | 论文 **CC BY**；仓库徽标标 **MIT** | A |
| Robot Context Protocol (RCP): A Runtime-Agnostic Interface for Agent-Aware Robot Control | Lambert Lee, Joshua Lau | 2025-06-13 | [arXiv:2506.11650](https://arxiv.org/abs/2506.11650) | **CC BY** | A |
| A2A Protocol（Agent2Agent） | Linux Foundation / 社区（站点） | 站点现状 2026 | [a2a-protocol.org](https://a2a-protocol.org/latest/) | 未核实 | A（存在性） |
| OpenVLA: An Open-Source Vision-Language-Action Model | Moo Jin Kim, Karl Pertsch, Siddharth Karamcheti, Ted Xiao, Ashwin Balakrishna 等 | 2024-09 | [arXiv:2406.09246](https://arxiv.org/abs/2406.09246) · [项目页](https://openvla.github.io/) | **CC BY** | A |
| π0: A Vision-Language-Action Flow Model for General Robot Control | Kevin Black, Noah Brown, Danny Driess, Adnan Esmail, Michael Equi 等（Physical Intelligence） | 2024-10（更新至 2026-01） | [arXiv:2410.24164](https://arxiv.org/abs/2410.24164) · [项目页](https://physicalintelligence.company/blog/pi0) | 未核实（arXiv 页未见 CC 链接） | A |
| GR00T N1: An Open Foundation Model for Generalist Humanoid Robots | NVIDIA: Johan Bjorck, Fernando Castañeda, Nikita Cherniadev, Xingyu 等 | 2025-03 | [arXiv:2503.14734](https://arxiv.org/abs/2503.14734) · [开发者页](https://developer.nvidia.com/isaac/gr00t) | **CC BY** | A |
| TANDEM: Task and Motion Planning with As-Needed Demonstrations for Efficient VLA Fine-tuning | Samrat Sahoo, Liang Ji, Tom Silver, Yixuan Huang | 2026-09-23 | [arXiv:2609.28314](https://arxiv.org/abs/2609.28314) | 未核实 | A |
| DATAFARM: Distribution-Aligned Task and Motion Planning for Fine-Tuning VLA Models | 作者未逐位核实（标题/日期已核实） | 2026-09-10 | [arXiv:2609.12316](https://arxiv.org/abs/2609.12316) | 未核实 | A（存在性） |
| **WALL-API-1.0**（作为正式规范名） | — | — | 见 §5 / C2 | — | **C（未核实）** |
| **XR Harness**（命名系统） | — | — | 见 C3（最接近实物：XRZero-G0） | — | **C（未核实）** |
| **Robot Agent Protocol (RAP)** | — | — | 见 C4 | — | **C（未核实）** |

#### 2.3.2 机制说明

**WALL-OSS 家族（X Square Robot）**
- 谱系（均有官方页面）：WALL-OSS（2025-09，[2509.11766](https://arxiv.org/abs/2509.11766)）→ Wall-OSS-0.5（2026-05，[2605.30877](https://arxiv.org/abs/2605.30877)）→ **WALL-OSS-1.0**（[官方博客](https://x2robot.com/blog/wall-oss-1)，标题"WALL-OSS-1.0：知深，行远"）。
- WALL-OSS-1.0 博客可核实的机制要点：从 **Qwen3.5 基座**出发，把视觉编码器、多模态投影接口与**离散动作词表**整合进共享骨干；语言/视觉语言/机器人动作在**下一 token 预测**目标下**联合预训练**（而非"VLM 预训练 + 后训练接动作"）；动作以**离散动作 token 序列**表示，声称形成"跨本体共同动作语言"。
- 博客自报指标（官方口径、非独立复现）：**312 个开放式真机任务零样本成功率 55.1%**；相对 WALL-OSS-0.5 在 14/15 个任务领先或持平，**总分 +52.5%**。
- 工程面（仓库 README 一手）：Wall-OSS-0.5 基于 **Qwen2.5-VL-3B**；预训练动作空间 **26 维**，LIBERO 的 7 维单臂动作经 action_padding 补到 26；单卡微调**至少 48 GB VRAM**；依赖 CUDA 12.x、FlashAttention 2.8.3、Python 3.10、Ubuntu 22.04。
- 服务面（仓库 README 一手）：提供 **WebSocket 服务**（scripts/run_serving.sh --port 32195），默认返回**原始 action chunk**（适合开环评测），加 --serialize-actions 才返回机器人序列化动作；另有 LIBERO 仿真评测脚本 scripts/run_libero.sh。
- 能做：开源权重与训练/推理栈齐全，支持 LeRobot 数据格式与真机下游适配。
- 不能做（据一手 README + 本机条件）：训练与在线推理都需要 **CUDA GPU**；本机 WSL2 无 CUDA、15 GB RAM，无法本地跑；WALL-OSS-1.0 目前公开信息只有博客级（论文/权重细节缺失）。

**XRZero-G0（2604.13001）— "XR Harness" 的最接近实物**
- 机制：硬件-软件协同设计的**无本体（robot-free）数据采集框架**，用 XR 接口采集人类操作，配套"质量闭环校验"与经验性的 **Data Mixing Laws**。
- 官方自报：数据采集成本约为纯真机数据的 **1/20**；用其框架采集 **3000 个不同操作任务**的长尾数据集；峰值采集速度 **93.2 episodes/hour**。
- 与本项目关系：这正是 EvoBot 缺的"技能数据来源"环节，但它解决**数据生产**，不解决**执行可靠性**。

**RCP（2506.11650）与 A2A**
- RCP：与运行时无关的"agent 感知机器人控制"接口提案，定位类似 MCP 的机器人版本。
- A2A：agent 间协作协议（官方站可用）。
- 本项目现状：已用 **ros-mcp-server 3.1.2 + rosbridge** 把 ROS Action 暴露成 MCP 工具（[ROS_MCP.md](../ROS_MCP.md)），即已站在 MCP 层，不需要额外协议栈。

**VLA 基线三件（OpenVLA / π0 / GR00T N1）**
- OpenVLA：开源 7B VLA，动作离散化为 token，强调可复现与微调生态。
- π0：流匹配（flow matching）动作头，面向高频连续动作的通用控制。
- GR00T N1：NVIDIA 人形通用基础模型，双系统（慢思考 VLM + 快动作专家）思路。
- 与本项目关系：三者都是**端到端策略**，与 EvoBot 的"确定性技能 + 决策分派"互补而非替代；引用它们的价值是给"VLA 后端适配器"定义对照基线。

**TANDEM / DATAFARM（VLA × 经典 TAMP 混合）**
- TANDEM：用 task-and-motion planning 生成"按需示范"来高效微调 VLA（标题即结论：As-Needed Demonstrations）。
- DATAFARM：用分布对齐的 TAMP 数据微调 VLA。
- 意义：2026 年主流工作已承认纯 VLA 数据效率差，把**经典规划器当作数据/可行性来源**——与 EvoBot 把 MTC/MoveIt 放在执行层（[ADR-003](../ADR/ADR-003-orchestration-substrate.md)）的判断同向。

---
### 2.4 研究线四：自演化与可靠性

#### 2.4.1 总表

| 作品（核实标题） | 作者 / 机构 | 时间 | 官方链接 | 许可 | 等级 |
| --- | --- | --- | --- | --- | --- |
| RoboVQA: Multimodal Long-Horizon Reasoning for Robotics | Pierre Sermanet, Tianli Ding, Jeffrey Zhao, Fei Xia 等（Google DeepMind） | 2023-11 | [arXiv:2311.00899](https://arxiv.org/abs/2311.00899) | 未核实 | A |
| RoboEval: Where Robotic Manipulation Meets Structured and Scalable Evaluation | Yi Ru Wang, Carter Ung, Christopher Tan, Grant Tannert, Jiafei Duan 等 | v1 2025-07，更新 2026-05 | [arXiv:2507.00435](https://arxiv.org/abs/2507.00435) | 未核实 | A |
| Off-Policy RL with Online Inference Tuning: 1st Place Solution to the CoRL 2026 RoboEval Challenge | Ilia Larchenko | 2026-11-24 | [arXiv:2611.11464](https://arxiv.org/abs/2611.11464) | 未核实 | A |
| Self-Refine: Iterative Refinement with Self-Feedback | Aman Madaan, Niket Tandon, Prakhar Gupta, Skyler Hallinan 等 | 2023-03 | [arXiv:2303.17651](https://arxiv.org/abs/2303.17651) | **CC BY** | A |
| RT-2: Vision-Language-Action Models Transfer Web Knowledge to Robotic Control | Anthony Brohan, Noah Brown, Justice Carbajal, Yevgen Chebotar 等（Google DeepMind） | 2023-07 | [arXiv:2307.15818](https://arxiv.org/abs/2307.15818) · [项目页](https://robotics-transformer.github.io/) | 未核实 | A |
| Voyager: An Open-Ended Embodied Agent with Large Language Models | Guanzhi Wang, Yuqi Xie, Yunfan Jiang, Ajay Mandlekar, Chaowei Xiao 等 | 2023-05 | [arXiv:2305.16291](https://arxiv.org/abs/2305.16291) · [项目页](https://voyager.minedojo.org/) | 未核实 | A |
| LOTUS: Continual Imitation Learning for Robot Manipulation Through Unsupervised Skill Discovery | 作者未逐位核实（标题/日期已核实） | 2023-11（v 2024-11） | [arXiv:2311.02058](https://arxiv.org/abs/2311.02058) | 未核实 | A（存在性） |
| Unsupervised Skill Discovery for Robotic Manipulation through Automatic Task Generation | 作者未逐位核实（标题/日期已核实） | 2024-10 | [arXiv:2410.04855](https://arxiv.org/abs/2410.04855) | 未核实 | A（存在性） |
| gVisor（容器沙箱运行时） | Google | 官方文档现状 | [gvisor.dev/docs](https://gvisor.dev/docs/) | 未核实（官方站点） | A |
| RestrictedPython 9.0 | Zope Foundation / 社区（PyPI） | 版本 9.0 | [pypi.org/project/RestrictedPython](https://pypi.org/project/RestrictedPython/) | 未核实（PyPI 页） | A |
| Wasmtime（WebAssembly 运行时） | Bytecode Alliance | 官方站现状 | [wasmtime.dev](https://wasmtime.dev/) | 未核实 | A |
| **Reallm**（持续学习/适配） | — | — | 见 C5 | — | **C（未核实）** |
| **Failsafe**（执行验证/成功检测系统） | — | — | 见 C6 | — | **C（未核实）** |

#### 2.4.2 机制说明

**执行验证 / 成功检测**
- RoboVQA（2311.00899）：构造长程多模态推理数据集，把"这一动作/这一步是否成功"变成可监督的问答任务——**成功检测可以被当作数据与模型问题**。
- RoboEval（2507.00435）：结构化、可扩展的操作评测框架（任务结构化 + 可扩展评分）；2026 年已衍生 CoRL 2026 RoboEval Challenge（[2611.11464](https://arxiv.org/abs/2611.11464)）。
- Self-Refine（2303.17651）：单模型自反馈迭代改进（生成→自评→修订），是"无外部验证器"的改进范式；但改进的是文本质量，**不保证物理正确**。
- 对本项目：EvoBot 已把验证做成"物理量测 + 独立采样 ground truth"（[ARCHITECTURE.md](../ARCHITECTURE.md) Verification 一节：pick 检查物体是否随抬升、place 检查释放与跌落、verify 独立采样 Gazebo 真值），比 RoboVQA 式"判定模型"更硬；**缺的是验证器自身的精度记录**（precision/recall）。

**失败恢复 / 持续学习**
- RT-2（2307.15818）：把网络知识迁移到机器人动作（VLA 奠基工作），其"动作即 token"范式让**同一模型跨任务微调**成为常规做法。
- LOTUS（2311.02058）：用无监督技能发现支撑**持续模仿学习**，技能自动分段，缓解灾难性遗忘。
- 无监督技能发现 + 自动任务生成（2410.04855）：让"任务生成"成为技能发现的手段，缓解人工设计任务分布。
- Voyager（2305.16291）：LLM 在环境中**自动写技能代码**并存入可增长技能库，用**代码执行的成功/失败**作为自验证信号。
- 对本项目：Voyager 的"技能库 + 代码自验证"最接近 EvoBot 的"技能积累"叙事，但其验证信号是游戏内奖励/异常，**不是物理量测**；EvoBot 若做技能积累，必须自带物理验证器——这构成差异点。

**Agent harness 工程（与 §2.1 交叉）**
- harness 类工作普遍把"可观测性/审计"当第一性问题（[2610.14224](https://arxiv.org/abs/2610.14224)、[2604.25850](https://arxiv.org/abs/2604.25850)）；EvoBot 的 routing audit / batch audit / 静态扫描（[HYBRID_BATCH_GATE](../HYBRID_BATCH_GATE_20261007.md)：194→210 测试、35 文件零缺属性）已经是**可执行的 harness 证据链**。

**安全代码执行（沙箱）**
- gVisor：用户态内核实现的应用沙箱（容器运行时 runsc），拦截系统调用面，适合跑不可信代码。
- Wasmtime：WebAssembly 运行时（Bytecode Alliance），**能力式隔离**、启动快、开销小，适合跑用户提供的策略函数。
- RestrictedPython：官方描述为 "a defined subset of the Python language which allows to provide a program input into a **trusted** environment"——即面向**可信环境**的语法子集限制，**不被官方宣称为安全边界**。
- 对本项目：若将来允许 LLM 写代码，正确组合是 **WASM（wasmtime）+ 只读 API 白名单 + 回放验证**，而不是 RestrictedPython 或裸 exec。

---
## 3. 对比矩阵

> 读法：横轴 = 工作；纵轴 = ①核心机制 ②EvoBot 现状是否具备 ③EvoBot 尚未解决 ④可形成的技术差异 ⑤验证差异所需的实验。
> 实验编号见 §4；"部分"= 有等价能力但形态不同。

### 3.1 研究线一（Embodied Coding Agent）

| 维度 | Code as Policies | VoxPoser | LLM+P / Text2Motion | Harness^2 / Agentic Harness Eng. |
| --- | --- | --- | --- | --- |
| ①核心机制 | LLM 直接生成可执行策略代码 | LLM 生成 3D 价值图 + 采样式规划 | LLM→PDDL/技能序列→经典规划器校验 | 把 agent 的"执行支架"本身当可优化对象 |
| ②EvoBot 现状 | **不具备**：只有类型化 action 菜单，无代码生成 | **不具备**：无价值图/连续约束生成 | **部分**：FSM/技能序列 + MoveToPose/MTC，但无 PDDL 求解器 | **具备且更严**：gate + routing audit + batch audit + episode JSON |
| ③尚未解决 | 生成代码的物理可行性、审计与回滚 | 感知接地与标定成本 | 符号/几何抽象与感知之间的桥接 | harness 的**自动演化**（当前靠人改 + 回归） |
| ④可形成差异 | "可审计的代码策略"：代码只能调动作白名单且必须过 gate | 用 ground-truth 世界状态替代学习式价值图 | 把 MTC 当可行性 oracle，而非只当执行器 | 用**物理成功率**做 harness 演化适应度（文献多用任务分/日志） |
| ⑤验证实验 | EXP-CODE-01 | EXP-SKILL-01 | EXP-XBE-01 | EXP-VERIFY-01 |

### 3.2 研究线二（World Action Models）

| 维度 | AW-0 | DreamZero | Cosmos Policy | LingBot-VA / 2.0 |
| --- | --- | --- | --- | --- |
| ①核心机制 | code+video+action 三流联合 MoT，code expert 出参数化技能 | 视频扩散骨干上联合预测视频与动作，零样本策略 | Cosmos-Predict2 单阶段后训练成策略 | 自回归扩散视频世界模型 → 语义视觉-动作 tokenizer |
| ②EvoBot 现状 | **不具备**（无世界模型/无视频预测） | **不具备** | **不具备** | **不具备** |
| ③尚未解决 | 只能事后验证，不能事前筛选动作 | 无物理动力学预测 | 无视频先验复用 | 无跨本体动作 token 表示 |
| ④可形成差异 | **不追模型、追"预见接口"**：用低成本预测做动作前置筛选 | 用其开源代码做**离线动作块评估**（不训练） | —（需 GPU + 目标平台数据） | 借其 tokenizer 思想做"动作分块 + 可审计解码" |
| ⑤验证实验 | EXP-VERIFY-01 | EXP-ADAPT-01 | —（超本机能力） | EXP-XBE-01 |

> 决策要点：四者的**代码/权重可得性**差异极大（DreamZero 代码 Apache-2.0 可得；AW-0 仅项目站；Cosmos Policy 依赖 NVIDIA Cosmos 权重；
> WALL-WM 为 NC-ND 禁商用），因此"能否本地复现"比"论文指标"更决定工程选择。

### 3.3 研究线三（VLA 与混合控制）

| 维度 | WALL-OSS / 0.5 / 1.0 | XRZero-G0 | OpenVLA / π0 / GR00T N1 | TANDEM / DATAFARM |
| --- | --- | --- | --- | --- |
| ①核心机制 | 原生 VLA 联合预训练（1.0 起 Qwen3.5 + 离散动作词表） | XR 无本体数据采集 + 质量闭环 + 数据配比律 | 端到端 VLA（离散 token / flow matching / 双系统） | TAMP 生成"按需示范"来微调 VLA |
| ②EvoBot 现状 | **不具备**（无 VLA 后端，仅 Clef-Flash 路由分类器） | **不具备**（无人类示范采集通道） | **不具备** | **部分**：已有 MTC/MoveIt 执行层，但未反向产出数据 |
| ③尚未解决 | 无连续动作策略；无 26 维/EEF 动作空间映射 | 无新技能数据来源 | 无 GPU、无训练算力 | 未把 TAMP 产物沉淀为可复用数据 |
| ④可形成差异 | **跨后端适配层**：26 维/EEF 动作块 → ROS2 joint trajectory，且强制过 gate | 用 sim 合成示范替代人工采集（边际成本 0） | 以"后端可插拔 + 准入审计"对抗 VLA 黑箱（[BACKEND_ADMISSION](../BACKEND_ADMISSION_20261027.md) 已有范式） | 用 MTC 失败案例反哺技能前置条件 |
| ⑤验证实验 | EXP-XBE-01 | EXP-ADAPT-01 | EXP-ADAPT-01（影子模式） | EXP-REC-01 |

### 3.4 研究线四（自演化与可靠性）

| 维度 | RoboVQA / RoboEval | Self-Refine / RT-2 | LOTUS / Voyager | gVisor / Wasmtime / RestrictedPython |
| --- | --- | --- | --- | --- |
| ①核心机制 | 成功检测数据化 + 结构化评测 | 自反馈迭代 / 动作即 token 的跨任务迁移 | 无监督技能发现 + 持续学习 / 代码技能库自验证 | 系统调用面拦截 / 能力式隔离 / 语法子集 |
| ②EvoBot 现状 | **部分且更强**：物理量测 + ground-truth 独立采样；但无 precision/recall 记录 | **不具备**（无自反馈回路，policy 只做选择） | **不具备**（技能是人工注册的确定性 action） | **不具备**（不执行 LLM 生成代码） |
| ③尚未解决 | 验证器误判率未知；无回归基线数字 | 无"失败→改进"闭环 | 无技能积累与退役机制 | 一旦引入代码策略则无沙箱 |
| ④可形成差异 | **验证器本身可被审计**（precision/recall/混淆矩阵）——文献里少见 | 用 FSM 失败案例离线"反思"生成候选修复，再由人审 | 技能契约（前置/后置/成本）驱动的技能库，退役有据 | WASM 白名单沙箱 + 回放验证 |
| ⑤验证实验 | EXP-VERIFY-01 | EXP-REC-01 | EXP-SKILL-01 | EXP-CODE-01 |

---
## 4. EvoBot 可形成的新增价值（每条落到一个可跑仿真实验）

> 约束：只用现有仿真栈（Gazebo Harmonic + MoveIt2 + OpenMANIPULATOR-X）与现有证据面（episode JSON/JSONL、batch audit sidecar、
> setup/94_scenario_runner.py、19 项 strict health），不引入付费服务、不引入 API key。判据一律"可复算"。

| # | 价值 | 实验名 | 核心判据 |
| --- | --- | --- | --- |
| 1 | 可靠性 | **EXP-REL-01** 假附着检出率对账 | 检出率 ≥ 90%（20 次注入）、误报 ≤ 5%（30 次正常）、数字可由 sidecar 复算 |
| 2 | 低成本适配 | **EXP-ADAPT-01** VLA 影子模式（零 API 成本） | 0 次真实运动、拒绝原因分布可列、给出"预计被拦截比例"（分母 n=20） |
| 3 | 跨后端执行 | **EXP-XBE-01** 动作空间适配器一致性 | IK 成功 ≥ 95%（不可达须显式报告）、末端 RMSE ≤ 5 mm、成功率降幅 ≤ 10 pp |
| 4 | 错误恢复 | **EXP-REC-01** 失败分类 × 恢复策略矩阵 | 无"未知终态"、重试/换抓取点恢复 ≥ 70%、额外步数 ≤ 2 |
| 5 | 技能积累 | **EXP-SKILL-01** 技能契约 + 回归门 | 回归 0 失败、新技能 10/10 达后置条件、选择一致率 ≥ 80% |
| 6 | 独立验证 | **EXP-VERIFY-01** 验证器精度对账 | precision ≥ 0.95、recall ≥ 0.90、"verifier 成功但真值失败" = **0** |
| 7 | （前置）安全代码执行 | **EXP-CODE-01** 受限执行器红队 | 0 越界写 / 0 网络出站 / 0 逃逸、拒绝全留日志、开销 ≤ 5% |

### 4.1 可靠性 → EXP-REL-01 假附着检出率对账

- 目标：把"搬运信念 vs 物理真实"的偏差量化，而不是靠单次观察。
- 做法：在 target_box_a/b 上做 **n=50** 次抓取，其中 **20 次**经 sealed injection 注入假附着（延续 [FALSE_ATTACH_INJECTION_20261031.md](../FALSE_ATTACH_INJECTION_20261031.md) 的注入通道）；记录 carry authority、接触力门、verify 结论与 ground truth。
- 判据（须同时满足）：① 假附着**检出率 ≥ 90%**（20 次注入中 ≥18 次被 gate/verify 拦下）；② 误报率 **≤ 5%**（30 次正常抓取中 ≤1 次被判失败）；③ 两个数都能由 sidecar **复算**，不允许手工统计。

### 4.2 低成本适配 → EXP-ADAPT-01 VLA 影子模式（零 API 成本）

- 目标：在不接付费 VLA、不接 API key 的前提下，量化"若换成 VLA 后端会怎样"。
- 做法：离线录制 **n=20** 条场景观测（图像 + 本体状态 + ground truth），用**已开源的 DreamZero 代码**（[dreamzero0/dreamzero](https://github.com/dreamzero0/dreamzero)，Apache-2.0）或任意本地小模型对**录制观测**做离线推理，把动作块**回放**给 gate 校验；不进入在线闭环。
- 判据：① 影子动作块**被确定性 gate 拒绝的原因分布**可完整列出（安全拒绝/越界/时序冲突）；② 回放路径下 **0 次**真实机器人运动（安全）；③ 产出"若启用该后端，预计被拦截比例"（分母 n=20，全部 sidecar 可复算）。

### 4.3 跨后端执行 → EXP-XBE-01 动作空间适配器一致性

- 目标：证明"EEF 动作块 → OMX 关节轨迹"这层适配是可量化、可失败的。
- 做法：构造 20 个目标位姿（工作空间内/边缘/不可达各若干），把 WALL 风格动作块（双臂 EEF：pos+rpy+gripper；单臂时只取 right_ee）翻译成 IK 请求，再下发 MoveToPose/关节轨迹；与"原生 MoveToPose 直接给同一目标位姿"对照。
- 判据：① IK **求解成功率**：可达目标 ≥ 95%，不可达目标必须**显式报告不可达**（不得静默夹取）；② 跟踪误差：末端位置 **RMSE ≤ 5 mm**；③ 任务成功率相对原生基线**下降 ≤ 10 个百分点**（n=20，同一初始化种子集）。

### 4.4 错误恢复 → EXP-REC-01 失败分类 × 恢复策略矩阵

- 目标：把"恢复"从散落的 if-else 变成可测矩阵。
- 做法：6 类失败 × 10 次 = 60 episode：抓空、滑脱、碰撞/超时、假附着、抓错物体、目标区被占。每类只允许调用**已注册**的恢复原语（重试/换抓取点/释放重抓/换目标/中止并报告）。
- 判据：① 每类都有明确终态（恢复成功 / 安全中止），**不允许"未知终态"**；② 重试与换抓取点两类恢复成功率 **≥ 70%**；③ 单 episode **额外步数 ≤ 2**（用 TaskHistory 计数），且恢复预算（[ARCHITECTURE.md](../ARCHITECTURE.md) 的 recovery budget）不被击穿。

### 4.5 技能积累 → EXP-SKILL-01 技能契约 + 回归门

- 目标：新增一个技能不能靠"看起来能跑"。
- 做法：注册 1 个新参数化技能（例：push_into_zone，带前置/后置/成本契约），接入 FSM 的 action 菜单；同时跑全量回归（现有 210 测试口径 + 静态扫描 35 文件 0 缺属性，见 [HYBRID_BATCH_GATE](../HYBRID_BATCH_GATE_20261007.md)）。
- 判据：① 回归 **0 失败**（沿用现有 pytest 口径）；② 新技能在仿真中 **10/10** 达到其声明的后置条件；③ 决策层能否选到它：与人工标注"该用新技能"的 20 个场景比，**选择一致率 ≥ 80%**。

### 4.6 独立验证 → EXP-VERIFY-01 验证器精度对账

- 目标：给"我们声称成功"这件事本身一个误差棒。
- 做法：**n=100** episode（含 4.1/4.4 的注入失败），每条同时得到 (a) verifier 判定、(b) 独立 ground-truth 裁决（只读 Gazebo 真值，不看 verifier 输出）。
- 判据：① verifier **precision ≥ 0.95**、**recall ≥ 0.90**；② 100 条中 **0 条**"verifier 说成功而 ground truth 说失败"（不可让步的安全判据）；③ 混淆矩阵写入 sidecar，可被 metrics 脚本重算。

### 4.7（可选，沙箱前置）EXP-CODE-01 受限执行器红队

- 仅在决定引入"代码策略"时执行：40 条对抗用例（读写任意路径、起子进程、联网、无限循环、大内存、import 黑名单绕过），跑在 WASM（wasmtime）或 gVisor 容器里。
- 判据：**0 次**越界写、**0 次**网络出站、**0 次**宿主进程逃逸；所有拒绝都留日志；单次策略调用开销增幅 ≤ 5%。

---
## 5. WALL-API 兼容性判断

### 5.1 命名先归位（重要）

| 名称 | 核查结论 | 证据 |
| --- | --- | --- |
| WALL-OSS | **存在**：2025-09 论文，代码 Apache-2.0 | [arXiv:2509.11766](https://arxiv.org/abs/2509.11766)、[wall-x](https://github.com/X-Square-Robot/wall-x) |
| Wall-OSS-0.5 | **存在**：2026-05 技术报告，开源权重 | [arXiv:2605.30877](https://arxiv.org/abs/2605.30877)、仓库 README（含 HF 权重链接） |
| **WALL-OSS-1.0** | **存在，但只有官方博客与产品页**；arXiv 标题检索与全字段检索**均未找到**对应论文 | [官方博客](https://x2robot.com/blog/wall-oss-1)、[模型页](https://x2robot.com/en/models) |
| **WALL-API-1.0** | **C：作为"正式发布的 API 规范名"未核实**。可核实的只有两条服务面事实：①仓库自带的 WebSocket 服务（端口 32195）；②托管 MaaS 端点（B 级证据） | ①[wall-x README](https://github.com/X-Square-Robot/wall-x)；②[第三方比赛工程](https://github.com/LawRe04/bright2026-x2robot-harness)（B） |

> 引用口径：EvoBot 若要提"WALL-API-1.0"，必须写成"WALL 官方推理服务接口（版本标注未核实）"，
> 不能写成"遵循 WALL-API-1.0 规范"。

### 5.2 协议 / 认证 / 本体 / 动作空间（逐项核实状态）

| 维度 | 核实到的内容 | 等级 | 来源 |
| --- | --- | --- | --- |
| 传输 | **WebSocket**；仓库自带服务 scripts/run_serving.sh --port 32195；客户端连 ws://<host>:<port> | A | [wall-x README](https://github.com/X-Square-Robot/wall-x) |
| 载荷 | **二进制 MessagePack 帧**（msgpack + msgpack_numpy），非 JSON 文本 | B | [harness protocol.py](https://github.com/LawRe04/bright2026-x2robot-harness) |
| 认证 | WALLX_API_KEY 环境变量，或 WALLX_HEADERS_FILE（头部文件）；**具体 header 字段名未核实** | B | 同上 |
| 端点 | 托管：wss://maas-api.x2robot.com/v1/vla/wallx；本地：ws://127.0.0.1:32195 | B / A | 同上 / 仓库 |
| 输入-图像 | observation.images = {**front, left_wrist, right_wrist**} 三路；JPEG（原始 bytes 或 base64/data-URI 均可） | B | 同上 |
| 输入-本体 | observation.state.{left_ee, right_ee} = {position[3], rotation_rpy[3], gripper}；另有 extra_state（关节电流快照） | B | 同上 |
| 输出-动作 | **动作块（action chunk）**：action_horizon=32、control_dt=0.005、interpolate_multiplier=8；默认返回**原始 chunk**，加 --serialize-actions 才转机器人序列化动作 | A / B | 仓库 README / 同上 |
| 同步模式 | api_schema: public_v2、normalization: provided、algorithm: sync（Sync）或 training_time_rtc（TT-RTC 异步） | B | 同上 |
| 支持本体 | 托管服务示例为 **teletwin_desktop/gripper-g**（双臂桌面 + 夹爪）；开源侧支持 LeRobot 数据集与 LIBERO 仿真；预训练动作空间 **26 维** | B / A | 同上 / 仓库 README |
| 动作空间语义 | 每臂 **7 维（pos3 + rpy3 + gripper1）**，双臂 14 维活跃 + padding 至 26 维；**26 维完整语义未核实** | B / A | 同上 / 仓库 README |
| 许可 | 代码 Apache-2.0；**权重卡许可未核实**（huggingface.co 在本环境不可达，见 C11） | A / — | GitHub API |

### 5.3 与 OpenMANIPULATOR-X（4-DOF + 2F 夹爪，ROS2 action）的兼容性判定

**判定：不兼容。这不是"适配器写得好不好"，而是三处硬错配。**

| 错配点 | WALL 侧 | EvoBot / OMX 侧 | 后果 |
| --- | --- | --- | --- |
| 接口层 | WebSocket + MessagePack + API key | ROS 2 Action（/run_demo、MoveToPose、skills） | 需要独立 bridge 进程，并引入密钥管理 |
| 本体层 | **双臂**、每臂 6-DoF 位姿 + 夹爪 | **单臂 4-DOF**（J1–J4）+ 2F 夹爪 | 维度不对称：WALL 期望左右两个 EEF，OMX 只有一个且姿态自由度不足 |
| 动作语义 | 末端 **EEF 位姿**（pos + rpy） | 关节空间轨迹（MoveIt 规划后下发） | 4-DOF 无法独立指定 rpy：roll/pitch 由关节决定，只能落进姿态子空间 |
| 观测层 | 三路相机（front + 双腕） | 现有仿真观测/ground truth | 需新增 3 路渲染与 448 宽 resize 管线 |

**可行的最低成本适配（不训练、不联网）**：
1. 写 **EEF→joint** 适配器：把 WALL 输出的 EEF（只取 right_ee，或把 left/right 折叠）用 IK 逆解到 OMX 4 关节；
2. 对不可独立指定的 rpy 分量做**投影 + 显式拒绝**（不可达就报告，不静默夹取）；
3. 用 **EXP-XBE-01** 量化这条链路的成功率与误差（判据见 §4.3）。

**结论**：**不建议**把 OMX 直接标称"支持 WALL 后端"。OMX 适合验证"适配器 + 安全门"，不适合作为 WALL 的性能载体。

### 5.4 若改走 Franka Panda 仿真：迁移成本与本机可行性

| 项目 | 结论 | 依据 |
| --- | --- | --- |
| 动作空间 | **可对齐**：Panda 7-DoF + 2F 夹爪 = 7 维臂 + 1 维夹爪；LIBERO 的 7 维单臂动作经 action_padding 补到 26 维，是**官方文档化的路径** | [wall-x workspace/README](https://github.com/X-Square-Robot/wall-x) |
| 观测 | 需 **3 路相机**（front + left_wrist + right_wrist）与 448 宽 resize | B 级命令参数 --camera-resize-width 448 |
| 训练 | 单卡微调 **≥ 48 GB VRAM**；CUDA 12.x + FlashAttention 2.8.3 + Python 3.10 + Ubuntu 22.04 | 仓库 README |
| 推理 | 官方 serving 走 CUDA 前向；**未提供 CPU 路径** | 仓库 README |
| **本机（WSL2 / 无 CUDA GPU / 12 核 / 15 GB RAM）** | **不可行**：显存 0、内存 15 GB 低于 48 GB 训练门槛；flash-attn 需 GPU 编译 | 上述两项相加 |
| 本机**可做**三件事 | ①离线动作块**回放**与统计；②动作空间 **IK 可达性**实验（EXP-XBE-01）；③**影子模式** gate 校验（EXP-ADAPT-01） | §4.2 / §4.3 |
| 本机**不可做** | 在线闭环 VLA、任何微调、任何需 MaaS key 的调用（本任务禁付费/禁 key） | — |

**工程量级估算（非报价）**：Panda 路径需要 (a) Franka 描述 + MoveIt2 配置，(b) 三路相机渲染与 resize 管线，
(c) 动作块适配与安全门，(d) 至少一台 ≥48 GB 显存的机器（或租用）。(a)(b)(c) 在现有栈里属"新增模块"，
(d) 是**外部硬约束**——这也是 §7 第 1 条"不要做"的直接理由。

---
## 6. 未核实清单

> 规则：以下条目**不作为存在的事实**使用。每条写明我做了什么检索、以及最接近的可核实替代物。

| # | 名称 | 检索动作 | 结论 | 最接近的可核实替代物 |
| --- | --- | --- | --- | --- |
| C1 | **"The Harness: One Agent Harness for Anything that Acts"** | arXiv 标题检索 Harness（1,987 条，取前 10）；arXiv 全字段检索 "anything that acts"（0 条）、"one agent harness"（0 条）；OpenAlex 同义短语；Bing 引号短语（噪声，未采信） | **未找到该标题/副标题的任何一手页面**；可能为对下列某篇的错记或未发布稿 | [Harness^2: Recursive Agent Harnessing](https://arxiv.org/abs/2610.14224)、[Harness²: Building Robotic Harnesses](https://arxiv.org/abs/2611.41846)、[Agentic Harness Engineering](https://arxiv.org/abs/2604.25850)、[Natural-Language Agent Harnesses](https://doi.org/10.48550/arxiv.2603.25723)（B） |
| C2 | **WALL-API-1.0**（作为正式规范名） | 官方站（研究页/模型页/博客）、GitHub org X-Square-Robot（20+ 公开仓库）、arXiv 标题检索 Wall-OSS | **无官方 API 规范文档可核实**；只有仓库自带 WebSocket 服务与（B 级）托管 MaaS 端点 | [wall-x README](https://github.com/X-Square-Robot/wall-x)（A）、[比赛工程 protocol.py](https://github.com/LawRe04/bright2026-x2robot-harness)（B） |
| C3 | **XR Harness**（命名系统） | arXiv 标题检索 Harness、官方站导航、GitHub org 全量仓库 | 无此命名的系统；X Square Robot 确有 XR 数据采集硬件-软件框架 | [XRZero-G0](https://arxiv.org/abs/2604.13001)（A）、[仓库](https://github.com/X-Square-Robot/XRZero-G0)（MIT 徽标） |
| C4 | **Robot Agent Protocol (RAP)** | arXiv 标题检索 Robot Agent Protocol（返回 MCP/A2A 相关，无 RAP）；GitHub 仓库检索 robot agent protocol（无对应协议） | 未找到该协议的一手规范 | [RCP: Robot Context Protocol](https://arxiv.org/abs/2506.11650)（A）、[A2A Protocol](https://a2a-protocol.org/latest/)（A）、EvoBot [ROS_MCP.md](../ROS_MCP.md)（MCP 路线） |
| C5 | **Reallm**（持续学习/适配） | OpenAlex 检索 Reallm continual learning robot（无相关命中）；arXiv 标题检索无命中 | 无法定位该名称的作品；疑为拼写混淆 | [RT-2](https://arxiv.org/abs/2307.15818)（A）、[LOTUS](https://arxiv.org/abs/2311.02058)（A） |
| C6 | **Failsafe**（执行验证/成功检测系统） | arXiv 标题/全字段检索未定位到以此命名的机器人成功检测系统 | 未找到；该能力的可核实代表是 RoboVQA/RoboEval | [RoboVQA](https://arxiv.org/abs/2311.00899)、[RoboEval](https://arxiv.org/abs/2507.00435) |
| C7 | **RoboTool**（作为论文昵称） | 论文本体已核实为 [Creative Robot Tool Use with LLMs](https://arxiv.org/abs/2310.13065)；别名未在任何一手页核实 | 只报告论文本体，不传播别名 | 同左 |
| C8 | **Cosmos-Predict2 的独立论文** | arXiv 标题检索 Cosmos-Predict（无对应标题命中） | 未定位到独立技术报告；只知它是 [Cosmos Policy](https://arxiv.org/abs/2601.16163) 的底座 | 同左（Cosmos Policy 摘要写明 Cosmos-Predict2） |
| C9 | **AW-0 的代码/权重** | GitHub 检索 agentic world action model aw-0 | 仅见项目网站仓库（MIT），**未见模型代码/权重** | [agentic-wam.github.io 仓库](https://github.com/Agentic-WAM/agentic-wam.github.io) |
| C10 | 多篇作品的 **arXiv 页面许可** | 逐页检查 CC 链接 | 页面无 CC 链接者，本文写"未核实"，不推断 | — |
| C11 | **HuggingFace 权重卡与许可** | huggingface.co 在本环境多次 fetch 失败 | 所有 HF 侧许可**未核实** | GitHub README 中的 HF 链接仅作指路 |

---

## 7. 对 EvoBot 的"不要做"建议（避免过度设计）

**7.1 不要自研 / 微调 VLA 基座。**
理由（全部一手）：Wall-OSS-0.5 单卡微调需 **≥48 GB VRAM**、CUDA 12.x + FlashAttention 2.8.3（[wall-x README](https://github.com/X-Square-Robot/wall-x)）；
本机 WSL2 **无 CUDA GPU、15 GB RAM**；WALL-OSS-1.0 目前只有官方博客、**无 arXiv 论文**（[博客](https://x2robot.com/blog/wall-oss-1)）；DreamZero 属 14B 量级（B 级旁证）。
→ 只做**适配器 + 影子回放**（EXP-ADAPT-01 / EXP-XBE-01），把"能接"和"能训"分开。

**7.2 不要做世界模型，也不要把 WALL-WM 放进产品链路。**
AW-0 无公开代码（仅项目站）；Cosmos Policy 需目标平台示范数据；WALL-WM 许可为 **CC BY-NC-ND（禁商用/禁演绎）**（[arXiv:2606.01955](https://arxiv.org/abs/2606.01955)）。
→ 世界模型只作**评估视角**（用"预测未来 N 步"给动作打分），不作控制器，不引入 NC 许可资产。

**7.3 不要引入第三套协议栈。**
RAP 未核实（C4）；MCP 路线已跑通（[ROS_MCP.md](../ROS_MCP.md)，ros-mcp-server 3.1.2 + rosbridge）；ROS 2 Action 是执行面的唯一真源。
→ 若将来接 WALL 服务，只加一个**单向 WebSocket 客户端 + 适配器**，不允许它绕过 gate 直接下发动作。

**7.4 不要用 LLM 生成任意 Python 并直接执行。**
RestrictedPython 官方措辞是面向 **trusted environment** 的语言子集（[PyPI](https://pypi.org/project/RestrictedPython/)），**不是安全边界**；
要跑不可信代码必须是 **wasmtime（能力式隔离）或 gVisor（系统调用拦截）**，只暴露**只读 API 白名单**，并走 EXP-CODE-01 红队判据。
→ 现阶段"确定性 action 菜单 + 类型化 Decision"是资产，不要为了"看起来 agentic"拆掉它。

**7.5 不要新造评测基准，也不要现在宣称"hybrid 优于 FSM"。**
RoboEval/LIBERO 已覆盖结构化评测（[2507.00435](https://arxiv.org/abs/2507.00435)）；EvoBot 的差异化在 **episode JSON + batch audit + 独立 ground truth**，这正是别人没有的。
且 [Q8_PILOT_20261005.md](../Q8_PILOT_20261005.md) 已明确：E-021 的 n=20 三档置信区间**重叠**，M3 未完成，n≥50 冻结。
→ 先把 **EXP-VERIFY-01（验证器 precision/recall）** 做出来，再谈策略优劣；否则任何"更好"都没有误差棒。

---

## 附录 A：EvoBot 现状速查（供 §3 矩阵引用）

| 能力 | 现状 | 一手来源 |
| --- | --- | --- |
| 决策层 | FSMPolicy / JevPolicy / LLMPolicy / **HybridRouter**；fast = Clef-Flash Q8（/v1/systemone），slow = DeepSeek API；置信度阈值升级 + FSM 兜底 | [ARCHITECTURE.md](../ARCHITECTURE.md)、[Q8_PILOT](../Q8_PILOT_20261005.md) |
| 执行面 | TaskFsmServer（准入/互斥/取消/恢复预算/证据）；RunDemo、RunPickPlace；Pick/Place → MoveToPose → MoveIt → ros2_control → Gazebo | 同上 |
| 安全门 | 每个 proposal 过**确定性 gate**；只有 sanitized action/target 进入技能；自由文本只作证据 | 同上 |
| 验证 | 技能后置条件 + Pick 检查"物体是否随抬升" + Place 检查释放/跌落 + **Verify 独立采样 Gazebo ground truth** | 同上 |
| harness 审计 | routing audit、batch audit sidecar、部署 fingerprint、静态扫描（35 文件 0 缺属性）、210 测试 | [HYBRID_BATCH_GATE](../HYBRID_BATCH_GATE_20261007.md) |
| Agent 接口 | ros-mcp-server 3.1.2 + rosbridge（127.0.0.1:9090），MCP 工具调 ROS Action，无 GPU 依赖 | [ROS_MCP.md](../ROS_MCP.md) |
| 后端准入 | DetachableJoint 探针功能通过但**默认准入 NO_GO**，需单独预登记复跑 | [BACKEND_ADMISSION](../BACKEND_ADMISSION_20261027.md) |
| VLA / 世界模型 / 代码策略 | **均无** | — |

## 附录 B：本次未能完成的核查（供下一轮）

1. web_search 返回 401（API key 无效）→ 全部检索走 arXiv/OpenAlex/GitHub/官方站，**长尾博客类证据缺失**（公司工程博客、HF 讨论区等）。
2. huggingface.co 不可达 → 所有**权重许可**、模型卡、数据集卡未核实（C11）。
3. raw.githubusercontent.com 不可达 → README 走 GitHub REST 的 base64 接口（已成功），但**大文件/图片无法取**。
4. 未做：WALL-OSS-1.0 与 0.5 的**指标独立复算**（无权重、无 GPU）；DreamZero 14B 的**本地可用性实测**。

## 附录 C：一句话结论（给决策者）

> 四条研究线里，**只有研究线四（验证/可靠性的工程化）能与 EvoBot 现有资产直接相乘**；
> 研究线二（世界模型）与线三（VLA）在**本机算力条件下不可复现**，正确姿势是"适配器 + 影子回放 + 准入审计"；
> 研究线一（代码策略）只有在**沙箱 + 白名单 + 回放验证**三件套到位后才有资格进入讨论。

> 证据等级：A=49、B=3、C=11（计数规则与明细见 §1.3 与 §6）。
