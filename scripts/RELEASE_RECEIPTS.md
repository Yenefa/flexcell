# Why an opening receipt is not an opening limit

**Offline evidence only.** The main-line starting point here is
`3e47e48a54739565fe82f7c6f304951373cd3a69`. PR #308 is a separate line:
`4c7959e2` → `d4e56dc6` (pilot import) → `60e4713c` (attribute scan)
→ `cc9c077e` (aperture). Main did not check the response position;
`60e4713c` did. Applying the whole PR branch to main would mix unrelated
work. No historical run or acceptance threshold was edited.

## Reproduce

In a trusted local clone with the complete #308 ref, run:

```sh
# Read-only fetch if the pinned objects are missing. Not required by the tests.
git fetch --depth=4 origin refs/pull/308/head
python3 scripts/release_receipt_audit.py
python3 src/flexcell/flexcell_skills/test/test_release_receipt_audit.py
```

The audit reads only pinned blobs using git plumbing with lazy fetching
disabled. It emits input-manifest and failure-ID digests. It does **not**
execute the other branch, infer past joint data, or re-score any trial.

## What the records actually establish

1. In the [G1 calibration](https://github.com/Yenefa/flexcell/blob/cc9c077e9994b15b37dfcf0373b2e1b11fffe05e/setup/acceptance/evobot_t08_instance_pose_20261112/runs/calib_G1/gripper_calibration.json),
   the initial open response reports **10.434 mm** for a **20 mm** command.
   The same joint value occurs just once in that opening interval (zero-based
   sample 368). Subsequent samples reach **15.425 mm** after 70.112 ms,
   **19.951 mm** at the first sample at/after +500 ms, and peak at
   **19.999999 mm** before the next close. This directly contradicts treating
   10.4 mm as this configuration's mechanical maximum. Time is local monotonic
   *sample reception*, not simulation time or an exact action-return timestamp.
2. G1's **final** release response is a different event (10.272 mm).
   There are only three later samples spanning 30.026 ms; none has reached
   15 mm. Its eventual opening is **unknown**. G3 immediately commands a close
   after opening; it cannot establish the open plateau either.
3. The [Jazzy gripper controller](https://control.ros.org/jazzy/doc/ros2_controllers/gripper_controllers/doc/userdoc.html)
   documents a 0.01 goal tolerance by default. The
   [controller code](https://github.com/ros-controls/ros2_controllers/blob/jazzy/gripper_controllers/include/gripper_controllers/gripper_action_controller_impl.hpp)
   snapshots current position when error is below its tolerance. This is
   consistent with a receipt before settling; **the deployed parameter and
   controller version are not inferred from the trace**.
4. In `setup/acceptance/**/place.jsonl` at that commit, 248 paths contain
   616 rows. Deduplication by evidence ID (identical decoded payloads only)
   leaves 565 distinct attempts, of which 526 contain a gripper receipt.
   The other 39 are not part of the reference comparison.

| Distinct receipts | Controller | Error code | Gate at 20 mm | Gate at 10.4 mm |
|---:|---|---:|---|---|
| 474 | reached | 0 | pass | pass |
| 2 | reached | 30 | pass | pass |
| 50 | stalled near −11 mm | 25 | reject | reject |

**0/526 boolean aperture decisions change** with the proposed recalibration.
All 50 rejects have a carry acknowledgement but no `box_after`. They are not
50 proven physical failures, nor 50 proven successes. This is a *gate*
comparison, not a claim that the entire PLACE outcome is determined by it.
Directly calling the original #308 helper on these typed finite records gave
the same counts. Neither command nor reference was changed on a live node.

The [separate T04 archive](https://github.com/Yenefa/flexcell/tree/cc9c077e9994b15b37dfcf0373b2e1b11fffe05e/setup/acceptance/evobot_gripper_false_negative_measured_20261112/evidence)
has a matching component run ID, PLACE error 25 and composite error 62, but
an independently passing archived terminal verdict. Its PLACE ID is **absent**
from the above corpus. It illustrates the distinction rather than supplying
missing outcomes for those 50 rows.

## Design implication

Separate the carry acknowledgement, the action receipt, independently sampled
joint travel, and the object's pose. A short or missing trace is not a positive
release witness. A failed motion remains a failed task even if the object is
already in its target. Never infer a successful retreat from an early receipt.
