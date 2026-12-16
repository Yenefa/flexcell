# EvoBot read-only policy shadow · P1

Base: `Yenefa/flexcell@94f6606dd78c1b0b7b3eae1176e4ee62b4df8a19` (REP03).
This adds a companion **evidence entry point**, not a model controller. It opens
an already recorded run, reconciles its native evidence, checks a prepared
observation and a short open-policy suggestion, and creates a separate receipt.
Nothing in the new path imports ROS, opens a device, dispatches a command,
replaces an executor result, or takes part in scoring the original run.

## 1. Reproduce the current result with no model dependencies

From the repository root (Linux/WSL, Python 3.11+; no ROS required):

```bash
export PYTHONPATH="$PWD/src/flexcell/flexcell_skills"
e=setup/acceptance/e021_native_recovery_20261024/episodes/week1_demo_v1_week1_demo_v1-447a4923.json
out=$(mktemp -d)
python3 setup/93_replay.py "$e" --audit --require-replay --json
python3 setup/96_policy_shadow.py --episode "$e" --output "$out/no-observation.shadow.json"
# Expected exit 3, NOT_RUN for the model. The old episode was not changed.
```

The existing trusted Gazebo stack only supplies one RGB topic; the existing
camera-disabled A/B archive does not have the two views this model needs. Do not
duplicate a camera or turn a schema fixture into a claimed inference result.

## 2. Optional open model adapter (no automatic downloads)

Pin LeRobot **0.7.1** and the exact HF checkpoint
[`lerobot/smolvla_libero@1611e7bf8e0769ca05e39c7604fdee32a96dd82d`](https://huggingface.co/lerobot/smolvla_libero/tree/1611e7bf8e0769ca05e39c7604fdee32a96dd82d)
(Apache-2.0). The light, first-party SmolVLA profile is the first candidate for
an 8 GB RTX 4060 Laptop, not a measured fit. The adapter also requires the pinned
[SmolVLM2-500M-Video-Instruct](https://huggingface.co/HuggingFaceTB/SmolVLM2-500M-Video-Instruct/tree/4cde9d208e19519c36917aa170fffc7e381aa0ad)
backbone/tokenizer files. Read the constants in the adapter for pinned digests;
obtain assets separately from their official source. The archive does not
redistribute checkpoint weights or install dependencies.

```bash
python3 setup/evobot_shadow/smolvla_probe.py \
  --observation /path/to/observation.json \
  --checkpoint-dir /path/to/pinned/smolvla_libero \
  --backbone-dir /path/to/pinned/smolvlm2 \
  --device cuda --seed 1000 --receipt "$out/prediction.json"

python3 setup/96_policy_shadow.py --episode "$e" \
  --observation /path/to/observation.json \
  --prediction "$out/prediction.json" --output "$out/model.shadow.json"
```

The explicit GPU command has no silent CPU fallback. Use the profile's **native
LIBERO/Panda** inputs, not EvoBot OpenMANIPULATOR-X data. The model accepts two
256 × 256 RGB (main and wrist) observations, a task string, and state coordinates
`[eef xyz(3), axis-angle(3), gripper qpos(2)]`. The API returns a
`1 × 50 × 7` model-normalized tensor. P1 copies the leading eight rows of
the one-observation chunk, before native mean/std action denormalization. These
are six Panda OSC pose controls plus gripper, **not** four X joint controls plus
gripper. There is deliberately no cut/pad/inverse-kinematics adapter, execution
approval, ROS publish, autonomy or hardware claim. LaWAM is a future reference,
not an installed second policy.

Capture a real dual-view archive first. If on native LIBERO, keep it and any
comparison as a separate trial, and never relabel an old EvoBot episode as a
paired physical observation. After adding a synchronized main/wrist recorder
and a suitable X-trained local profile, pin source/arrival times and compare
capture timestamps to actual execution only on evaluation runs designed for it.

## 3. File contract

Observation object (`evobot-shadow-observation/v1`):
- `schema`, `run_id`, completed one-based `seq`, `episode_sha256` of the exact
  native JSON bytes, `embodiment: "libero_panda_osc_pose"`.
- `task` (text), `state` (8 finite float32-representable values),
  `decision_time_ns` (capture-manifest-declared Unix wall clock, inside the
  native run's wall-clock interval, **not** its ROS/sim clock).
- `frames.main` and `frames.wrist` each contain `file` (adjacent nonsymlink PNG
  basename), `sha256` of exact file bytes, and `captured_at_ns` on the same
  declared clock. Both must precede or equal the decision and be at most
  100 ms old with at most 25 ms skew. Use noninterlaced 8-bit RGB PNG. The
  importer checks dimensions, streams/CRC and distinct decoded RGB content.

Prediction object (`evobot-shadow-prediction/v1`):
- `schema`, `observation_sha256` of exact observation JSON bytes, `policy`,
  `checkpoint`, `checkpoint_revision`, `lerobot_version`, `runtime`, `seed`.
- `kind` = `inference` (an external receipt's claim) or `fixture` (test only);
  `action_space: "libero_panda_osc_pose"`;
  `action_units: "checkpoint_mean_std_normalized"`; `model_chunk_size: 50`;
  `chunk_start: 0`; `action_chunk` (8 rows × 7 finite values; no batch axis).

Output must be a new path in an existing directory **separate from native
episode JSON**; the native replay tool enumerates all JSONs in an episode
directory. It cannot overwrite an existing file. The sidecar anchors the exact
episode, step's canonical-world digest, observation and frame bytes, and
prediction receipt, and marks `authority: none` and `ros_sends: 0`.
The step must have a canonical world; bootstrap decisions with no world
snapshot cannot be attached. These hashes express **consistency**, not capture
authentication, clock provenance or proof of external inference.

| Exit | Meaning |
|---|---|
| 0 | `IMPORTED_UNVERIFIED`: compatible external suggestion receipt; or `FIXTURE_VALIDATED` with explicit `--allow-fixture`. Not a task pass. |
| 2 | Rejected malformed/unsafe/incompatible input or output collision; no new success receipt. |
| 3 | `NOT_RUN`: no observation was provided, or a valid observation has no prediction receipt. |

Claims: archived REP03 replay and this reader's offline fixture tests do **not**
establish new Gazebo inference, live model timing, a hardware run or a new
physical success rate.
