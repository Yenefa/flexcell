#!/usr/bin/env python3
"""Import an offline LeRobot suggestion alongside, never into, a REP03 episode.

This command does not run the model, ROS, or the robot. Receipt checking is not
an attestation that external model inference or physical capture took place.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import struct
import sys
import tempfile
import zlib
from dataclasses import dataclass

from flexcell_skills.contracts.episode import EPISODE_SCHEMA_VERSION, EPISODE_SCHEMA_VERSION_KEY
from flexcell_skills.contracts.episode_audit import audit_episode
from flexcell_skills.contracts.receipt_json import loads, same_typed

OBS_SCHEMA = "evobot-shadow-observation/v1"
PRED_SCHEMA = "evobot-shadow-prediction/v1"
SIDE_SCHEMA = "evobot-policy-shadow/v1"
MAX_FRAME_AGE_NS = 100_000_000
MAX_PAIR_SKEW_NS = 25_000_000
SHA256 = re.compile(r"[a-f0-9]{64}\Z")
BASENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}\.png\Z")
MAX_F32 = 3.4028234663852886e38


@dataclass(frozen=True)
class Profile:
    policy: str
    repository: str
    revision: str
    lerobot: str
    embodiment: str
    units: str
    state_width: int
    model_horizon: int
    chunk_start: int
    retained_steps: int
    action_width: int


# Opt-in exact checkpoints only. No dimension coercion or cross-robot mapping.
PROFILES = (
    Profile("smolvla", "lerobot/smolvla_libero",
            "1611e7bf8e0769ca05e39c7604fdee32a96dd82d", "0.7.1",
            "libero_panda_osc_pose", "checkpoint_mean_std_normalized",
            8, 50, 0, 8, 7),
)
PROFILE_INDEX = {(p.policy, p.repository, p.revision, p.lerobot): p for p in PROFILES}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def file_bytes(path, limit):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as fh:
        info = os.fstat(fh.fileno())
        require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit,
                "expected a nonempty regular file within the size limit")
        content = fh.read(limit + 1)
    require(len(content) == info.st_size, "file size changed during read")
    return content


def digest(content):
    return hashlib.sha256(content).hexdigest()


def read_record(path, limit):
    content = file_bytes(path, limit)
    obj = loads(content.decode("utf-8"))
    require(type(obj) is dict, "JSON record must be an object")
    return obj, digest(content)


def keys(record, expected, description):
    require(type(record) is dict and set(record) == set(expected.split()),
            "invalid " + description + " fields")


def finite_vector(values, width):
    if type(values) is not list or len(values) != width:
        return False
    try:
        return all(type(v) in (int, float) and math.isfinite(v) and -MAX_F32 <= v <= MAX_F32
                   for v in values)
    except OverflowError:
        return False


def paeth(a, b, c):
    p = a + b - c
    da, db, dc = abs(p - a), abs(p - b), abs(p - c)
    return a if da <= db and da <= dc else b if db <= dc else c


def image_digests(path):
    blob = file_bytes(path, 2_000_000)
    require(len(blob) >= 33 and blob[:8] == b"\x89PNG\r\n\x1a\n"
            and blob[8:16] == b"\x00\x00\x00\rIHDR"
            and struct.unpack(">IIBBBBB", blob[16:29]) == (256, 256, 8, 2, 0, 0, 0),
            "camera evidence must be a 256x256 noninterlaced 8-bit RGB PNG")
    data, pos, previous = bytearray(), 8, None
    for _ in range(512):
        require(pos + 12 <= len(blob), "truncated PNG")
        size, tag = struct.unpack(">I4s", blob[pos:pos + 8])
        end = pos + size + 12
        require(end <= len(blob), "truncated PNG chunk")
        expected, = struct.unpack(">I", blob[end - 4:end])
        require(zlib.crc32(blob[pos + 4:end - 4]) == expected, "invalid PNG chunk CRC")
        if tag == b"IEND":
            require(size == 0 and end == len(blob) and bool(data), "invalid PNG end")
            break
        if tag == b"IDAT":
            require(not data or previous == b"IDAT", "discontinuous PNG pixel data")
            data.extend(blob[pos + 8:end - 4])
        else:
            require((pos == 8 and tag == b"IHDR") or (pos > 8 and 97 <= tag[0] <= 122),
                    "unexpected critical PNG chunk")
        previous, pos = tag, end
    else:
        raise ValueError("PNG exceeded chunk limit")
    stride = 256 * 3
    target = (stride + 1) * 256
    try:
        d = zlib.decompressobj()
        raw = d.decompress(data, target + 1)
    except zlib.error as err:
        raise ValueError("invalid compressed PNG pixel data") from err
    require(len(raw) == target and d.eof and not d.unused_data and not d.unconsumed_tail,
            "incorrect PNG pixel buffer length")
    pixels = hashlib.sha256()
    prev = bytes(stride)
    for y in range(256):
        off = y * (stride + 1)
        method = raw[off]
        require(method <= 4, "invalid PNG row filter")
        row = bytearray(raw[off + 1:off + 1 + stride])
        if method != 0:
            for x, val in enumerate(row):
                a, b = row[x - 3] if x >= 3 else 0, prev[x]
                c = prev[x - 3] if x >= 3 else 0
                offset = a if method == 1 else b if method == 2 else (
                    (a + b) // 2 if method == 3 else paeth(a, b, c))
                row[x] = (val + offset) & 255
        pixels.update(row)
        prev = row
    return digest(blob), pixels.hexdigest()


def validate_observation(obs, directory, episode, episode_sha):
    keys(obs, "schema run_id seq episode_sha256 embodiment task decision_time_ns frames state",
         "observation")
    require(obs["schema"] == OBS_SCHEMA, "unsupported observation schema")
    state_widths = {p.state_width for p in PROFILES if p.embodiment == obs["embodiment"]}
    require(any(finite_vector(obs["state"], width) for width in state_widths),
            "unsupported observation embodiment or state dimension")
    require(obs["run_id"] == episode["run_id"] and obs["episode_sha256"] == episode_sha,
            "observation is bound to another episode")
    seq = obs["seq"]
    require(type(seq) is int and 1 <= seq <= len(episode["steps"]), "invalid step sequence")
    step = episode["steps"][seq - 1]
    require(type(step.get("seq")) is int and step["seq"] == seq, "step index mismatch")
    prompt = obs["task"]
    require(type(prompt) is str and bool(prompt.strip()) and len(prompt) <= 1024,
            "missing or oversized task text")
    when = obs["decision_time_ns"]
    timestamps = episode.get("timestamps")
    require(type(timestamps) is dict, "episode has no declared wall clock")
    start, end = timestamps.get("start"), timestamps.get("end")
    require(finite_vector([start, end], 2) and 0 < start <= end < 10_000_000_000,
            "invalid episode wall clock")
    require(type(when) is int and round(start * 10**9) <= when <= round(end * 10**9),
            "declared observation time outside episode wall clock")
    frames = obs["frames"]
    keys(frames, "main wrist", "camera")
    seen_time, seen_hash, seen_pixels, frames_out = [], set(), set(), {}
    for role, frame in sorted(frames.items()):
        keys(frame, "file sha256 captured_at_ns", role + " frame")
        name, wanted, stamp = frame["file"], frame["sha256"], frame["captured_at_ns"]
        require(type(name) is str and BASENAME.fullmatch(name),
                "frame path must be a relative PNG basename")
        require(type(wanted) is str and SHA256.fullmatch(wanted), "invalid frame digest")
        require(type(stamp) is int and 0 <= stamp <= when and when - stamp <= MAX_FRAME_AGE_NS,
                "frame is missing, stale or dated after declared decision")
        require(wanted not in seen_hash, "main/wrist frames contain duplicate bytes")
        byte_hash, pixel_hash = image_digests(directory / name)
        require(byte_hash == wanted, "frame bytes differ from manifest")
        require(pixel_hash not in seen_pixels, "main/wrist frames contain duplicate pixels")
        seen_hash.add(wanted)
        seen_pixels.add(pixel_hash)
        seen_time.append(stamp)
        frames_out[role] = {"sha256": wanted, "rgb_pixels_sha256": pixel_hash,
                            "captured_at_ns": stamp,
                            "declared_age_ns": when - stamp}
    require(abs(seen_time[0] - seen_time[1]) <= MAX_PAIR_SKEW_NS,
            "declared camera skew exceeds profile limit")
    world = step["policy_input"]["world_state_canonical"]
    require(type(world) is str, "invalid canonical step")
    return {"seq": seq, "decision_time_ns": when, "frames": frames_out,
            "world_state_sha256": digest(world.encode("utf-8")),
            "embodiment": obs["embodiment"],
            "time_basis": "manifest_declared_unix_wall_ns_not_ros_sensor_time"}


def validate_prediction(pred, obs, obs_sha, allow_fixture):
    keys(pred, "schema observation_sha256 policy checkpoint checkpoint_revision lerobot_version "
               "runtime seed kind action_space action_units model_chunk_size chunk_start action_chunk",
         "prediction")
    require(pred["schema"] == PRED_SCHEMA, "unsupported prediction schema")
    require(pred["observation_sha256"] == obs_sha, "prediction is bound to another observation")
    identity = tuple(pred[k] for k in ("policy", "checkpoint", "checkpoint_revision", "lerobot_version"))
    require(all(type(v) is str for v in identity), "invalid policy identity")
    profile = PROFILE_INDEX.get(identity)
    require(profile is not None, "unknown checkpoint profile")
    require(pred["action_space"] == profile.embodiment == obs["embodiment"]
            and pred["action_units"] == profile.units, "action-space/embodiment mismatch")
    require(finite_vector(obs["state"], profile.state_width), "checkpoint state dimension mismatch")
    require(type(pred["model_chunk_size"]) is int and pred["model_chunk_size"] == profile.model_horizon
            and type(pred["chunk_start"]) is int and pred["chunk_start"] == profile.chunk_start,
            "declared model horizon or window invalid")
    require(pred["runtime"] in ("cpu", "cuda") and type(pred["seed"]) is int
            and 0 <= pred["seed"] < 2**31, "invalid runtime or seed")
    kind = pred["kind"]
    require(kind == "inference" or (kind == "fixture" and allow_fixture),
            "prediction kind is invalid or fixture import was not enabled")
    chunk = pred["action_chunk"]
    require(type(chunk) is list and len(chunk) == profile.retained_steps
            and all(finite_vector(row, profile.action_width) for row in chunk),
            "invalid or nonfinite single-observation action chunk")
    return "FIXTURE_VALIDATED" if kind == "fixture" else "IMPORTED_UNVERIFIED"


def write_once(output, receipt):
    # Publish only a complete new file. Never replace a source or previous receipt.
    content = (json.dumps(receipt, sort_keys=True, indent=2, ensure_ascii=False,
                          allow_nan=False) + "\n").encode("utf-8")
    with tempfile.NamedTemporaryFile(dir=output.parent, prefix=".policy-shadow-") as tmp:
        tmp.write(content)
        tmp.flush()
        os.fsync(tmp.fileno())
        os.link(tmp.name, output)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--episode", type=Path, required=True)
    ap.add_argument("--observation", type=Path)
    ap.add_argument("--prediction", type=Path)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--allow-fixture", action="store_true")
    args = ap.parse_args(argv)
    try:
        require(args.output.parent.resolve() != args.episode.parent.resolve(),
                "output must be in a separate existing directory from native episodes")
        require(args.observation is not None or args.prediction is None,
                "a prediction requires its observation manifest")
        episode, episode_sha = read_record(args.episode, 64 << 20)
        require(same_typed(episode.get(EPISODE_SCHEMA_VERSION_KEY), EPISODE_SCHEMA_VERSION)
                and type(episode.get("steps")) is list and len(episode["steps"]) > 0
                and "incomplete_step" not in episode, "expected complete native REP03 episode")
        audit = audit_episode(episode)
        receipt = {"schema": SIDE_SCHEMA, "status": "NOT_RUN",
                   "episode_sha256": episode_sha, "run_id": audit["run_id"],
                   "native_terminal": audit["terminal"],
                   "native_evidence_id": audit["evidence_id"],
                   "native_error_code": episode["final_state"]["error_code"],
                   "authority": "none", "ros_sends": 0,
                   "inference_executed_here": False, "capture_attestation": "unverified"}
        if args.observation is None:
            receipt["reason"] = "no_observation_manifest"
        else:
            obs, obs_sha = read_record(args.observation, 1 << 20)
            receipt["observation"] = validate_observation(obs, args.observation.parent,
                                                          episode, episode_sha)
            receipt["observation_sha256"] = obs_sha
            if args.prediction is None:
                receipt["reason"] = "no_prediction_receipt"
            else:
                pred, pred_sha = read_record(args.prediction, 1 << 20)
                receipt["status"] = validate_prediction(pred, obs, obs_sha, args.allow_fixture)
                receipt["prediction_sha256"] = pred_sha
                receipt["prediction"] = pred
        write_once(args.output, receipt)
        print(receipt["status"])
        return 3 if receipt["status"] == "NOT_RUN" else 0
    except (ValueError, OSError, TypeError, KeyError, OverflowError, RecursionError) as err:
        print("REJECTED: " + str(err), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
