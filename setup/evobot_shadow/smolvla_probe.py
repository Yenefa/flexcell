"""Offline, no-actuation SmolVLA LIBERO receipt writer; no robot or network hooks."""
from __future__ import annotations
import argparse
from dataclasses import replace
import hashlib
from importlib.metadata import version
import io
import json
import math
import os
from pathlib import Path
import re
from time import perf_counter_ns

CHECKPOINT = "lerobot/smolvla_libero"
REV = "1611e7bf8e0769ca05e39c7604fdee32a96dd82d"
WEIGHT_SHA = "9a9f6413e42c0f332fccbce9a0dc796af2790f82cf002f791cdbf7e01e1afca8"
BACKBONE = "HuggingFaceTB/SmolVLM2-500M-Video-Instruct"
BACKBONE_REV = "4cde9d208e19519c36917aa170fffc7e381aa0ad"
BACKBONE_SHA = "b9bfd456c9472c0acd5719d6e514c4b859891af205ee1a736552fd3497b8b0c3"
VERSION = "0.7.1"
SPACE = "libero_panda_osc_pose"
OBS_SCHEMA = "evobot-shadow-observation/v1"
PRED_SCHEMA = "evobot-shadow-prediction/v1"
STATS_SHA = "b0cdde6e8a6f49a8e19eefb376728e47c09d3b3cc20ce3a97c45619fe7a732d9"
PROCS = ("policy_preprocessor", "policy_postprocessor")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
FRAME_NAME = re.compile(r"[A-Za-z0-9_.-]+\.png\Z")
MAX_OBS_BYTES = 65_536
MAX_IMAGE_BYTES = 2_000_000
MAX_F32 = 3.4028234e38

def unique(pairs):
    d = {}
    for key, value in pairs:
        if key in d:
            raise ValueError(f"duplicate JSON key: {key}")
        d[key] = value
    return d

def read_bounded(path, bound):
    with path.open("rb") as f:
        data = f.read(bound + 1)
    if len(data) > bound:
        raise ValueError(f"oversize file: {path.name}")
    return data

def sha(data):
    return hashlib.sha256(data).hexdigest()

def finite_vec(value, size):
    return (isinstance(value, list) and len(value) == size and
            all(type(x) in (int, float) and -MAX_F32 <= x <= MAX_F32
                and math.isfinite(x) for x in value))

def read_observation(path):
    raw = read_bounded(path, MAX_OBS_BYTES)
    o = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(o, dict) or o.get("schema") != OBS_SCHEMA or o.get("embodiment") != SPACE:
        raise ValueError("expected v1 LIBERO Panda observation; EvoBot states are not interchangeable")
    if not isinstance(o.get("run_id"), str) or not o["run_id"].strip() or len(o["run_id"]) > 128:
        raise ValueError("invalid run_id")
    if type(o.get("seq")) is not int or o["seq"] < 1:
        raise ValueError("invalid seq")
    if not isinstance(o.get("episode_sha256"), str) or not HEX64.fullmatch(o["episode_sha256"]):
        raise ValueError("invalid episode SHA256")
    decision_ns = o.get("decision_time_ns")
    if type(decision_ns) is not int or decision_ns < 0:
        raise ValueError("invalid decision_time_ns")
    if not isinstance(o.get("task"), str) or not o["task"].strip() or len(o["task"]) > 1024:
        raise ValueError("expected a short natural-language task")
    if not finite_vec(o.get("state"), 8):
        raise ValueError("expected 8 finite raw LIBERO state values (eef xyz, axis-angle, gripper qpos)")
    frames = o.get("frames")
    if not isinstance(frames, dict) or set(frames) != {"main", "wrist"}:
        raise ValueError("expected main and wrist frames")
    blobs = {}
    names = set()
    stamps = []
    digests = set()
    for k, frame in frames.items():
        if not isinstance(frame, dict):
            raise ValueError(f"invalid {k} camera record")
        name, digest, timestamp = (frame.get(x) for x in ("file", "sha256", "captured_at_ns"))
        if not isinstance(name, str) or not FRAME_NAME.fullmatch(name) or name in names:
            raise ValueError(f"invalid or reused {k} PNG basename")
        names.add(name)
        if not isinstance(digest, str) or not HEX64.fullmatch(digest):
            raise ValueError(f"invalid {k} SHA256")
        if type(timestamp) is not int or not 0 <= timestamp <= decision_ns or decision_ns - timestamp > 100_000_000:
            raise ValueError(f"future or invalid/stale {k} capture timestamp")
        if digest in digests:
            raise ValueError("main and wrist must supply distinct evidence")
        digests.add(digest)
        stamps.append(timestamp)
        p = path.parent / name
        if p.is_symlink() or not p.is_file():
            raise ValueError(f"{k} frame must be an adjacent regular file")
        data = read_bounded(p, MAX_IMAGE_BYTES)
        if sha(data) != digest:
            raise ValueError(f"{k} capture digest mismatch")
        blobs[k] = data
    if abs(stamps[0] - stamps[1]) > 25_000_000:
        raise ValueError("main/wrist timestamps differ by over 25 ms")
    return raw, o, blobs

def file_sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def local_checkpoint(path, expected_weight_sha):
    path = path.resolve(strict=True)
    cfg_path = path / "config.json"
    model_path = path / "model.safetensors"
    if not path.is_dir() or not cfg_path.is_file() or not model_path.is_file():
        raise ValueError("checkpoint directory must contain config.json and model.safetensors")
    if file_sha(model_path) != expected_weight_sha:
        raise ValueError(f"checkpoint SHA256 mismatch: {path.name}")
    return path

def infer(obs, images, policy_path, backbone_path, device, seed):
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    if version("lerobot") != VERSION:
        raise RuntimeError(f"install LeRobot {VERSION} exactly")
    from PIL import Image
    import numpy as np
    import torch
    from lerobot.policies.factory import make_pre_post_processors
    from lerobot.policies.smolvla.configuration_smolvla import SmolVLAConfig
    from lerobot.policies.smolvla.modeling_smolvla import SmolVLAPolicy

    if device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA requested but PyTorch cannot see an NVIDIA CUDA device; no silent fallback")
    if device == "cuda":
        if not torch.cuda.is_bf16_supported():
            raise RuntimeError("CUDA device has no PyTorch bfloat16 support")
        torch.cuda.reset_peak_memory_stats()
    torch.manual_seed(seed)
    cfg = SmolVLAConfig.from_pretrained(policy_path, local_files_only=True, trust_remote_code=False)
    cfg = replace(cfg, device=device, vlm_model_name=str(backbone_path))
    expected_inputs = {
        "observation.images.camera1": (3, 256, 256),
        "observation.images.camera2": (3, 256, 256),
        "observation.state": (8,),
    }
    if ({k: tuple(v.shape) for k, v in cfg.input_features.items()} != expected_inputs
            or cfg.action_feature is None or tuple(cfg.action_feature.shape) != (7,)
            or cfg.n_obs_steps != 1 or cfg.chunk_size != 50):
        raise ValueError("local config does not match the pinned LIBERO checkpoint contract")
    model = SmolVLAPolicy.from_pretrained(policy_path, config=cfg, strict=True, local_files_only=True, trust_remote_code=False)
    pre, _ = make_pre_post_processors(
        cfg, pretrained_path=str(policy_path), trust_remote_code=False,
        preprocessor_overrides={
            "device_processor": {"device": device},
            "tokenizer_processor": {"tokenizer_name": str(backbone_path)},
        },
        postprocessor_overrides={"device_processor": {"device": "cpu"}},
    )
    inputs = {"task": obs["task"], "observation.state": torch.tensor(obs["state"], dtype=torch.float32)}
    for role, key in (("main", "observation.images.image"), ("wrist", "observation.images.image2")):
        with Image.open(io.BytesIO(images[role])) as image:
            if image.format != "PNG" or image.size != (256, 256) or image.mode != "RGB":
                raise ValueError(f"{role} must be a 256x256 RGB PNG in LIBERO policy orientation")
            arr = np.array(image, dtype=np.uint8)
        inputs[key] = torch.from_numpy(arr).permute(2, 0, 1).contiguous().float().div_(255.0)
    # One prediction, not a driving loop. Measure model+preprocess only, including sync.
    if device == "cuda":
        torch.cuda.synchronize()
    start = perf_counter_ns()
    with torch.inference_mode():
        raw = model.predict_action_chunk(pre(inputs))
    if device == "cuda":
        torch.cuda.synchronize()
    wall_ms = (perf_counter_ns() - start) / 1_000_000
    if tuple(raw.shape) != (1, 50, 7) or not bool(torch.isfinite(raw).all().item()):
        raise ValueError(f"unexpected or non-finite action chunk with shape {tuple(raw.shape)}")
    result = raw[0, :8, :].detach().float().cpu().tolist()
    info = {
        "policy_sha256": WEIGHT_SHA, "backbone": BACKBONE, "backbone_revision": BACKBONE_REV,
        "backbone_sha256": BACKBONE_SHA, "torch": str(torch.__version__),
        "torch_cuda": torch.version.cuda, "device": device, "wall_ms": wall_ms,
        "policy_json_sha256": {n: file_sha(policy_path / f"{n}.json") for n in ("config", *PROCS)},
        "backbone_config_sha256": file_sha(backbone_path / "config.json"),
    }
    if device == "cuda":
        info.update(gpu=torch.cuda.get_device_name(), peak_allocated_bytes=torch.cuda.max_memory_allocated(),
                    peak_reserved_bytes=torch.cuda.max_memory_reserved())
    return result, info

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--observation", type=Path, required=True)
    p.add_argument("--checkpoint-dir", type=Path, required=True)
    p.add_argument("--backbone-dir", type=Path, required=True)
    p.add_argument("--receipt", type=Path, required=True)
    p.add_argument("--device", choices=["cuda", "cpu"], default="cuda")
    p.add_argument("--seed", type=int, default=1000)
    a = p.parse_args()
    if not 0 <= a.seed <= (2**31 - 1):
        p.error("seed must be between 0 and 2147483647")
    if not a.receipt.parent.is_dir() or a.receipt.exists() or a.receipt.is_symlink():
        p.error("receipt must be a new file in an existing output directory")
    try:
        obs_raw, obs, images = read_observation(a.observation)
        policy_path = local_checkpoint(a.checkpoint_dir, WEIGHT_SHA)
        for name in ("policy_preprocessor_step_5_normalizer_processor.safetensors",
                     "policy_postprocessor_step_0_unnormalizer_processor.safetensors"):
            if file_sha(policy_path / name) != STATS_SHA:
                raise ValueError(f"unexpected normalization tensor hash: {name}")
        backbone_path = local_checkpoint(a.backbone_dir, BACKBONE_SHA)
        chunk, runtime = infer(obs, images, policy_path, backbone_path, a.device, a.seed)
        if len(chunk) != 8 or not all(finite_vec(row, 7) for row in chunk):
            raise ValueError("invalid action chunk")
        res = {
            "schema": PRED_SCHEMA,
            "observation_sha256": sha(obs_raw),
            "policy": "smolvla",
            "checkpoint": CHECKPOINT, "checkpoint_revision": REV,
            "lerobot_version": VERSION,
            "runtime": a.device,
            "seed": a.seed, "kind": "inference",
            "action_space": SPACE, "action_units": "checkpoint_mean_std_normalized",
            "model_chunk_size": 50, "chunk_start": 0,
            "action_chunk": chunk,
        }
        with a.receipt.open("x", encoding="utf-8") as output:
            json.dump(res, output, ensure_ascii=False, allow_nan=False, indent=2)
            output.write("\n")
        print(json.dumps(runtime, ensure_ascii=False, allow_nan=False))
    except (ValueError, RuntimeError, OSError, ImportError) as exc:
        p.exit(1, f"smolvla_probe: {exc}\n")

if __name__ == "__main__":
    main()
