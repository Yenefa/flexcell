# SmolVLA：4060 本机验证（只写收据，不接运动）
本版用 450M 档 SmolVLA：LIBERO 第一方策略 **907 MB**，加载所需视觉语言底座的 PyTorch 权重 **2.03 GB**。这是下载大小，不是显存。该实现只用 LeRobot / PyTorch / Transformers；不需要 TensorRT。客户端离线，云端无 CUDA、无所需包。本轮只做源码和离线合同验证，未运行任何真实模型推理、原生 LIBERO 评测、Gazebo 或实体机械臂。8 GB 是否够、单帧延迟、识别和操作成功率尚无本机实测。

## 1. 单独的 WSL2/Linux 环境
Python 3.12、可见的 NVIDIA CUDA 和 FFmpeg。LeRobot 的默认 Linux PyTorch CUDA 轮子要求驱动 580.65 以上，若现有驱动较旧请按 [官方安装文档](https://huggingface.co/docs/lerobot/v0.7.1/installation) 选择匹配的 PyTorch 轮子，无需为这个脚本盲装驱动。装完先运行：

```bash
python -m pip install 'lerobot[smolvla,libero]==0.7.1' 'mujoco==3.3.2'
python -c 'import torch; print(torch.__version__, torch.version.cuda, torch.cuda.is_available()); print(torch.cuda.get_device_name(0) if torch.cuda.is_available() else "NO CUDA")'
```

## 2. 锁定资源
```bash
hf download lerobot/smolvla_libero \
  --revision 1611e7bf8e0769ca05e39c7604fdee32a96dd82d --local-dir ./smolvla-libero
hf download HuggingFaceTB/SmolVLM2-500M-Video-Instruct \
  --revision 4cde9d208e19519c36917aa170fffc7e381aa0ad --local-dir ./smolvlm2 \
  --include '*.json' 'merges.txt' 'model.safetensors'
python -m pip freeze > pip-freeze.txt
```

子目录里的 ONNX 文件不需要；两个仓库的权重许可在发布页都标为 Apache-2.0，[策略](https://huggingface.co/lerobot/smolvla_libero/tree/1611e7bf8e0769ca05e39c7604fdee32a96dd82d) / [底座](https://huggingface.co/HuggingFaceTB/SmolVLM2-500M-Video-Instruct) / [LeRobot 源码](https://github.com/huggingface/lerobot/tree/v0.7.1)。许可不等于训练集全链条开放。设备代码不打包这两套权重。适配器校验两个 safetensors 与两张归一化表的 SHA256，并输出配置文件 SHA256。CUDA 运行只在可见 CUDA 且支持 PyTorch BF16 时启动，不静默回落到 CPU。

## 3. 原生 LIBERO 冒烟（1任务1回合，非 EvoBot 成绩）
```bash
MUJOCO_GL=egl lerobot-eval --policy.path=./smolvla-libero --policy.device=cuda \
  --env.type=libero --env.task=libero_spatial --env.task_ids='[0]' --env.init_states=true \
  --rename_map='{"observation.images.image":"observation.images.camera1","observation.images.image2":"observation.images.camera2"}' \
  --eval.batch_size=1 --eval.n_episodes=1 --seed=1000 --output_dir=outputs/smolvla_smoke
```

这里必须显式声明相机重命名，因为 [v0.7.1 evaluator](https://github.com/huggingface/lerobot/blob/v0.7.1/src/lerobot/scripts/lerobot_eval.py#L805-L815) 会用 CLI 的空默认值覆盖随权重发布的映射。此原生命令按模型卡解析 tokenizer/backbone（首次正常拉取缓存，不宣称完全离线或所有间接依赖固定）；下文 adapter 的实际模型路径固定为本地，且使用离线模式。保存 `eval_info.json`、视频、运行环境；一个回合没有统计意义。参见 [官方 LIBERO 套件、单任务语法](https://huggingface.co/docs/lerobot/v0.7.1/libero)。

## 4. 只出策略收据的适配器
```bash
python smolvla_probe.py --observation path/to/observation.json \
  --checkpoint-dir ./smolvla-libero --backbone-dir ./smolvlm2 \
  --device cuda --seed 1000 --receipt path/to/new_prediction.json > runtime.json
```

输入是已采集的 **LIBERO Panda 观测**，不是 EvoBot 关节数组，也不是旧日志/截图。用配套 Schema 保存同一步 256×256 RGB PNG 主相机、腕部相机（相邻文件，分别 SHA-256，**已转到 LIBERO 策略朝向**），自然语言任务和 8维原始状态（末端 xyz/轴角/双夹爪位置），以及与锚点关联的时间和 episode SHA。官方 [LIBERO 环境预处理](https://github.com/huggingface/lerobot/blob/v0.7.1/src/lerobot/processor/env_processor.py#L44-L68) 会翻转原始仿真画面两个轴；如果素材已预处理，不要再翻转。没有这类实采输入时，不要用空帧补齐，更不能自标为 EvoBot 测试。

适配器只写前8条原始 7维、按训练时均值和标准差归一化的预测。它不使用逆归一化、不改变证据门、不发送 ROS/MoveIt 命令。输入和输出不能作为实体姿态、动作映射或操作成功的证明。stdout 记录 Python 推理时钟与 CUDA 内存统计（并非端到端性能）；有首轮记录之后再看是否需要优化。

`python -B smolvla_probe.py --help` 检查 CLI；`python -B -m unittest -v test_smolvla_probe.py` 测试解析/输入指纹，不加载模型。
